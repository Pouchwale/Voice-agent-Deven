"""Rehearses ops/deploy.ps1 and ops/rollback.ps1 end to end with real processes (WS4b of the P0 plan: the plan's 4b
tests, and its acceptance "a deploy-and-rollback rehearsal with a call in progress cuts no call").

Never touches the live Heer: port 8102 (live is 8100) and 3102 (live dashboard 3100); one throwaway folder holds the
source (a git copy of the code), the releases, the live junction and the data folder (a fresh database, a keys file
without keys); outbound internet is blocked for everything it starts; alerts go to a listener on 127.0.0.1. Checks:
  1. a dry run builds and checks a release and changes nothing live;
  2. the first deploy creates the junction; a supervisor started from it runs that release, with the data folder and
     keys named in RELEASE.json (health names the release, the log names the paths);
  3. a deploy while a call is in progress pauses new calls and waits; the call ends normally; then the new release
     runs: a planned restart, no "unclean restart" alert, drain and restart in the activity log;
  4. a release whose code does not load is refused before anything live changes;
  5. a release that loads but cannot start is rolled back automatically, and calls are allowed again;
  6. rollback.ps1 puts back the release that ran before the last deploy;
  7. (dashboard) a release's dashboard is built, runs under the supervisor and is restarted from the new release.

    <python> ops/check-deploy.py [--root D:\\Heer-dev-ws4b] [--python <backend venv python.exe>]
                                 [--node-modules <a frontend's node_modules>] [--only backend,dashboard] [--keep]

About 6 minutes (the dashboard build is about 2 of them). PASS or FAIL per check; exit code 0 when all pass.
Junctions are removed as links before the folder is deleted: one of them leads to the real Python environment."""
from __future__ import annotations

import argparse
import http.server
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

PORT, DASH_PORT = 8102, 3102
NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SKIP = ("backend/tests/", "llm-samples/", "voice-samples/", "stt-benchmark/")


