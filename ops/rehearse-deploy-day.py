"""Deploy day, rehearsed end to end on copies (W3-3.5): the live release, then the new one with a call in progress, then
the rollback, each step timed, against a COPY of the live database.

Never touches the live Tara: its own ports (8302, dashboard 3302), a throwaway folder on the drive of the node_modules
it builds with, a copy of the database (SQLite backup, read-only on the original), a keys file without keys, outbound
internet blocked for everything it starts, alerts to a listener on 127.0.0.1. The old release is a detached git
worktree of its commit (removed afterwards); the new one is any checkout (default: the integration).
  1. the old release is deployed (first release) and runs under its supervisor, as on the PC today;
  2. a dry run builds and checks the new release (the backend loads, the dashboard builds, the replay gate vs the old);
  3. the deploy, with a call in progress: new calls pause, it waits for the call, the backend restarts on the new
     release; the database is migrated (new columns, a backup copy first) and every row is still there;
  4. rollback.ps1: the old release runs again on the same, migrated database: it reads every row, and writes;
  5. how long Tara did not answer at each switch (health polled every 0.5 s).

    <python> ops/rehearse-deploy-day.py [--old 22ca3a8c6496] [--new D:\\Heer-dev-super-int] [--ops <folder with the
        deploy scripts to rehearse, default this one>] [--db <live database>] [--node-modules <...>] [--keep]

About 8 minutes. PASS / FAIL per step and a timing table; the result also goes to --out (JSON)."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_deploy", HERE / "check-deploy.py")
cd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cd)  # the same helpers as the P0 rehearsal (junction-safe removal, listeners, the alert hook)

PORT, DASH_PORT = 8302, 3302
TABLES = ("leads", "calls", "campaigns", "transcript_turns")


def health() -> dict | None:
    return cd.get_json(f"http://127.0.0.1:{PORT}/api/health")


class Uptime(threading.Thread):
    """Polls health every 0.5 s and records each stretch without an answer."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.gaps: list[tuple[float, float]] = []
        self.release: list[tuple[float, str | None]] = []
        self.stop = False

    def run(self) -> None:
        down_at = None
        while not self.stop:
            h = health()
            now = time.monotonic()
            if h is None and down_at is None:
                down_at = now
            elif h is not None and down_at is not None:
                self.gaps.append((down_at, now))
                down_at = None
            if h is not None and (not self.release or self.release[-1][1] != h.get("release")):
                self.release.append((now, h.get("release")))
            time.sleep(0.5)

    def down_between(self, t0: float, t1: float) -> float:
        return sum(min(b, t1) - max(a, t0) for a, b in self.gaps if b > t0 and a < t1)


def counts(db: Path) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    finally:
        con.close()


