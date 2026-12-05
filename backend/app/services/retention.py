"""Data retention (SUPER S3-5): how long call recordings are kept.

RETENTION_RECORDINGS_DAYS = 0 (the default) keeps everything, as before: nothing here deletes anything until a person
sets a number of days (a decision for the team and its DPDP obligations: "Decisions waiting" in SUPER.md). With N > 0,
once a day, a call that ended more than N days ago loses its recording: the file in the recordings folder is deleted
and the call forgets both its local path and the provider's recording URL (the dashboard would otherwise download the
provider's copy again: routers/calls.py). The provider keeps its own copy: delete it there, or set the provider's own
retention. Transcripts, summaries and the lead are kept (the review and the sales history need them).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select

from ..config import get_settings
from ..db import SessionLocal
from ..models import ACTIVE_CALL_STATUSES, Call
from .events import spawn

log = logging.getLogger("retention")
settings = get_settings()
SWEEP_EVERY_SEC = 24 * 3600
_task: dict = {"task": None}


def sweep(days: int, now: datetime | None = None) -> dict[str, int]:
    """Remove the recordings of calls that ended more than `days` days ago. days <= 0: nothing (keep everything)."""
    if days <= 0:
        return {"calls": 0, "files": 0}
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    base = settings.recordings_dir.resolve()
    calls = files = 0
    with SessionLocal() as db:
        rows = db.scalars(select(Call).where(Call.ended_at.is_not(None), Call.ended_at < cutoff,
                                             Call.status.not_in(ACTIVE_CALL_STATUSES),
                                             or_(Call.recording_path.is_not(None), Call.recording_url.is_not(None))))
        for call in rows:
            if call.recording_path:
                path = (settings.recordings_dir.parent / call.recording_path).resolve()
                if path.is_relative_to(base) and path.is_file():  # never anything outside the recordings folder
                    path.unlink()
                    files += 1
            call.recording_path = None
            call.recording_url = None
            calls += 1
        db.commit()
    if calls:
        log.warning("retention: recordings older than %d days removed from %d calls (%d files)", days, calls, files)
    return {"calls": calls, "files": files}


async def _loop() -> None:
    while True:
        try:
            await asyncio.to_thread(sweep, int(settings.retention_recordings_days or 0))
        except Exception:  # noqa: BLE001
            log.exception("retention sweep failed")
        await asyncio.sleep(SWEEP_EVERY_SEC)


def start() -> bool:
    """At start-up: the daily sweep, only when a number of days is set (0: keep everything, nothing runs)."""
    if _task["task"] is not None or int(settings.retention_recordings_days or 0) <= 0:
        return False
    _task["task"] = spawn(_loop())
    return True
