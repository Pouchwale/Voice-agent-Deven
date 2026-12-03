"""Deploy safely (audit 2026-12-02, T-5; WS4b of the P0 plan).

Found by the audit: the live backend ran the folder that gets edited (half-finished edits went live twice on 1 Dec),
a shutdown ended live calls with an error, and /api/health said nothing about which code was running. Now the code runs
from a release folder with the data and .env named from outside (HEER_DATA_DIR / HEER_ENV_FILE or RELEASE.json), the
backend refuses to start without its database, health names the release, and a local-only drain pauses new calls and
waits for live ones before a restart. Each test below is one of the plan's tests for 4b.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import config, release
from app.db import SessionLocal, utcnow
from app.main import app
from app.models import ACTIVE_CALL_STATUSES, ActivityLog, Call, Campaign, CampaignLead, Lead
from app.routers import admin as admin_mod
from app.services import call_manager as cm_mod
from app.services import alerts, inbound_audio, vobiz
from app.services import session as session_mod
from app.services.call_manager import DRAIN_MESSAGE, DRAIN_SUMMARY, CallError, manager
from app.services.dialer import Dialer, dialer

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM, fake_tts_rest

BACKEND = Path(__file__).resolve().parent.parent
LOCAL = ("127.0.0.1", 50000)
PREFIX = "+91975"  # this file's leads


# ---------------------------------------------------------------- where the data lives
def test_the_data_folder_and_env_file_come_from_the_environment_then_the_release_then_next_to_the_code(tmp_path):
    base = tmp_path / "release" / "backend"
    rel = {"data_dir": "D:/live/backend/data", "env_file": "D:/live/backend/.env"}
    env = {"HEER_DATA_DIR": str(tmp_path / "data"), "HEER_ENV_FILE": str(tmp_path / "keys.env")}
    got = config.resolve_paths(env, base, rel)
    assert (got["data_dir"], got["data_dir_from"]) == (tmp_path / "data", "env")
    assert (got["env_file"], got["env_file_from"]) == (tmp_path / "keys.env", "env")
    got = config.resolve_paths({"HEER_DATA_DIR": "  "}, base, rel)  # blank = not set
    assert (got["data_dir"], got["data_dir_from"]) == (Path("D:/live/backend/data"), "release")
    assert (got["env_file"], got["env_file_from"]) == (Path("D:/live/backend/.env"), "release")
    got = config.resolve_paths({}, base, {})
    assert (got["data_dir"], got["env_file"], got["data_dir_from"]) == (base / "data", base / ".env", "default")
    # the manifest PowerShell may write with a byte-order mark
    manifest = tmp_path / "RELEASE.json"
    manifest.write_bytes(b"\xef\xbb\xbf" + json.dumps({"id": "abc", "data_dir": "X:/d"}).encode())
    assert config.read_release(manifest) == {"id": "abc", "data_dir": "X:/d"}
    manifest.write_text("not json", encoding="utf-8")
    assert config.read_release(manifest) == {} and config.read_release(tmp_path / "missing.json") == {}


def _child_env(data: Path, env_file: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "RECORDINGS_DIR", "HEER_SUPERVISED")}
    env.update(HEER_DATA_DIR=str(data), HEER_ENV_FILE=str(env_file), PYTHONDONTWRITEBYTECODE="1")
    return env


def _run(code: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


def test_every_data_path_follows_the_data_folder(tmp_path):
    """Database, recordings, the log, voice clips, the running flag and the supervisor note: all in HEER_DATA_DIR."""
    data = tmp_path / "heer data"  # a space, like "D:/GP3 Voice Agent"
    code = """
