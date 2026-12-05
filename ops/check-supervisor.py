"""Checks ops/heer-supervisor.ps1 with real processes on a spare port (WS4a of the P0 plan: the plan's 4a tests).

Never touches the live Heer: port 8101 (live is 8100), a throwaway data folder (database, logs, recordings), a copy
of the code without backend/.env (it refuses to run where one exists), outbound internet blocked for everything it
starts, and the alert channel is a small listener on 127.0.0.1. It checks that:
  1. the supervisor starts the backend and it answers /api/health;
  2. killed, the backend is back within 60 s (the plan's acceptance);
  3. frozen (not answering), the backend is restarted after 3 failed health checks, and once up again it sends an
     alert saying why (the supervisor's note);
  4. when the supervisor is killed, the backend goes with it (no orphan keeps the port);
  5. while the port is taken, no second copy starts; once it is free, the backend starts;
  6. a backend that can't start: after 3 failed starts the supervisor sends a "backend_down" alert;
  7. the tunnel part, with a stand-in for ngrok: restarted when its tunnel disappears, with a "tunnel_restarted" alert,
     and the stand-in goes when the supervisor is killed.
  8. (W3-3.3) keep-awake: while the backend says the PC must stay awake (a stand-in answers GET /api/ops/awake), the
     supervisor holds Windows awake (read back from Windows itself: CallNtPowerInformation, no admin needed); when it
     says no, or the supervisor stops, the PC may sleep again. Check 6 also wants "down since HH:MM" in the one
     backend_down alert, and no second one.

    <python> ops/check-supervisor.py [--root D:\\Heer-dev-ws4a] [--python <backend venv python.exe>]

About 4 minutes. Prints PASS or FAIL for each check; exit code 0 when all pass."""
from __future__ import annotations

import argparse
import ctypes
import http.server
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

PORT = 8101
API_PORT = 4049  # the stand-in ngrok's local API (the live ngrok uses 4040)
FAKE_URL = "https://heer-check.example.ngrok.app"
NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

FAKE_NGROK_CS = r"""
using System; using System.Net; using System.Net.Sockets; using System.Text;
public static class FakeNgrok {
    // Accepts ngrok's arguments; serves {"tunnels":[...]} on 127.0.0.1:FAKE_NGROK_API_PORT. FAKE_NGROK_MODE:
    // "ok" keeps the tunnel listed; "lose-after:N" lists it for N seconds, then an empty list.
    public static int Main(string[] args) {
        string url = "";
        for (int i = 0; i + 1 < args.Length; i++) { if (args[i] == "--url") url = args[i + 1]; }
        int port = int.Parse(Environment.GetEnvironmentVariable("FAKE_NGROK_API_PORT") ?? "4049");
        string mode = Environment.GetEnvironmentVariable("FAKE_NGROK_MODE") ?? "ok";
        double loseAfter = mode.StartsWith("lose-after:") ? double.Parse(mode.Substring(11)) : -1;
        DateTime started = DateTime.UtcNow;
        TcpListener listener = new TcpListener(IPAddress.Loopback, port);
        listener.Start();
        Console.WriteLine("fake ngrok: " + url + " on api port " + port);
        while (true) {
            using (TcpClient client = listener.AcceptTcpClient()) {
                NetworkStream stream = client.GetStream();
                byte[] buffer = new byte[8192];
                stream.Read(buffer, 0, buffer.Length);
                bool lost = loseAfter >= 0 && (DateTime.UtcNow - started).TotalSeconds > loseAfter;
                string body = lost ? "{\"tunnels\":[]}" : "{\"tunnels\":[{\"public_url\":\"" + url + "\"}]}";
                string head = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                              + Encoding.UTF8.GetByteCount(body) + "\r\n\r\n";
                byte[] reply = Encoding.UTF8.GetBytes(head + body);
                stream.Write(reply, 0, reply.Length);
            }
        }
    }
}
"""


