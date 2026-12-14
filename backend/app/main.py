"""FastAPI entry point:  uvicorn app.main:app --host 0.0.0.0 --port 8100"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from . import models  # noqa: F401  (register tables)
from . import release
from .config import get_settings
from .db import Base, engine
from .routers import (activity, admin, alerts as alerts_router, analytics, auth, calls, campaigns, dashboard, inbound,
                      inbound_stats, leads, live, outcomes, review, settings as settings_router, telephony)
from .routers import sales as sales_router  # SUPER S1-3: the sales handoff (read only)
from .security import AccessGuard, BodyLimit
from .services import alerts, inbound_audio, inbound_sync, steady_voice
from .services.agent_config import load_agent_settings
from .services.audit import AuditMiddleware
from .services.analysis import RETRY_AFTER_SEC, analyze_call
from .services.call_manager import manager
from .services.dialer import dialer
from .services.events import bus, spawn
from .services.review import agent as review_agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


def _log_to_file() -> None:
    """Also keep the log in backend/data/logs/backend.log (5 x 5 MB): live calls can be diagnosed afterwards
    (barge-ins, ignored speech, language switches, latencies) even when the console window is gone."""
    from logging.handlers import RotatingFileHandler

    root = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return
    logs = get_settings().recordings_dir.parent / "logs"  # backend/data/logs (tests: their temp folder)
    try:
        logs.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(logs / "backend.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    except OSError as e:
        log.warning("file log unavailable: %s", e)
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)


_log_to_file()
from .services import resilience  # noqa: E402  (SUPER S3-4, appended: every log line of a call names the call)
resilience.install_log_tags()
from .services import redact  # noqa: E402  (security S1: no secret, token URL or phone number in any log line)
redact.install()
settings = get_settings()


def _backup_database(reason: str) -> None:
    """Copy the SQLite file (online backup API, consistent even with WAL) before changing its schema."""
    import sqlite3
    from datetime import datetime
    from pathlib import Path

    db_path = engine.url.database
    if engine.url.get_backend_name() != "sqlite" or not db_path or db_path == ":memory:":
        return
    src_path = Path(db_path)
    if not src_path.exists():
        return
    dest = src_path.with_name(f"{src_path.stem}.before-{reason}-{datetime.now():%Y%m%d-%H%M%S}.db")
    src = sqlite3.connect(str(src_path))
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    log.warning("migration: database backed up to %s", dest)


def _add_columns() -> None:
    """Add every mapped column an older database lacks (SQLite has no ADD COLUMN IF NOT EXISTS).

    Must run BEFORE crash recovery, whose ORM queries select every mapped column and would fail with
    "no such column" on an older database. Takes a backup first when anything is about to change.
    """
    from sqlalchemy import text
    plan: list[tuple[str, str, str]] = []
    with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table.name})"))}
            if not existing:
                continue  # brand-new table: create_all made it with every column
            for column in table.columns:
                if column.name in existing:
                    continue
                if not column.nullable and column.server_default is None:
                    log.error("migration: can't add NOT NULL column %s.%s without a default", table.name, column.name)
                    continue
                plan.append((table.name, column.name, column.type.compile(dialect=engine.dialect)))
    if not plan:
        return
    _backup_database("add-columns")
    with engine.begin() as conn:
        for table_name, column_name, sql_type in plan:
            conn.execute(text(f'ALTER TABLE "{table_name}" ADD COLUMN "{column_name}" {sql_type}'))
            log.warning("migration: added %s.%s", table_name, column_name)


def _migrate() -> None:
    """Small idempotent in-place migrations for existing databases (run after crash recovery)."""
    from sqlalchemy import text
    with engine.begin() as conn:
        # the "closed" interest tier was removed: it meant "very interested / agreed" -> hot
        conn.execute(text("UPDATE leads SET interest='hot' WHERE interest='closed'"))
        conn.execute(text("UPDATE calls SET interest='hot' WHERE interest='closed'"))
        # rows from before inbound calling existed are outbound (filters compare direction exactly)
        conn.execute(text("UPDATE calls SET direction='outbound' WHERE direction IS NULL OR direction=''"))
        # rows from before test marks existed are not tests (roadmap H-A; the filters read NULL that way too)
        conn.execute(text("UPDATE leads SET is_test=0 WHERE is_test IS NULL"))
        conn.execute(text("UPDATE calls SET is_test=0 WHERE is_test IS NULL"))
        # At most ONE live PHONE call per lead, enforced by the database (no double-dialing races).
        # Older databases have the version without the channel filter: replace it once.
        old = conn.execute(text("SELECT sql FROM sqlite_master WHERE type='index' AND name='uq_calls_active_lead'"))
        old_sql = (old.scalar() or "")
        if old_sql and "channel" not in old_sql:
            conn.execute(text("DROP INDEX uq_calls_active_lead"))
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_calls_active_lead ON calls(lead_id) WHERE lead_id IS NOT NULL "
            "AND channel = 'phone' AND status IN ('queued','initiated','ringing','in_progress')"))
        # one row per provider inbound call (answer-webhook retries can't create a second row)
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_calls_inbound_provider ON calls(provider_call_id) "
            "WHERE direction = 'inbound' AND provider_call_id IS NOT NULL AND provider_call_id <> ''"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_campaign_leads_last_call_uuid "
                          "ON campaign_leads(last_call_uuid)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_campaign_leads_status ON campaign_leads(status)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_calls_direction ON calls(direction, id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_calls_from_number ON calls(from_number)"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    bus.bind_loop(asyncio.get_running_loop())
    # which code, which data (audit T-5): first in the log, and no start at all on a missing database
    for line in release.startup_lines(engine.url.database):
        log.info(line)
    problem = release.database_problem(engine.url.database)
    if problem:
        log.critical("refusing to start: %s. The data folder is probably wrong (HEER_DATA_DIR, or data_dir in the "
                     "release's RELEASE.json); nothing was created or changed.", problem)
        raise RuntimeError(f"refusing to start: {problem}")
    # read before this run logs anything: was the last stop clean, and when was the backend last seen alive?
    stopped_cleanly = alerts.previous_stop_was_clean()
    last_seen = alerts.last_log_time(get_settings().recordings_dir.parent / "logs" / "backend.log")
    supervisor_note = alerts.take_supervisor_note()  # why ops/heer-supervisor.ps1 had to start it again, if it did
    alerts.mark_running()  # removed again by a clean shutdown below
    Base.metadata.create_all(engine)
    _add_columns()
    recovered, to_analyze = manager.recover_on_startup()
    if recovered:
        log.warning("closed %d call(s) left active by a previous run", recovered)
    _migrate()
    for call_uuid in to_analyze:  # answered calls whose analysis was lost in the restart
        spawn(analyze_call(call_uuid, RETRY_AFTER_SEC))
    if review_agent.recover_on_startup():
        log.warning("a call review was interrupted by the restart: marked failed")
    review_agent.ensure_since()  # automatic reviews start with the calls made from now on
    spawn(review_agent.maybe_auto_run())  # calls that finished while the backend was down
    alerts.start_heartbeat()  # roadmap A3: the outside check of the tunnel, and the dead-man ping (public backend only)
    if settings.public_base_url.startswith("https://") and not settings.dashboard_password:
        log.warning("Dashboard is local-only: set DASHBOARD_PASSWORD to allow access through %s",
                    settings.public_base_url)
    manager.start_watchdog()
    dialer.start()
    inbound_audio.schedule_prewarm(load_agent_settings())  # first-caller greeting + unavailable message
    steady_voice.schedule(load_agent_settings(), steady_voice.STARTUP_DELAY_SEC)  # her questions, each in a calm take
    inbound_sync.start()  # calls that rang while we were offline -> missed calls to call back
    from .services import retention  # SUPER S3-5, appended: only with RETENTION_RECORDINGS_DAYS > 0
    retention.start()
    missing = manager.provider_problems(phone=True)
    if missing:
        log.warning("Not ready for phone calls: %s", "; ".join(missing))
    if not stopped_cleanly:  # a closed terminal, a crash, the PC switched off (audit T-1, P-4)
        alerts.alert("unclean_restart",
                     "Tara's backend has started again after stopping without a clean shutdown"
                     + (f" (last sign of life in the log: {last_seen})" if last_seen else "")
                     + ". Calls could not be made or answered in between. "
                     + (supervisor_note or "If nobody restarted it on purpose, check the PC (sleep, power, the "
                                           "terminal windows)."), severity="warning")
    yield
    await inbound_sync.stop()
    await dialer.stop()
    await manager.shutdown()
    alerts.mark_clean_shutdown()


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)
# Order matters: the last added is the outermost. CORS must wrap the guard so 401s carry CORS headers.
# The activity log is the innermost: it only ever sees requests the guard let through.
app.add_middleware(AuditMiddleware)
app.add_middleware(AccessGuard)
app.add_middleware(BodyLimit)  # security S2: outermost of the two, so an oversized body is refused before anything reads it
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth.router, leads.router, calls.router, campaigns.router, dashboard.router, analytics.router,
          settings_router.router, live.router, inbound.router, inbound_stats.router, review.router,
          activity.router, alerts_router.router, admin.router, outcomes.router):
    app.include_router(r)
from .routers import scorecard as scorecard_router  # noqa: E402  (SUPER S3-1, appended: shared file)
app.include_router(scorecard_router.router)
app.include_router(sales_router.router)  # SUPER S1-3
from .routers import ops as ops_router  # noqa: E402  (W3-3.3, appended: the supervisor's keep-awake question)
app.include_router(ops_router.router)
from .routers import labels as labels_router  # noqa: E402  (SUPER W3-2.1, appended: shared file)
app.include_router(labels_router.router)
# Plivo and Vobiz share one webhook / media-stream router (same protocol); URLs use the active provider's prefix.
for prefix in ("/plivo", "/vobiz"):
    app.include_router(telephony.router, prefix=prefix)


@app.get("/api/health")
def health():
    """Up, which release (audit T-5: a deploy waits for the new release id here), and whether an update drains it."""
    return {"status": "ok", **release.health(), "draining": manager.draining is not None}
