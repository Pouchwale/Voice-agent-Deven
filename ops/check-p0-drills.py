"""A2 drills: P0's failure paths on the real release, on a copy of the live data, with fake providers (roadmap A2).

Nothing here can reach a customer or spend money. The backend from the release folder runs on a spare port with a COPY
of the live database, fake keys, every provider address pointed at a fake server inside this script, and the rest of the
network blocked through a dead proxy. An isolation check runs first and stops everything if any of that does not hold.
The copy is deleted at the end (it holds customer data); the report quotes only the drill's own fake leads.

  python ops/check-p0-drills.py --out <folder for drills.md>
  python ops/check-p0-drills.py --release D:\\Heer-releases\\<id> --keep        (keep the work folder for a look)

Drills (P0 item, from the 2 Dec audit):
  D0  alert delivery (P-4): the Settings test alert reaches the (fake) team webhook
  D1  dial network error (T-2): the phone provider drops the connection; no lead's attempt is used, the campaign pauses
      and one alert goes out
  D2  dial refused by the phone provider (key rejected, HTTP 401; R24): no lead's attempt is used, the campaign pauses
      and the alert says the key was rejected
  D3  compliance refusal (T-12): Call now for a Do-Not-Call lead is refused before any provider is asked
  D4  drain (T-5): new calls are refused while draining and health says so; afterwards calls are allowed again
Run between 09:00 and 21:00 (the compliance gate's outer bounds).
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

LIVE_HOME = Path(r"D:\GP3 Voice Agent\backend")
PORT, FAKE_PORT, DEAD_PROXY = 8102, 8193, "http://127.0.0.1:9"
SECRET_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH")
DRILL_PHONES = [f"+9190000000{n:02d}" for n in range(11, 17)]  # only ever reach the fake provider in this script


def _silence_wav() -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 1600)
    return base64.b64encode(buf.getvalue()).decode()


class Fake:
    """Plivo (mode: drop / auth / ok), Sarvam text-to-speech, the team webhook; anything else answers 503."""

    def __init__(self) -> None:
        self.mode = "ok"
        self.requests: list[tuple[str, str, str]] = []
        self.alerts: list[str] = []
        self.lock = threading.Lock()
        self.wav = _silence_wav()

    def calls_placed(self, mode: str | None = None) -> int:
        with self.lock:
            return sum(1 for m, p, md in self.requests if m == "POST" and "/plivo/" in p and p.rstrip("/").endswith("/Call")
                       and (mode is None or md == mode))


def _handler(fake: Fake):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # quiet
            pass

        def _send(self, code: int, obj: dict) -> None:
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _any(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            with fake.lock:
                fake.requests.append((self.command, self.path, fake.mode))
            if "/plivo/" in self.path and self.path.rstrip("/").endswith("/Call") and self.command == "POST":
                if fake.mode == "drop":  # no answer at all: a network error for the caller
                    self.close_connection = True
                    return
                if fake.mode == "auth":
                    return self._send(401, {"api_id": "drill", "error": "authentication failed"})
                return self._send(201, {"api_id": "drill", "message": "call fired", "request_uuid": "drill-request"})
            if self.path.startswith("/sarvam/text-to-speech"):
                return self._send(200, {"request_id": "drill", "audios": [fake.wav]})
            if self.path.startswith("/alert"):
                try:
                    text = json.loads(body or b"{}").get("text", "")
                except ValueError:
                    text = body.decode(errors="replace")
                with fake.lock:
                    fake.alerts.append(str(text))
                return self._send(200, {"ok": True})
            return self._send(503, {"error": "not served by the A2 drill"})

        do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = _any

    return H


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:  # a client that gave up mid-answer is not news here
        if not isinstance(sys.exc_info()[1], (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            super().handle_error(request, client_address)


def _free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _read_env(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, str]] = []

    def add(self, drill: str, check: str, verdict: str, evidence: str) -> None:
        self.rows.append((drill, check, verdict, evidence))
        print(f"  {verdict:7} {drill} {check}: {evidence}")

    def markdown(self, release: str) -> str:
        lines = [f"# A2 drills on release {release}", "", f"Run {datetime.now():%Y-%m-%d %H:%M}, on a copy of the live data "
                 f"with fake providers and the network blocked (ops/check-p0-drills.py).", "",
                 "| Drill | Check | Verdict | Evidence |", "|---|---|---|---|"]
        lines += [f"| {d} | {c} | {v} | {e.replace('|', '/')} |" for d, c, v, e in self.rows]
        return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--release", type=Path, default=Path(r"D:\Heer-live"))
    ap.add_argument("--out", type=Path, required=True, help="folder for drills.md")
    ap.add_argument("--keep", action="store_true", help="keep the work folder (it holds a copy of customer data)")
    a = ap.parse_args(argv)
    now = datetime.now()
    if not 9 <= now.hour < 21:
        sys.exit("run the drills between 09:00 and 21:00: the compliance gate refuses every dial outside those hours")
    release = Path(os.path.realpath(a.release))
    manifest = json.loads((release / "RELEASE.json").read_text(encoding="utf-8-sig"))
    python = manifest.get("python") or str(LIVE_HOME / ".venv" / "Scripts" / "python.exe")
    for port in (PORT, FAKE_PORT):
        if not _free(port):
            sys.exit(f"port {port} is in use: not starting")
    work = Path(tempfile.mkdtemp(prefix="heer-a2-drill-"))
    data = work / "data"
    data.mkdir()
    rep = Report()
    print(f"release {manifest.get('id')}  work folder {work}")

    # ---------------------------------------------------------------- the copy, prepared for drills only
    copy = data / "voice_agent.db"
    src = sqlite3.connect(f"file:{(LIVE_HOME / 'data' / 'voice_agent.db').as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(copy)
    src.backup(dst)
    src.close()
    cfg = json.loads(dst.execute("SELECT data FROM agent_settings WHERE id = 1").fetchone()[0])
    cfg.update(inbound_enabled=False, review_enabled=False, outbound_enabled=True, call_window_start="09:00",
               call_window_end="21:00", call_days=[0, 1, 2, 3, 4, 5, 6], require_consent=False)
    dst.execute("UPDATE agent_settings SET data = ? WHERE id = 1", (json.dumps(cfg),))
    dst.execute("UPDATE campaigns SET status = 'paused' WHERE status = 'running'")  # only the drill's campaigns dial
    dst.commit()
    dst.close()

    # ---------------------------------------------------------------- fake keys, fake providers, no network
    fake = Fake()
    server = _QuietServer(("127.0.0.1", FAKE_PORT), _handler(fake))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{FAKE_PORT}"
    env_file = work / "drill.env"
    env_file.write_text("\n".join([
        "TELEPHONY_PROVIDER=plivo", "PLIVO_AUTH_ID=MADRILLA2NOTREAL0000", "PLIVO_AUTH_TOKEN=drill-token-not-real",
        "PLIVO_FROM_NUMBER=+919000000010", f"PLIVO_BASE_URL={base}/plivo", "OPENAI_API_KEY=sk-drill-not-a-real-key",
        "SARVAM_API_KEY=drill-not-a-real-key", f"SARVAM_BASE_URL={base}/sarvam",
        f"SARVAM_WS_URL=ws://127.0.0.1:{FAKE_PORT}/sarvam-ws", f"VOBIZ_BASE_URL={base}/vobiz",
        "PUBLIC_BASE_URL=https://a2-drill.invalid",
        "ALERTS_ENABLED=true", f"ALERT_WEBHOOK_URL={base}/alert", "ALERT_EMAIL_TO=", "SMTP_HOST=",
        "INBOUND_CDR_SYNC=false", "DASHBOARD_PASSWORD="]) + "\n", encoding="utf-8")
    child = {k: v for k, v in os.environ.items()
             if not any(w in k.upper() for w in SECRET_WORDS) and not k.upper().startswith(
                 ("PLIVO", "SARVAM", "OPENAI", "VOBIZ", "SMTP", "ALERT", "HEER_", "DATABASE_URL", "PUBLIC_BASE"))}
    child.update(HEER_DATA_DIR=str(data), HEER_ENV_FILE=str(env_file), HTTPS_PROXY=DEAD_PROXY, HTTP_PROXY=DEAD_PROXY,
                 ALL_PROXY=DEAD_PROXY, NO_PROXY="localhost,127.0.0.1", OPENAI_BASE_URL=f"{base}/openai/v1",
                 PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")

    proc = None
    try:
        # ------------------------------------------------------------ isolation, before anything starts
        secrets = [v for k, v in _read_env(LIVE_HOME / ".env").items() if any(w in k.upper() for w in SECRET_WORDS)
                   and len(v) >= 6]
        drill_text = env_file.read_text(encoding="utf-8") + "\n".join(child.values())
        leaked = sum(1 for v in secrets if v in drill_text)
        probe = subprocess.run([python, "-B", "-c", "import httpx; httpx.get('https://api.openai.com/v1/models', "
                                "timeout=6); httpx.get('https://api.plivo.com/', timeout=6)"],
                               env=child, capture_output=True, text=True, timeout=60)
        reachable = httpx.get(f"{base}/probe", trust_env=False, timeout=5).status_code == 503
        isolated = leaked == 0 and probe.returncode != 0 and reachable
        rep.add("Isolation", "no live secret, real network blocked, fake providers reachable",
                "PASS" if isolated else "FAIL",
                f"{len(secrets)} live secrets compared, {leaked} found in the drill; a request to OpenAI "
                f"{'failed (blocked)' if probe.returncode else 'WENT THROUGH'}; fake server {'answers' if reachable else 'silent'}")
        if not isolated:
            return 2

        out = open(work / "server.out", "w", encoding="utf-8")
        proc = subprocess.Popen([python, "-B", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
                                cwd=release / "backend", env=child, stdout=out, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        c = httpx.Client(base_url=f"http://127.0.0.1:{PORT}", trust_env=False, timeout=30,
                         headers={"X-Actor": "A2 drill"})
        health = None
        for _ in range(60):
            try:
                health = c.get("/api/health").json()
                break
            except httpx.HTTPError:
                time.sleep(1)
        log = data / "logs" / "backend.log"
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        own = health is not None and f"env file {env_file} (from env)" in text and f"data folder {data} (from env)" in text
        rep.add("Isolation", "the drill backend uses the copy and the fake keys", "PASS" if own else "FAIL",
                f"health {health and health.get('release')}; log names the drill's data folder and keys file: {own}")
        if not own:
            return 2

        def db():  # closed after each use: `with sqlite3.connect()` alone leaves it open and the copy locked
            return contextlib.closing(sqlite3.connect(f"file:{copy.as_posix()}?mode=ro", uri=True))

        def lead(i: int) -> int:
            r = c.post("/api/leads", json={"name": f"A2 drill {i}", "phone": DRILL_PHONES[i], "source": "A2 drill"})
            r.raise_for_status()
            return r.json()["id"]

        def campaign(name: str, ids: list[int]) -> int:
            r = c.post("/api/campaigns", json={"name": name, "lead_ids": ids, "concurrency": 1, "max_attempts": 2,
                                               "retry_delay_min": 1})
            r.raise_for_status()
            return r.json()["id"]

        def status(cid: int) -> str:
            with db() as conn:
                return conn.execute("SELECT status FROM campaigns WHERE id = ?", (cid,)).fetchone()[0]

        def items(cid: int) -> list[tuple[str, int]]:
            with db() as conn:
                return conn.execute("SELECT status, attempts FROM campaign_leads WHERE campaign_id = ? ORDER BY id",
                                    (cid,)).fetchall()

        # ------------------------------------------------------------ D0 alert delivery
        r = c.post("/api/alerts/test").json()
        for _ in range(20):
            if fake.alerts:
                break
            time.sleep(0.5)
        rep.add("D0", "the test alert reaches the team webhook", "PASS" if fake.alerts else "FAIL",
                f"channels {r.get('channels')}; webhook received {len(fake.alerts)} message(s)")

        # ------------------------------------------------------------ D1 network error while dialing
        before = len(fake.alerts)
        fake.mode = "drop"
        ids = [lead(i) for i in range(3)]
        cid = campaign("A2 drill: network error", ids)
        c.post(f"/api/campaigns/{cid}/start").raise_for_status()
        for _ in range(90):
            if status(cid) == "paused":
                break
            time.sleep(1)
        its = items(cid)
        rep.add("D1", "the campaign pauses after repeated network errors", "PASS" if status(cid) == "paused" else "FAIL",
                f"status {status(cid)} after {fake.calls_placed('drop')} dial(s) the provider dropped")
        rep.add("D1", "no lead's attempt is used", "PASS" if its and all(a == 0 for _, a in its) else "FAIL",
                f"items (status, attempts): {its}")
        for _ in range(15):  # the pause alert is sent just after the pause itself
            if any("paused" in t for t in fake.alerts[before:]):
                break
            time.sleep(1)
        time.sleep(2)
        new = fake.alerts[before:]
        rep.add("D1", "the team is told the campaign paused", "PASS" if any("paused" in t for t in new) else "FAIL",
                f"{len(new)} alert(s): {[t.splitlines()[0][:90] for t in new]}")

        # ------------------------------------------------------------ D2 key rejected while dialing (R24)
        before = len(fake.alerts)
        fake.mode = "auth"
        ids2 = [lead(i) for i in range(3, 5)]
        cid2 = campaign("A2 drill: key rejected", ids2)
        c.post(f"/api/campaigns/{cid2}/start").raise_for_status()
        deadline = time.time() + 80
        while time.time() < deadline and status(cid2) == "running" and not all(s == "failed" for s, _ in items(cid2)):
            time.sleep(2)
        for _ in range(15):  # the alert is sent just after the pause itself
            if any("rejected our API key" in t for t in fake.alerts[before:]):
                break
            time.sleep(1)
        its2, st2, new2 = items(cid2), status(cid2), fake.alerts[before:]
        if st2 == "running":
            c.post(f"/api/campaigns/{cid2}/pause")
        burned = sum(a for _, a in its2)
        told = any("paused" in t and "rejected our API key" in t for t in new2)
        rep.add("D2", "a rejected key pauses the campaign, keeps the list and tells the team (R24)",
                "PASS" if burned == 0 and st2 == "paused" and told else "FAIL",
                f"after {fake.calls_placed('auth')} refused dial(s): items {its2}, campaign {st2}, "
                f"{len(new2)} alert(s) {[t.splitlines()[0][:80] for t in new2]}")

        # ------------------------------------------------------------ D3 compliance refusal before any provider
        fake.mode = "ok"
        dnc = lead(5)
        c.patch(f"/api/leads/{dnc}", json={"status": "dnc"}).raise_for_status()
        placed = fake.calls_placed()
        r = c.post("/api/calls", json={"lead_id": dnc})
        text = log.read_text(encoding="utf-8", errors="replace")
        logged = f"compliance: lead {dnc} (manual) refused" in text
        rep.add("D3", "Call now for a Do-Not-Call lead is refused first", "PASS" if r.status_code == 409 and logged
                and fake.calls_placed() == placed else "FAIL",
                f"HTTP {r.status_code} {r.json().get('detail', '')!s:.70}; refusal logged: {logged}; provider asked: "
                f"{fake.calls_placed() - placed} time(s)")

        # ------------------------------------------------------------ D4 drain without a live call
        r1 = c.post("/api/admin/drain", json={"reason": "A2 drill"})
        h1 = c.get("/api/health").json()
        r2 = c.post("/api/calls", json={"lead_id": ids[0]})
        r3 = c.delete("/api/admin/drain")
        h2 = c.get("/api/health").json()
        ok4 = r1.status_code == 200 and h1.get("draining") is True and r2.status_code == 409 and \
            r3.status_code == 200 and h2.get("draining") is False
        rep.add("D4", "new calls wait while draining; allowed again after", "PASS" if ok4 else "FAIL",
                f"drain {r1.status_code}, health draining {h1.get('draining')}; Call now {r2.status_code} "
                f"{str(r2.json().get('detail', ''))[:60]}; resume {r3.status_code}, health draining {h2.get('draining')}")
        unexpected = sorted({p for m, p, _ in fake.requests if not p.startswith(("/plivo/", "/sarvam/", "/alert", "/probe"))})
        rep.add("Isolation", "nothing else was asked of any provider", "PASS" if not unexpected else "CHECK",
                f"{len(fake.requests)} request(s) to the fake providers; other paths: {unexpected[:5]}")
    finally:
        if proc is not None:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                pass
            # the venv's python.exe starts the real interpreter as a child: end the whole tree, by this PID only
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            out.close()
        server.shutdown()
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "drills.md").write_text(rep.markdown(manifest.get("id", "?")), encoding="utf-8")
        if a.keep:
            print(f"work folder kept (customer data inside, delete it after use): {work}")
        else:
            for _ in range(15):  # files are let go a moment after the process ends
                shutil.rmtree(work, ignore_errors=True)
                if not work.exists():
                    break
                time.sleep(1)
            print("work folder with the copy deleted" if not work.exists() else
                  f"WORK FOLDER NOT DELETED (customer data inside): delete {work} by hand")
    fails = [r for r in rep.rows if r[2] == "FAIL"]
    print(f"\n{len(rep.rows)} checks: {len(fails)} FAIL, {sum(1 for r in rep.rows if r[2] == 'FINDING')} FINDING. "
          f"Report: {a.out / 'drills.md'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