import json, logging
from logging.handlers import RotatingFileHandler
from app import config, main, release
from app.services import alerts, steady_voice
logs = [h.baseFilename for h in logging.getLogger().handlers if isinstance(h, RotatingFileHandler)]
print(json.dumps({"data_dir": str(config.DATA_DIR), "from": config.PATHS["data_dir_from"],
                  "env_file": str(config.ENV_FILE), "env_from": config.PATHS["env_file_from"],
                  "database": main.engine.url.database, "recordings": str(main.settings.recordings_dir),
                  "log": logs[0] if logs else None, "clips": str(steady_voice._folder()),
                  "flag": str(alerts.running_flag()), "note": str(alerts.supervisor_note_path()),
                  "planned": str(alerts.planned_restart_path())}))
"""
    r = _run(code, _child_env(data, tmp_path / "keys.env"))
    assert r.returncode == 0, r.stderr[-2000:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert (got["from"], got["env_from"]) == ("env", "env")
    assert Path(got["env_file"]) == tmp_path / "keys.env"
    for key in ("database", "recordings", "log", "clips", "flag", "note", "planned"):
        assert Path(got[key]).resolve().is_relative_to(data.resolve()), (key, got[key])


def test_outside_a_checkout_a_missing_or_empty_database_is_refused_before_anything_is_written(tmp_path):
    data = tmp_path / "wrong-folder"
    code = """
from fastapi.testclient import TestClient
from app.main import app
try:
    with TestClient(app):
        print("STARTED")
except RuntimeError as e:
    print("REFUSED:", e)