class Awake(http.server.BaseHTTPRequestHandler):
    """A stand-in for the backend's GET /api/ops/awake, answering what the check sets."""
    keep = False

    def do_GET(self):  # noqa: N802
        body = json.dumps({"keep_awake": Awake.keep, "why": "check says " + ("yes" if Awake.keep else "no")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def system_kept_awake() -> bool:
    """Whether any program now holds Windows awake (ES_SYSTEM_REQUIRED in the system's execution state)."""
    state = ctypes.c_ulong()
    ctypes.windll.powrprof.CallNtPowerInformation(16, None, 0, ctypes.byref(state), ctypes.sizeof(state))
    return bool(state.value & 0x1)


class Hook(http.server.BaseHTTPRequestHandler):
    """The alert channel: a team-chat webhook that keeps what it was sent."""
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


def healthy() -> bool:
    try:
        with NO_PROXY_OPENER.open(f"http://127.0.0.1:{PORT}/api/health", timeout=2) as r:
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


def kill(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)


def suspend(pid: int) -> bool:
    """Freeze every thread of the process (it stays alive, holding its port, but answers nothing)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    ntdll.NtSuspendProcess.argtypes = [ctypes.c_void_p]
    ntdll.NtSuspendProcess.restype = ctypes.c_long
    handle = kernel32.OpenProcess(0x0800, False, pid)  # PROCESS_SUSPEND_RESUME
    if not handle:
        return False
    try:
        return ntdll.NtSuspendProcess(handle) == 0
    finally:
        kernel32.CloseHandle(handle)


def alerts_in_db(db: Path, kind: str) -> list[str]:
    if not db.exists():
        return []
    con = sqlite3.connect(str(db))
    try:
        return [row[0] for row in con.execute("SELECT text FROM alerts WHERE kind = ? ORDER BY id", (kind,))]
    except sqlite3.Error:
        return []
    finally:
        con.close()


def hook_texts(kind: str) -> list[str]:
    return [t for t in Hook.texts if f"Kind: {kind}" in t]


def main() -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(here.parent), help="the copy of the project to run (no backend/.env)")
    ap.add_argument("--python", default="", help="the backend's Python (default: <root>/backend/.venv/Scripts/python.exe)")
    ap.add_argument("--only", default="backend,port,crash,tunnel,awake",
                    help="which groups to run: backend (checks 1-4), port (5), crash (6), tunnel (7), awake (8)")
    ap.add_argument("--keep", action="store_true", help="keep the throwaway folder (logs, database) for a look")
    args = ap.parse_args()
    groups = {g.strip() for g in args.only.split(",")}
    root = Path(args.root).resolve()
    python = args.python or str(root / "backend" / ".venv" / "Scripts" / "python.exe")
    if (root / "backend" / ".env").exists():
        print(f"refused: {root} has backend/.env. Run this on a copy without real keys.")
        return 2
    if listener(PORT) or listener(API_PORT):
        print(f"refused: port {PORT} or {API_PORT} is already in use")
        return 2
    supervisor_script = root / "ops" / "heer-supervisor.ps1"
    work = Path(tempfile.mkdtemp(prefix="heer-supervisor-check-"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def env_for(data: Path, database: Path | None = None) -> dict:
        env = dict(os.environ)
        for key in ("OPENAI_API_KEY", "SARVAM_API_KEY", "PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN", "VOBIZ_AUTH_ID",
                    "VOBIZ_AUTH_TOKEN", "SMTP_HOST", "ALERT_EMAIL_TO", "DASHBOARD_PASSWORD"):
            env[key] = ""
        env.update({
            "DATABASE_URL": f"sqlite:///{(database or data / 'check.db').as_posix()}",
            "RECORDINGS_DIR": str(data / "recordings"),
            "PUBLIC_BASE_URL": f"http://localhost:{PORT}", "INBOUND_CDR_SYNC": "false",
            "ALERT_WEBHOOK_URL": f"http://127.0.0.1:{server.server_address[1]}/hook",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
            "HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9",
            "NO_PROXY": "localhost,127.0.0.1",
        })
        return env

    started: list[subprocess.Popen] = []

    def make_db(env: dict) -> None:
        """A supervised backend refuses to start without its database (WS4b, audit T-5): make the throwaway one."""
        subprocess.run([python, "-B", "-c", "from app import models; from app.db import Base, engine; "
                        "Base.metadata.create_all(engine)"], cwd=str(root / "backend"), env=env, check=True,
                       capture_output=True, timeout=120)

    def supervise(data: Path, env: dict, *extra: str) -> subprocess.Popen:
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(supervisor_script),
               "-Root", str(root), "-Port", str(PORT), "-DataDir", str(data), "-Python", python,
               "-HealthEverySec", "3", "-HealthFailures", "3", "-HealthTimeoutSec", "3", "-StartGraceSec", "60",
               "-BusyRecheckSec", "3", *extra]
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        started.append(p)
        return p

    def log_text(data: Path, part: str = "backend") -> str:
        f = data / "logs" / f"supervisor-{part}.log"
        return f.read_text(encoding="utf-8", errors="replace") if f.exists() else ""

    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> bool:
        results.append((name, bool(ok), detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}{('  (' + detail + ')') if detail else ''}", flush=True)
        return bool(ok)

    def tail(data: Path, part: str = "backend", lines: int = 25) -> None:
        print("      supervisor log:")
        for line in log_text(data, part).splitlines()[-lines:]:
            print("        " + line)

    try:
        if "backend" in groups:  # ---------------------------------- 1-4: one supervised backend
            data = work / "a"
            make_db(env_for(data))
            sup = supervise(data, env_for(data))
            def supervisor_saw_healthy(n: int) -> bool:  # the supervisor's own view, not only this script's probe
                return log_text(data).count("healthy after") >= n

            t0 = time.monotonic()
            up = wait_until(lambda: healthy() and supervisor_saw_healthy(1), 120)
            check("1. the supervisor starts the backend", up, f"healthy after {time.monotonic() - t0:.0f} s")
            first = listener(PORT)
            if up and first:
                kill(first)
                t0 = time.monotonic()
                back = wait_until(lambda: healthy() and listener(PORT) not in (None, first), 90)
                took = time.monotonic() - t0
                check("2. killed, the backend is back within 60 s", back and took <= 60, f"{took:.0f} s")
                back = back and wait_until(lambda: supervisor_saw_healthy(2), 60)
                second = listener(PORT)
                if back and second:
                    frozen = suspend(second)
                    t0 = time.monotonic()
                    back = wait_until(lambda: healthy() and listener(PORT) not in (None, second), 120)
                    took = time.monotonic() - t0
                    said = wait_until(lambda: [t for t in alerts_in_db(data / "check.db", "unclean_restart")
                                               if "stopped answering its health check" in t], 30)
                    heard = wait_until(lambda: [t for t in hook_texts("unclean_restart")
                                                if "stopped answering its health check" in t], 15)
                    if not check("3. frozen, the backend is restarted and then says why", frozen and back and said and heard,
                                 f"frozen: {frozen}; back after {took:.0f} s; alert recorded: {bool(said)}; "
                                 f"alert delivered: {bool(heard)}"):
                        tail(data)
                        print("      unclean_restart alerts in the database:", alerts_in_db(data / "check.db", "unclean_restart"))
            current = listener(PORT)
            kill(sup.pid)
            freed = wait_until(lambda: listener(PORT) is None, 20)
            check("4. the backend stops with its supervisor", freed and current, f"backend PID {current}")
            if current and listener(PORT) == current:
                kill(current)

        if "port" in groups:  # -------------------------------------- 5: the port is taken
            data = work / "b"
            make_db(env_for(data))
            blocker = socket.socket()
            blocker.bind(("127.0.0.1", PORT))
            blocker.listen()
            sup = supervise(data, env_for(data))
            waited = wait_until(lambda: "not starting: port" in log_text(data), 30)
            alone = listener(PORT) == os.getpid()
            blocker.close()
            t0 = time.monotonic()
            up = wait_until(healthy, 90)
            if not check("5. no second copy while the port is taken; starts once it is free", waited and alone and up,
                         f"started {time.monotonic() - t0:.0f} s after the port was freed"):
                tail(data)
            current = listener(PORT)
            kill(sup.pid)
            wait_until(lambda: listener(PORT) is None, 20)
            if current and listener(PORT) == current:
                kill(current)

        if "crash" in groups:  # ------------------------------------- 6: a backend that can't start
            data = work / "c"
            sup = supervise(data, env_for(data, database=data / "no-such-folder" / "check.db"))
            t0 = time.monotonic()
            alerted = wait_until(lambda: hook_texts("backend_down"), 150)
            took = time.monotonic() - t0
            time.sleep(45)  # more failed starts: the alert must not be sent again (once per 30 min)
            n = len(hook_texts("backend_down"))
            since = bool(alerted) and " is down since " in alerted[0]
            if not check("6. after 3 failed starts the supervisor alerts once, saying since when",
                         alerted and "failed to start 3 times" in alerted[0] and since and n == 1,
                         f"after {took:.0f} s; 'down since': {since}; alerts sent: {n}"):
                tail(data)
            kill(sup.pid)
            wait_until(lambda: listener(PORT) is None, 20)

        if "tunnel" in groups:  # ------------------------------------ 7: the tunnel part
            data = work / "d"
            fake_dir = work / "fake"
            fake_dir.mkdir()
            (fake_dir / "fake.cs").write_text(FAKE_NGROK_CS, encoding="utf-8")
            built = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                                    f"Add-Type -Path '{fake_dir / 'fake.cs'}' -OutputAssembly '{fake_dir / 'ngrok.exe'}' "
                                    "-OutputType ConsoleApplication"], capture_output=True, text=True)
            if not (fake_dir / "ngrok.exe").exists():
                check("7. the tunnel part restarts a lost tunnel", False, "stand-in not built: " + built.stderr[-300:])
            else:
                env = env_for(data)
                env.update({"FAKE_NGROK_API_PORT": str(API_PORT), "FAKE_NGROK_MODE": "lose-after:6"})
                sup = supervise(data, env, "-Part", "tunnel", "-Ngrok", str(fake_dir / "ngrok.exe"), "-Url", FAKE_URL,
                                "-TunnelApiPorts", str(API_PORT))
                t0 = time.monotonic()
                alerted = wait_until(lambda: hook_texts("tunnel_restarted"), 120)
                took = time.monotonic() - t0
                restarted = wait_until(lambda: log_text(data, "tunnel").count("started PID") >= 2, 30)  # (3 s later)
                if not check("7. the tunnel part restarts a lost tunnel and says so", alerted and restarted,
                             f"alert after {took:.0f} s, then started again"):
                    tail(data, "tunnel")
                fake = wait_until(lambda: listener(API_PORT), 30)
                kill(sup.pid)
                gone = wait_until(lambda: listener(API_PORT) is None, 20)
                check("7b. the stand-in stops with its supervisor", gone and fake, f"stand-in PID {fake}")
                if listener(API_PORT):
                    kill(listener(API_PORT))
        if "awake" in groups:  # ------------------------------------- 8: keep-awake
            data = work / "e"
            make_db(env_for(data))
            awake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Awake)
            threading.Thread(target=awake.serve_forever, daemon=True).start()
            before = system_kept_awake()
            if before:
                check("8. keep-awake", False, "another program already holds Windows awake: can't tell ours apart")
            else:
                Awake.keep = True
                sup = supervise(data, env_for(data), "-AwakeUrl", f"http://127.0.0.1:{awake.server_address[1]}/")
                held = wait_until(lambda: system_kept_awake() and "keeping the PC awake" in log_text(data), 150)
                Awake.keep = False
                let_go = wait_until(lambda: not system_kept_awake() and "may sleep again" in log_text(data), 30)
                Awake.keep = True
                again = wait_until(system_kept_awake, 30)
                kill(sup.pid)
                gone = wait_until(lambda: not system_kept_awake(), 20)
                if not check("8. the supervisor holds the PC awake only while the backend says so, and lets go when "
                             "it stops", held and let_go and again and gone,
                             f"held: {bool(held)}; released on 'no': {bool(let_go)}; held again: {bool(again)}; "
                             f"released when the supervisor stopped: {bool(gone)}"):
                    tail(data)
                current = listener(PORT)
                wait_until(lambda: listener(PORT) is None, 20)
                if current and listener(PORT) == current:
                    kill(current)
            awake.shutdown()
    finally:
        for p in started:
            if p.poll() is None:
                kill(p.pid)
        for port in (PORT, API_PORT):
            pid = listener(port)
            if pid and pid != os.getpid():
                kill(pid)
        server.shutdown()
        time.sleep(1)
        if args.keep:
            print(f"kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed" + (f"; failed: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