class Hook(http.server.BaseHTTPRequestHandler):
    texts: list[str] = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            Hook.texts.append(json.loads(body).get("text", ""))
        except ValueError:
            Hook.texts.append(body.decode("utf-8", "replace"))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def wait_until(cond, timeout: float, step: float = 0.5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(step)
    return None


def get_json(url: str):
    try:
        with NO_PROXY_OPENER.open(url, timeout=3) as r:
            return json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def health():
    return get_json(f"http://127.0.0.1:{PORT}/api/health")


def http_ok(url: str) -> bool:
    try:
        with NO_PROXY_OPENER.open(url, timeout=5) as r:
            return r.status == 200
    except OSError:
        return False


def listener(port: int) -> int | None:
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 5 and parts[3] == "LISTENING" and parts[1].rsplit(":", 1)[-1] == str(port):
            return int(parts[4])
    return None


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def junction(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def remove_tree(path: Path) -> None:
    """Delete a folder without ever entering a junction (a link is removed as a link, its target is left alone)."""
    if not path.exists() and not os.path.isjunction(path):
        return
    if os.path.isjunction(path) or path.is_symlink():
        os.rmdir(path)
        return
    for entry in os.scandir(path):
        p = Path(entry.path)
        if os.path.isjunction(p):
            os.rmdir(p)  # the link only
        elif entry.is_symlink():
            (os.rmdir if entry.is_dir() else os.unlink)(p)
        elif entry.is_dir(follow_symlinks=False):
            remove_tree(p)
        else:
            try:
                os.unlink(p)
            except PermissionError:
                os.chmod(p, 0o666)
                os.unlink(p)
    os.rmdir(path)


def main() -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(here.parent), help="the code to rehearse with (a checkout; not changed)")
    ap.add_argument("--python", default="", help="the backend's Python (default: <root>/backend/.venv/Scripts/python.exe)")
    ap.add_argument("--node-modules", default="", help="node_modules for the dashboard build (needed for 'dashboard')")
    ap.add_argument("--only", default="backend,dashboard", help="backend (checks 1-6), dashboard (7)")
    ap.add_argument("--keep", action="store_true", help="keep the throwaway folder for a look")
    ap.add_argument("--work-dir", default="", help="where the throwaway folder goes (default: the temp folder); for the "
                                                    "dashboard check, the drive that holds --node-modules")
    args = ap.parse_args()
    groups = {g.strip() for g in args.only.split(",")}
    root = Path(args.root).resolve()
    python = Path(args.python or root / "backend" / ".venv" / "Scripts" / "python.exe")
    if listener(PORT) or listener(DASH_PORT):
        print(f"refused: port {PORT} or {DASH_PORT} is already in use")
        return 2
    if args.work_dir:
        Path(args.work_dir).mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="heer-deploy-check-", dir=args.work_dir or None))
    src, releases, live, home = work / "src", work / "releases", work / "live", work / "home"
    data = home / "backend" / "data"
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hook)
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
    started: list[subprocess.Popen] = []
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok, detail: str = "") -> bool:
        results.append((name, bool(ok), detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}{('  (' + detail + ')') if detail else ''}", flush=True)
        return bool(ok)

    def ps(script: Path, *extra: str, timeout: int = 900) -> subprocess.CompletedProcess:
        return subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *extra],
                              env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)

    common = ["-ReleasesRoot", str(releases), "-Live", str(live), "-DataHome", str(home), "-Port", str(PORT),
              "-DashboardPort", str(DASH_PORT), "-DrainTimeoutMin", "3", "-StartTimeoutSec", "45"]

    def py(code: str) -> subprocess.CompletedProcess:
        e = dict(env, HEER_DATA_DIR=str(data), HEER_ENV_FILE=str(home / "backend" / ".env"))
        return subprocess.run([str(python), "-B", "-c", code], cwd=str(src / "backend"), env=e, capture_output=True,
                              text=True, timeout=120)

    def git(*a: str) -> str:
        return subprocess.run(["git", "-c", "user.name=check", "-c", "user.email=check@localhost", *a], cwd=str(src),
                              capture_output=True, text=True, check=True).stdout

    def live_id() -> str | None:
        return Path(os.path.realpath(live)).name if os.path.isjunction(live) else None

    def history() -> str:
        f = releases / "history.log"
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def sup_log(part: str = "backend") -> str:
        f = data / "logs" / f"supervisor-{part}.log"
        return f.read_text(encoding="utf-8", errors="replace") if f.exists() else ""

    def db_rows(sql: str, *params) -> list:
        con = sqlite3.connect(str(data / "voice_agent.db"))
        try:
            return list(con.execute(sql, params))
        finally:
            con.close()

    def show(r: subprocess.CompletedProcess, lines: int = 15) -> None:
        for line in (r.stdout + r.stderr).splitlines()[-lines:]:
            print("        " + line)

    try:
        # ---------------------------------------------------------------- the source, the data home
        listing = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=off", "ls-files", "-z", "--cached",
                                  "--others", "--exclude-standard"], capture_output=True, check=True).stdout
        for name in sorted({n for n in listing.decode("utf-8").split("\0") if n}):
            if name.startswith(SKIP) or not (root / name).is_file():
                continue
            (src / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / name, src / name)
        git("init", "-q")
        git("add", "-A")
        git("commit", "-q", "-m", "release A")
        (home / "backend").mkdir(parents=True)
        junction(home / "backend" / ".venv", python.parent.parent)
        (home / "backend" / ".env").write_text(
            f"PUBLIC_BASE_URL=http://localhost:{PORT}\nINBOUND_CDR_SYNC=false\nALERT_WEBHOOK_URL={hook_url}\n",
            encoding="utf-8")
        made = py("from app import models; from app.db import Base, engine; Base.metadata.create_all(engine)")
        if made.returncode != 0:
            print(made.stderr[-1500:])
            return 1
        if "dashboard" in groups:
            nm = Path(args.node_modules) if args.node_modules else None
            if not nm or not nm.is_dir():
                check("7. dashboard", False, "--node-modules is required for the dashboard check")
                groups.discard("dashboard")
            else:
                (home / "frontend").mkdir(parents=True)
                junction(home / "frontend" / "node_modules", nm)
                shutil.copy2(src / "frontend" / "package-lock.json", home / "frontend" / "package-lock.json")

        if "backend" in groups:
            deploy = root / "ops" / "deploy.ps1"
            # ------------------------------------------------------------ 1. dry run
            r = ps(deploy, "-Source", str(src), "-DryRun", "-SkipDashboard", *common)
            built = [d.name for d in releases.iterdir() if d.is_dir()] if releases.exists() else []
            if not check("1. a dry run builds and checks a release, nothing live changes",
                         r.returncode == 0 and len(built) == 1 and not os.path.lexists(live) and "Dry run" in r.stdout,
                         f"built {built}"):
                show(r)
            a_id = built[0] if built else "?"
            manifest = json.loads((releases / a_id / "RELEASE.json").read_text(encoding="utf-8")) if built else {}
            # ------------------------------------------------------------ 2. first deploy + supervisor
            r = ps(deploy, "-Source", str(src), "-SkipDashboard", *common)
            first = r.returncode == 0 and live_id() == a_id and "first release" in history()
            sup = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                    str(live / "ops" / "heer-supervisor.ps1"), "-Part", "backend", "-Root", str(live),
                                    "-Port", str(PORT), "-HealthEverySec", "3", "-HealthFailures", "3",
                                    "-HealthTimeoutSec", "3", "-StartGraceSec", "60", "-BusyRecheckSec", "3"],
                                   env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
            started.append(sup)
            h = wait_until(lambda: (lambda x: x if x and x.get("release") == a_id else None)(health()), 120)
            log = (data / "logs" / "backend.log").read_text(encoding="utf-8", errors="replace") if h else ""
            if not check("2. the first deploy makes the junction; the supervisor runs that release with its data folder",
                         first and h and h["kind"] == "release" and h["supervised"] and not h["dirty"]
                         and f"release {a_id} (release;" in log and f"data folder {data} (from env)" in log
                         and manifest.get("data_dir") == str(data),
                         f"release {a_id}, health {h}"):
                show(r)
                print(sup_log()[-1500:])
            # ------------------------------------------------------------ 3. deploy with a call in progress
            (src / "backend" / "app" / "_deploy_check.py").write_text("# release B: one more file\n", encoding="utf-8")
            add = py("from app.db import SessionLocal, utcnow; from app.models import Call\n"
                     "with SessionLocal() as db:\n"
                     "    db.add(Call(uuid='check-live-call', channel='browser', direction='outbound', status='in_progress', "
                     "started_at=utcnow(), answered_at=utcnow())); db.commit()")
            Hook.texts.clear()
            proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                     str(live / "ops" / "deploy.ps1"), "-Source", str(src), "-SkipDashboard", *common],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace")
            started.append(proc)
            draining = wait_until(lambda: (health() or {}).get("draining"), 90)
            time.sleep(8)  # it must keep waiting for the call
            still = health() or {}
            waited = draining and proc.poll() is None and still.get("release") == a_id
            ended = py("from app.db import SessionLocal, utcnow; from app.models import Call; from sqlalchemy import update\n"
                       "with SessionLocal() as db:\n"
                       "    db.execute(update(Call).where(Call.uuid == 'check-live-call').values(status='completed', "
                       "end_reason='hangup', ended_at=utcnow())); db.commit()")
            try:
                out, _ = proc.communicate(timeout=240)
            except subprocess.TimeoutExpired:
                kill_tree(proc.pid)
                out, _ = proc.communicate()
            b_id = live_id()
            h = health() or {}
            unclean = [t for t in Hook.texts if "unclean_restart" in t]
            acts = [a for (a,) in db_rows("SELECT action FROM activity_log WHERE action LIKE 'admin.%' ORDER BY id")]
            call = db_rows("SELECT status, end_reason FROM calls WHERE uuid = 'check-live-call'")
            if not check("3. with a call in progress the deploy pauses new calls and waits; then the new release runs",
                         add.returncode == 0 and ended.returncode == 0 and waited and proc.returncode == 0
                         and b_id and b_id != a_id and "-dirty-" in b_id and h.get("release") == b_id
                         and not h.get("draining") and "planned restart" in sup_log() and not unclean
                         and acts[:2] == ["admin.drain", "admin.restart"] and call == [("completed", "hangup")]
                         and f"deployed {b_id} (was {a_id})" in history(),
                         f"waited: {bool(waited)}; now {h.get('release')}; activity {acts}; call {call}; "
                         f"unclean alerts {len(unclean)}"):
                for line in out.splitlines()[-15:]:
                    print("        " + line)
                print(sup_log()[-1500:])
            # ------------------------------------------------------------ 4. code that does not load
            rel = src / "backend" / "app" / "release.py"
            good = rel.read_bytes()
            rel.write_bytes(good + b"\nthis is not python (\n")
            r = ps(live / "ops" / "deploy.ps1", "-Source", str(src), "-SkipDashboard", *common)
            h = health() or {}
            if not check("4. a release whose code does not load is refused before anything live changes",
                         r.returncode != 0 and "does not load" in (r.stdout + r.stderr) and live_id() == b_id
                         and h.get("release") == b_id and not h.get("draining"),
                         f"live {live_id()}"):
                show(r)
            # ------------------------------------------------------------ 5. loads, but cannot start
            rel.write_bytes(good.replace(b'def database_problem(db_path: str | None) -> str | None:\n',
                                         b'def database_problem(db_path: str | None) -> str | None:\n'
                                         b'    return "broken on purpose by ops/check-deploy.py"\n').replace(
                b'def database_problem(db_path: str | None) -> str | None:\r\n',
                b'def database_problem(db_path: str | None) -> str | None:\r\n'
                b'    return "broken on purpose by ops/check-deploy.py"\r\n'))
            r = ps(live / "ops" / "deploy.ps1", "-Source", str(src), "-SkipDashboard", *common, timeout=900)
            back = wait_until(lambda: (lambda x: x if x and x.get("release") == b_id else None)(health()), 120)
            if not check("5. a release that cannot start is rolled back by itself; calls allowed again",
                         r.returncode != 0 and "runs again" in (r.stdout + r.stderr) and live_id() == b_id and back
                         and not back.get("draining") and "FAILED" in history(),
                         f"live {live_id()}, health {back and back.get('release')}"):
                show(r, 25)
                print(sup_log()[-1500:])
            rel.write_bytes(good)
            # ------------------------------------------------------------ 6. rollback
            r = ps(live / "ops" / "rollback.ps1", "-ReleasesRoot", str(releases), "-Live", str(live), "-Port", str(PORT),
                   "-DashboardPort", str(DASH_PORT), "-DrainTimeoutMin", "3", "-SkipDashboard")
            h = wait_until(lambda: (lambda x: x if x and x.get("release") == a_id else None)(health()), 60)
            if not check("6. rollback.ps1 puts the release before back",
                         r.returncode == 0 and live_id() == a_id and h and f"deployed {a_id} (was {b_id})" in history(),
                         f"live {live_id()}"):
                show(r)
            kill_tree(sup.pid)
            wait_until(lambda: listener(PORT) is None, 20)

        if "dashboard" in groups:  # ---------------------------------- 7. the dashboard
            r = ps(root / "ops" / "deploy.ps1", "-Source", str(src), "-DryRun", *[a.replace(str(live), str(work / "live-d"))
                                                                                 for a in common])
            folders = sorted((d for d in releases.iterdir() if (d / "frontend" / ".next" / "BUILD_ID").exists()),
                             key=lambda d: d.stat().st_mtime)
            built = folders[-1] if folders else None
            if not check("7a. the release's dashboard is built when the release is made", r.returncode == 0 and built,
                         f"{built.name if built else 'none'}"):
                show(r, 25)
            if built:
                live_d = work / "live-d"
                junction(live_d, built)
                dsup = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                         str(live_d / "ops" / "heer-supervisor.ps1"), "-Part", "dashboard", "-Root",
                                         str(live_d), "-Port", str(DASH_PORT), "-HealthEverySec", "3",
                                         "-HealthTimeoutSec", "5", "-StartGraceSec", "90", "-BusyRecheckSec", "3"],
                                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                started.append(dsup)
                up = wait_until(lambda: http_ok(f"http://127.0.0.1:{DASH_PORT}/"), 120)
                first_pid = listener(DASH_PORT)
                # the deploy's dashboard step: stop it; its supervisor starts it again from the junction
                restart = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                     f". '{root / 'ops' / 'heer-release-common.ps1'}'; Restart-Dashboard '{live_d}' {DASH_PORT}"],
                    env=env, capture_output=True, text=True, timeout=240)
                again = wait_until(lambda: http_ok(f"http://127.0.0.1:{DASH_PORT}/") and
                                   listener(DASH_PORT) not in (None, first_pid), 60)
                if not check("7b. the supervised dashboard runs and is restarted from the junction",
                             up and first_pid and again and "running the new release" in restart.stdout,
                             f"first PID {first_pid}, now {listener(DASH_PORT)}"):
                    print(restart.stdout[-800:], restart.stderr[-800:])
                    print(sup_log("dashboard")[-1500:])
                kill_tree(dsup.pid)
                wait_until(lambda: listener(DASH_PORT) is None, 20)
    finally:
        for p in started:
            if p.poll() is None:
                kill_tree(p.pid)
        for port in (PORT, DASH_PORT):
            pid = listener(port)
            if pid and pid != os.getpid():
                kill_tree(pid)
        server.shutdown()
        time.sleep(1)
        if args.keep:
            print(f"kept: {work}")
        else:
            remove_tree(work)
    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed" + (f"; failed: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