def columns(db: Path, table: str) -> set[str]:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    finally:
        con.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", default="22ca3a8c6496", help="the live release's commit")
    ap.add_argument("--new", default=r"D:\Heer-dev-super-int", help="the checkout to deploy")
    ap.add_argument("--ops", default=str(HERE), help="the folder whose deploy.ps1 / rollback.ps1 are rehearsed")
    ap.add_argument("--repo", default=r"D:\GP3 Voice Agent", help="a git folder that has the old commit")
    ap.add_argument("--db", default=r"D:\GP3 Voice Agent\backend\data\voice_agent.db", help="copied, never opened to write")
    ap.add_argument("--python", default=r"D:\GP3 Voice Agent\backend\.venv\Scripts\python.exe")
    ap.add_argument("--node-modules", default=r"D:\Heer-dev-integration\frontend\node_modules")
    ap.add_argument("--out", default="", help="write the result as JSON here")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    if cd.listener(PORT) or cd.listener(DASH_PORT):
        print(f"refused: port {PORT} or {DASH_PORT} is already in use")
        return 2
    nm = Path(args.node_modules)
    parent = Path(nm.anchor) / "Heer-rehearsals"  # the dashboard build needs the node_modules on the same drive
    parent.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="heer-deploy-day-", dir=str(parent)))
    old_src, releases, live, home = work / "src-old", work / "releases", work / "live", work / "home"
    data = home / "backend" / "data"
    server = cd.http.server.ThreadingHTTPServer(("127.0.0.1", 0), cd.Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    hook_url = f"http://127.0.0.1:{server.server_address[1]}/hook"
    env = dict(os.environ)
    for key in ("OPENAI_API_KEY", "SARVAM_API_KEY", "PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN", "VOBIZ_AUTH_ID",
                "VOBIZ_AUTH_TOKEN", "SMTP_HOST", "ALERT_EMAIL_TO", "DASHBOARD_PASSWORD", "DATABASE_URL",
                "RECORDINGS_DIR", "HEER_DATA_DIR", "HEER_ENV_FILE", "HEER_SUPERVISED"):
        env.pop(key, None)
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "INBOUND_CDR_SYNC": "false",
                "HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9",
                "ALL_PROXY": "http://127.0.0.1:9", "NO_PROXY": "localhost,127.0.0.1"})
    common = ["-ReleasesRoot", str(releases), "-Live", str(live), "-DataHome", str(home), "-Port", str(PORT),
              "-DashboardPort", str(DASH_PORT), "-DrainTimeoutMin", "5", "-StartTimeoutSec", "90"]
    ops = Path(args.ops)
    results: list[dict] = []
    started: list[subprocess.Popen] = []
    uptime = Uptime()
    worktree_made = False

    def step(name: str, ok, seconds: float | None, detail: str = "") -> bool:
        results.append({"step": name, "ok": bool(ok), "seconds": None if seconds is None else round(seconds, 1),
                        "detail": detail})
        took = f"{seconds:6.1f} s" if seconds is not None else "      -"
        print(f"{'PASS' if ok else 'FAIL'}  {took}  {name}{('  (' + detail + ')') if detail else ''}", flush=True)
        return bool(ok)

    def ps(script: Path, *extra: str, timeout: int = 1200) -> tuple[subprocess.CompletedProcess, float]:
        t0 = time.monotonic()
        r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *extra],
                           env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r, time.monotonic() - t0

    def show(text: str, lines: int = 20) -> None:
        for line in text.splitlines()[-lines:]:
            print("        " + line)

    def live_id() -> str | None:
        return Path(os.path.realpath(live)).name if os.path.isjunction(live) else None

    def api(path: str, body: dict | None = None) -> tuple[int, object]:
        req = cd.urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method="POST" if body is not None else "GET",
                                        data=json.dumps(body).encode() if body is not None else None,
                                        headers={"Content-Type": "application/json"})
        try:
            with cd.NO_PROXY_OPENER.open(req, timeout=20) as r:
                return r.status, json.loads(r.read().decode("utf-8") or "null")
        except cd.urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")[:300]
        except OSError as e:
            return 0, str(e)

    def sql(code: str) -> subprocess.CompletedProcess:
        e = dict(env, HEER_DATA_DIR=str(data), HEER_ENV_FILE=str(home / "backend" / ".env"))
        return subprocess.run([args.python, "-B", "-c", code], cwd=str(live / "backend"), env=e, capture_output=True,
                              text=True, timeout=120)

    try:
        # ------------------------------------------------------------------ the copies
        r = subprocess.run(["git", "-C", args.repo, "worktree", "add", "--detach", str(old_src), args.old],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print("could not check out the old release:", r.stderr[-500:])
            return 1
        worktree_made = True
        data.mkdir(parents=True)
        src_db = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
        dst_db = sqlite3.connect(str(data / "voice_agent.db"))
        src_db.backup(dst_db)
        dst_db.close()
        src_db.close()
        (data / "recordings").mkdir()
        before = counts(data / "voice_agent.db")
        (home / "backend" / ".env").write_text(
            f"PUBLIC_BASE_URL=http://localhost:{PORT}\nINBOUND_CDR_SYNC=false\nALERT_WEBHOOK_URL={hook_url}\n",
            encoding="utf-8")
        cd.junction(home / "backend" / ".venv", Path(args.python).parent.parent)
        (home / "frontend").mkdir(parents=True)
        cd.junction(home / "frontend" / "node_modules", nm)
        print(f"copy of the database: {before}")

        # ------------------------------------------------------------------ 1. the old release, as live today
        r, took = ps(ops / "deploy.ps1", "-Source", str(old_src), "-SkipDashboard", *common)
        old_id = live_id()
        sup = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                str(live / "ops" / "heer-supervisor.ps1"), "-Part", "backend", "-Root", str(live),
                                "-Port", str(PORT), "-HealthEverySec", "3", "-HealthFailures", "3",
                                "-HealthTimeoutSec", "5", "-StartGraceSec", "90", "-BusyRecheckSec", "3"],
                               env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        started.append(sup)
        t0 = time.monotonic()
        h = cd.wait_until(lambda: (lambda x: x if x and x.get("release") == old_id else None)(health()), 180)
        if not step("1. the old release runs under its supervisor on the database copy", r.returncode == 0 and h,
                    took + (time.monotonic() - t0), f"release {old_id}"):
            show(r.stdout + r.stderr)
            return 1
        uptime.start()

        # ------------------------------------------------------------------ 2. dry run of the new release
        r, took = ps(ops / "deploy.ps1", "-Source", args.new, "-DryRun", *common)
        built = [d.name for d in releases.iterdir() if d.is_dir() and d.name != old_id]
        new_id = built[0] if built else None
        gate = next((ln.strip() for ln in r.stdout.splitlines() if ln.startswith("replay gate:")), "no gate line")
        if not step("2. dry run: the new release is built (dashboard too) and checked, nothing live changes",
                    r.returncode == 0 and new_id and live_id() == old_id and "REPLAY GATE PASSED" in r.stdout, took,
                    f"{new_id}; {gate}"):
            show(r.stdout + r.stderr, 30)
            return 1

        # ------------------------------------------------------------------ 3. the deploy, with a call in progress
        made = sql("from app.db import SessionLocal, utcnow; from app.models import Call\n"
                   "with SessionLocal() as db:\n"
                   "    db.add(Call(uuid='rehearsal-live-call', channel='browser', direction='outbound', "
                   "status='in_progress', started_at=utcnow(), answered_at=utcnow())); db.commit()")
        t0 = time.monotonic()
        proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                 str(ops / "deploy.ps1"), "-Source", args.new, "-SkipDashboard", *common],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace")
        started.append(proc)
        draining = cd.wait_until(lambda: (health() or {}).get("draining"), 120)
        t_drain = time.monotonic()
        time.sleep(10)  # the call goes on for 10 s more; the deploy must wait
        waited = proc.poll() is None and (health() or {}).get("release") == old_id
        sql("from app.db import SessionLocal, utcnow; from app.models import Call; from sqlalchemy import update\n"
            "with SessionLocal() as db:\n"
            "    db.execute(update(Call).where(Call.uuid == 'rehearsal-live-call').values(status='completed', "
            "end_reason='hangup', ended_at=utcnow())); db.commit()")
        t_call_end = time.monotonic()
        out, _ = proc.communicate(timeout=900)
        t1 = time.monotonic()
        h = cd.wait_until(lambda: (lambda x: x if x and x.get("release") == new_id else None)(health()), 60)
        after = counts(data / "voice_agent.db")
        backups = sorted(p.name for p in data.glob("voice_agent.before-*.db"))
        new_cols = {"stamp", "is_test"} <= columns(data / "voice_agent.db", "calls")
        down = uptime.down_between(t_call_end, time.monotonic())
        calls_ok = api("/api/calls?limit=5")[0] == 200
        unclean = [t for t in cd.Hook.texts if "unclean_restart" in t]
        expected = dict(before, calls=before["calls"] + 1)
        if not step("3. deploy with a call in progress: waits for it, then the new release runs, every row kept",
                    made.returncode == 0 and draining and waited and proc.returncode == 0 and h and not h["draining"]
                    and after == expected and new_cols and backups and calls_ok and not unclean,
                    t1 - t0, f"paused new calls after {t_drain - t0:.0f} s; waited for the call; switched "
                             f"{t1 - t_call_end:.0f} s after it ended; Tara did not answer for {down:.1f} s; rows "
                             f"{after}; database backup {backups[-1] if backups else 'none'}"):
            show(out, 30)
            return 1

        # ------------------------------------------------------------------ 4. rollback
        mark = time.monotonic()
        r, took = ps(ops / "rollback.ps1", "-ReleasesRoot", str(releases), "-Live", str(live), "-Port", str(PORT),
                     "-DashboardPort", str(DASH_PORT), "-DrainTimeoutMin", "5", "-SkipDashboard")
        h = cd.wait_until(lambda: (lambda x: x if x and x.get("release") == old_id else None)(health()), 90)
        down = uptime.down_between(mark, time.monotonic())
        back = counts(data / "voice_agent.db")
        reads = [api(p)[0] for p in ("/api/calls?limit=50", "/api/leads?limit=50", "/api/campaigns", "/api/dashboard/stats")]
        status, made_lead = api("/api/leads", {"name": "Rehearsal lead", "phone": "+910000000001", "source": "rehearsal"})
        con = sqlite3.connect(str(data / "voice_agent.db"))
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        con.close()
        if not step("4. rollback: the old release runs again on the migrated database, reads every page and writes",
                    r.returncode == 0 and h and back == after and all(s == 200 for s in reads)
                    and status in (200, 201) and integrity == "ok", took,
                    f"Tara did not answer for {down:.1f} s; rows {back}; reads {reads}; new lead {status}; "
                    f"integrity {integrity}"):
            show(r.stdout + r.stderr, 30)
        cd.kill_tree(sup.pid)
        cd.wait_until(lambda: cd.listener(PORT) is None, 20)
    finally:
        uptime.stop = True
        for p in started:
            if p.poll() is None:
                cd.kill_tree(p.pid)
        for port in (PORT, DASH_PORT):
            pid = cd.listener(port)
            if pid and pid != os.getpid():
                cd.kill_tree(pid)
        server.shutdown()
        time.sleep(1)
        if worktree_made:
            subprocess.run(["git", "-C", args.repo, "worktree", "remove", "--force", str(old_src)], capture_output=True)
        if args.keep:
            print(f"kept: {work}")
        else:
            cd.remove_tree(work)
        if args.out:
            Path(args.out).write_text(json.dumps({"steps": results, "port": PORT}, indent=1), encoding="utf-8")
    failed = [s["step"] for s in results if not s["ok"]]
    print(f"\n{len(results) - len(failed)} of {len(results)} steps passed" + (f"; failed: {failed}" if failed else ""))
    return 1 if failed or len(results) < 4 else 0


if __name__ == "__main__":
    sys.exit(main())