"""
    r = _run(code, _child_env(data, tmp_path / "keys.env"))
    assert "REFUSED: refusing to start: the database file" in r.stdout and "does not exist" in r.stdout, \
        r.stdout + r.stderr[-2000:]
    assert not (data / "voice_agent.db").exists()  # no empty database was created ...
    assert not (data / "backend_running.flag").exists()  # ... and nothing marked it as running
    assert "refusing to start" in (data / "logs" / "backend.log").read_text(encoding="utf-8")

    (data / "voice_agent.db").write_bytes(b"")  # a zero-byte file (a wrong path touched once)
    r = _run(code, _child_env(data, tmp_path / "keys.env"))
    assert "REFUSED: refusing to start: the database file" in r.stdout and "is empty" in r.stdout, r.stdout


def test_in_a_development_checkout_a_new_database_may_still_be_created(monkeypatch, tmp_path):
    monkeypatch.setattr(release, "RELEASE", {})
    monkeypatch.setattr(release, "PATHS", {**config.PATHS, "data_dir_from": "default"})
    assert release.database_problem(str(tmp_path / "new.db")) is None  # first run of a checkout
    monkeypatch.setattr(release, "RELEASE", {"id": "r1"})  # a release folder: never
    assert "does not exist" in release.database_problem(str(tmp_path / "new.db"))
    db = tmp_path / "ok.db"
    db.write_bytes(b"SQLite format 3\x00")
    assert release.database_problem(str(db)) is None and release.database_problem(":memory:") is None


# ---------------------------------------------------------------- health names the release
def test_health_reports_the_release_it_runs(monkeypatch):
    with TestClient(app, client=LOCAL) as c:
        h = c.get("/api/health").json()
        assert h["status"] == "ok" and h["draining"] is False and h["supervised"] is False
        assert h["kind"] == "checkout" and len(h["sha"]) == 40 and h["release"].startswith(h["sha"][:12])
        assert h["release"].endswith("-dirty") == bool(h["dirty"]) and h["started_at"].endswith("Z")
        monkeypatch.setattr(release, "RELEASE", {"id": "6808351abcde-dirty-1a2b3c4d", "sha": "6808351" + "0" * 33,
                                                 "dirty": True, "built_at": "2026-12-03T10:00:00"})
        release.info.cache_clear()
        monkeypatch.setenv("HEER_SUPERVISED", "1")
        try:
            h = c.get("/api/health").json()
        finally:
            release.info.cache_clear()
        assert (h["kind"], h["release"], h["dirty"], h["supervised"]) == ("release", "6808351abcde-dirty-1a2b3c4d",
                                                                          True, True)


# ---------------------------------------------------------------- drain: an update cuts no call
@pytest.fixture()
def client(monkeypatch):
    FakeSTT.instances.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(session_mod, "stream_reply", ScriptedLLM(["जी बिल्कुल।"]))
    monkeypatch.setattr(cm_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(inbound_audio, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    monkeypatch.setattr(admin_mod, "EXIT_DELAY_SEC", 0.05)
    exits: list[float] = []
    monkeypatch.setattr(admin_mod, "_exit", lambda: exits.append(time.time()))  # never a real Ctrl+C in a test
    dialed: list[str] = []

    async def fake_make_call(call_uuid, to, max_sec, caller_name=""):
        dialed.append(to)
        return f"vobiz-{call_uuid[:8]}"

    async def fake_hangup(pid):
        return True

    monkeypatch.setattr(vobiz, "make_call", fake_make_call)
    monkeypatch.setattr(vobiz, "hangup_call", fake_hangup)
    with SessionLocal() as db:  # running campaigns left by other tests would be dialed by this test's app
        parked = list(db.scalars(select(Campaign.id).where(Campaign.status == "running")).all())
        if parked:
            db.execute(update(Campaign).where(Campaign.id.in_(parked)).values(status="paused"))
            db.commit()
    try:
        with TestClient(app, client=LOCAL) as c:
            c.portal.call(dialer.stop)  # driven by hand below
            c.dialed, c.exits = dialed, exits
            yield c
    finally:
        manager.stop_drain()
        with SessionLocal() as db:
            db.execute(update(Call).where(Call.status.in_(ACTIVE_CALL_STATUSES), Call.to_number.like(f"{PREFIX}%"))
                       .values(status="failed", end_reason="error", ended_at=utcnow()))
            if parked:
                db.execute(update(Campaign).where(Campaign.id.in_(parked), Campaign.status == "paused")
                           .values(status="running"))
            db.commit()


_n = iter(range(10000, 99999))


def _lead() -> dict:
    phone = f"{PREFIX}{next(_n):07d}"
    with SessionLocal() as db:
        lead = Lead(name="Drain Lead", phone=phone)
        db.add(lead)
        db.commit()
        return {"id": lead.id, "phone": phone}


def _status(c, uuid: str) -> str:
    return c.get(f"/api/calls/{uuid}").json()["status"]


def _wait(cond, timeout: float = 8.0) -> None:
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError("condition not met in time")


def _activity(action: str) -> list[str]:
    with SessionLocal() as db:
        return list(db.scalars(select(ActivityLog.summary).where(ActivityLog.action == action)).all())


def test_a_drain_pauses_new_calls_and_waits_for_the_live_one_to_end_normally(client, monkeypatch):
    with SessionLocal() as db:  # calls other tests left open must not count as this test's live call
        db.execute(update(Call).where(Call.status.in_(ACTIVE_CALL_STATUSES))
                   .values(status="failed", end_reason="error", ended_at=utcnow()))
        db.commit()
    talking, waiting = _lead(), _lead()
    with SessionLocal() as db:  # a running campaign with a number still to dial
        camp = Campaign(name="drain", status="running", concurrency=3, max_attempts=2, retry_delay_min=15)
        db.add(camp)
        db.flush()
        db.add(CampaignLead(campaign_id=camp.id, lead_id=waiting["id"], status="pending", attempts=0))
        db.commit()
        cid = camp.id
    try:
        # a live call: dialed, answered, the media stream open and Heer talking
        r = client.post("/api/calls", json={"lead_id": talking["id"]})
        assert r.status_code == 201, r.text
        uuid = r.json()["uuid"]
        tok = vobiz.url_token(uuid)
        assert client.post(f"/vobiz/answer/{uuid}/{tok}", data={"CallUUID": f"prov-{uuid[:6]}"}).status_code == 200
        with client.websocket_connect(f"/vobiz/stream/{uuid}/{tok}") as ws:
            ws.send_text(json.dumps({"event": "start", "sequenceNumber": 0,
                                     "start": {"callId": f"prov-{uuid[:6]}", "streamId": "s-1", "tracks": ["inbound"],
                                               "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000}}}))
            _wait(lambda: uuid in manager.sessions)

            r = client.post("/api/admin/drain", json={"reason": "deploy of release test-1"},
                            headers={"X-Actor": "deploy script"})
            assert r.status_code == 200, r.text
            state = r.json()
            assert state["draining"] and state["reason"] == "deploy of release test-1"
            assert state["active_calls"] == 1 and state["calls"][0]["uuid"] == uuid
            assert client.get("/api/health").json()["draining"] is True

            # nothing new starts: Call now, a browser test, the campaign, an inbound caller
            r = client.post("/api/calls", json={"lead_id": waiting["id"]})
            assert r.status_code == 409 and r.json()["detail"] == DRAIN_MESSAGE
            with pytest.raises(CallError) as e:
                client.portal.call(manager.create_browser_call, None, "Test", None)
            assert e.value.reason == "draining"
            tried: list[int] = []
            real_start = manager.start_phone_call

            async def spy(lead_id, *a, **kw):
                tried.append(lead_id)
                return await real_start(lead_id, *a, **kw)

            monkeypatch.setattr(manager, "start_phone_call", spy)
            client.portal.call(Dialer()._tick)
            monkeypatch.setattr(manager, "start_phone_call", real_start)
            assert tried == []  # the dialer itself waits: it doesn't even try (the call check would refuse anyway)
            with SessionLocal() as db:
                item = db.scalar(select(CampaignLead).where(CampaignLead.campaign_id == cid))
                assert (item.status, item.attempts) == ("pending", 0)  # waits, no attempt used
            pid = f"drain-inb-{uuid[:6]}"
            r = client.post(f"/vobiz/inbound/{vobiz.inbound_token()}/answer",
                            data={"CallUUID": pid, "From": "919759990001", "To": "918000000000",
                                  "Direction": "inbound", "CallStatus": "ringing"})
            assert r.status_code == 200 and "<Stream" not in r.text and "<Hangup" in r.text, r.text
            with SessionLocal() as db:
                missed = db.scalar(select(Call).where(Call.provider_call_id == pid))
                assert (missed.status, missed.end_reason, missed.summary) == ("no_answer", "inbound_off", DRAIN_SUMMARY)
            assert client.dialed == [talking["phone"]]

            # the live call is never cut: no restart while it goes on
            r = client.post("/api/admin/restart")
            assert r.status_code == 409 and "still in progress" in r.json()["detail"]
            assert _status(client, uuid) in ACTIVE_CALL_STATUSES and client.exits == []

            # the customer ends the call the normal way
            r = client.post(f"/vobiz/hangup/{uuid}/{tok}",
                            data={"CallUUID": f"prov-{uuid[:6]}", "CallStatus": "completed", "HangupCauseCode": "4000"})
            assert r.status_code == 200
            _wait(lambda: _status(client, uuid) not in ACTIVE_CALL_STATUSES)
        assert client.get(f"/api/calls/{uuid}").json()["end_reason"] != "error"
        assert client.get("/api/admin/drain").json()["active_calls"] == 0

        # a restart needs the supervisor to start it again
        r = client.post("/api/admin/restart")
        assert r.status_code == 409 and "supervisor" in r.json()["detail"] and client.exits == []
        monkeypatch.setenv("HEER_SUPERVISED", "1")
        r = client.post("/api/admin/restart")
        assert r.status_code == 200 and r.json()["ok"] is True, r.text
        _wait(lambda: len(client.exits) == 1)
        planned = alerts.planned_restart_path()  # the supervisor's cue: a planned stop, start again at once
        assert planned.read_text(encoding="utf-8").startswith("deploy of release test-1, release ")
        planned.unlink()

        # an update called off: calls are allowed again
        r = client.delete("/api/admin/drain")
        assert r.status_code == 200 and r.json()["draining"] is False
        assert client.post("/api/calls", json={"lead_id": waiting["id"]}).status_code == 201
        _wait(lambda: _activity("admin.resume") != [])
        assert any("deploy of release test-1" in s for s in _activity("admin.drain"))
        assert any(s.startswith("Restarted Heer for an update") for s in _activity("admin.restart"))
    finally:
        with SessionLocal() as db:
            db.execute(update(Campaign).where(Campaign.id == cid).values(status="paused"))
            db.commit()


def test_a_drain_that_starts_while_the_dialer_plans_puts_its_numbers_back(client, monkeypatch):
    """The drain begins between the plan and the dial: the refused numbers go back unchanged, the campaign goes on."""
    lead = _lead()
    with SessionLocal() as db:
        camp = Campaign(name="drain-race", status="running", concurrency=3, max_attempts=2, retry_delay_min=15)
        db.add(camp)
        db.flush()
        db.add(CampaignLead(campaign_id=camp.id, lead_id=lead["id"], status="pending", attempts=0))
        db.commit()
        cid = camp.id
    from app.services import dialer as dialer_mod

    def window_then_drain(cfg):
        manager.start_drain("race")
        return True

    monkeypatch.setattr(dialer_mod, "in_call_window", window_then_drain)
    try:
        client.portal.call(Dialer()._tick)
        with SessionLocal() as db:
            item = db.scalar(select(CampaignLead).where(CampaignLead.campaign_id == cid))
            assert (item.status, item.attempts, item.last_call_uuid, item.skip_reason) == ("pending", 0, None, None)
            assert db.get(Campaign, cid).status == "running"
        assert client.dialed == []
    finally:
        with SessionLocal() as db:
            db.execute(update(Campaign).where(Campaign.id == cid).values(status="paused"))
            db.commit()


def test_a_restart_without_a_drain_is_refused(client, monkeypatch):
    monkeypatch.setenv("HEER_SUPERVISED", "1")
    r = client.post("/api/admin/restart")
    assert r.status_code == 409 and "Pause new calls first" in r.json()["detail"] and client.exits == []


def test_the_admin_controls_answer_only_on_this_computer(client, monkeypatch):
    from app import security

    tunnel = {"X-Forwarded-For": "203.0.113.9"}  # ngrok adds this; so would any proxy
    paths = (("GET", "/api/admin/drain"), ("POST", "/api/admin/drain"), ("DELETE", "/api/admin/drain"),
             ("POST", "/api/admin/restart"))
    for method, path in paths:
        r = client.request(method, path, headers=tunnel)
        assert r.status_code in (401, 403), (method, path, r.status_code)
    # even signed in with the dashboard password from another machine (the login gate lets that through): 403
    monkeypatch.setattr(security.settings, "dashboard_password", "pw-for-test")
    for method, path in paths:
        r = client.request(method, path, headers={**tunnel, "Authorization": "Bearer pw-for-test"})
        assert r.status_code == 403 and r.json()["detail"] == "Only from the computer Heer runs on", (method, path)
    assert client.get("/api/leads?limit=1", headers={**tunnel, "Authorization": "Bearer pw-for-test"}).status_code == 200
    assert manager.draining is None and client.exits == []


# ---------------------------------------------------------------- the deploy script
OPS = BACKEND.parent / "ops"


@pytest.mark.skipif(sys.platform != "win32", reason="the deploy scripts run in Windows PowerShell")
def test_the_deploy_notes_a_changed_package_list_but_not_other_line_endings(tmp_path):
    """3 Dec, the first dry run against the live folder: it said requirements.txt and package-lock.json differ from the
    installed ones although the text was the same (the live folder holds them with LF, the worktree with CRLF)."""
    release_dir, installed = tmp_path / "release", tmp_path / "live folder"  # a space, like "D:/GP3 Voice Agent"
    lists = {"backend/requirements.txt": "fastapi==0.115.0\nuvicorn==0.30.6\n",
             "frontend/package-lock.json": '{\n  "name": "heer",\n  "lockfileVersion": 3\n}\n'}
    for rel, text in lists.items():
        for root, eol in ((release_dir, b"\r\n"), (installed, b"\n")):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(text.encode().replace(b"\n", eol))

    def changed() -> list[str]:
        script = (f". '{OPS / 'heer-release-common.ps1'}'; "
                  f"Get-ChangedPackageLists '{release_dir}' '{installed}' | ForEach-Object {{ 'CHANGED ' + $_ }}")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        return [line[len("CHANGED "):] for line in r.stdout.splitlines() if line.startswith("CHANGED ")]

    assert changed() == []  # the same text with other line endings: no note
    (installed / "backend/requirements.txt").write_bytes(b"fastapi==0.115.0\nuvicorn==0.31.0\n")
    assert changed() == ["backend\\requirements.txt"]  # a real change is still noted
    (installed / "backend/requirements.txt").unlink()
    (installed / "frontend/package-lock.json").write_bytes(b'{\n  "name": "heer",\n  "lockfileVersion": 2\n}\n')
    assert changed() == ["frontend\\package-lock.json"]  # a list missing on one side is not compared (as before)
    deploy = (OPS / "deploy.ps1").read_text(encoding="ascii")  # (the file must stay ASCII for PowerShell 5.1)
    assert "Get-ChangedPackageLists $folder $DataHome" in deploy and "Get-FileHash" not in deploy


@pytest.mark.skipif(sys.platform != "win32", reason="the deploy scripts run in Windows PowerShell")
def test_the_deploy_refuses_a_source_that_lacks_the_live_code(tmp_path):
    """Roadmap A1, 3 Dec: a release built from an older folder (the main folder still at 6808351) would silently drop
    all the P0 work that runs. deploy.ps1 refuses a source whose git history lacks the live release's commit, and a
    source still at the commit of a live release that also held uncommitted changes."""
    repo = tmp_path / "source folder"  # a space, like "D:/GP3 Voice Agent"
    repo.mkdir()

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()

    git("init", "-q")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "test")

    def commit(text: str) -> str:
        (repo / "code.txt").write_text(text, encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "-m", text)
        return git("rev-parse", "HEAD")

    old, live, newer = commit("old"), commit("live"), commit("newer")
    git("checkout", "-q", "--detach", old)
    other = commit("a branch that never had the live commit")

    def problem(head: str, manifest: dict | None) -> str:
        git("checkout", "-q", "--detach", head)
        load = "$m = $null"
        if manifest is not None:
            (tmp_path / "live.json").write_text(json.dumps(manifest), encoding="utf-8")
            load = f"$m = [IO.File]::ReadAllText('{tmp_path / 'live.json'}') | ConvertFrom-Json"
        script = (f". '{OPS / 'heer-release-common.ps1'}'; {load}; "
                  f"$p = Get-SourceProblem '{repo}' $m; if ($p) {{ 'PROBLEM ' + $p }} else {{ 'OK' }}")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout.strip().splitlines()[-1]

    clean, dirty = {"sha": live, "dirty": False}, {"sha": live, "dirty": True}
    assert problem(live, clean) == "OK" and problem(newer, clean) == "OK"  # the live code, or work on top of it
    assert "does not contain the live release's commit" in problem(old, clean)  # an older folder
    assert "does not contain the live release's commit" in problem(other, clean)  # a branch that never had it
    assert "never committed" in problem(live, dirty)  # still at the commit a dirty live release was built from
    assert problem(newer, dirty) == "OK"
    assert "is not in the git history" in problem(newer, {"sha": "0123456789" * 4, "dirty": False})
    assert problem(newer, None) == "OK"  # the first deploy: nothing runs yet
    deploy = (OPS / "deploy.ps1").read_text(encoding="ascii")
    assert deploy.index("Get-SourceProblem $Source $liveManifest") < deploy.index("ls-files -z")  # before any file is read
