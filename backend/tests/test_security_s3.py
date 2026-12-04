"""SUPER S3-5 (5 Dec 2026): security and data. Each test is a finding proven on the code first."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.security import _attempts
from app.services import inbound_audio

settings = get_settings()


@pytest.fixture()
def lan_client(monkeypatch):
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    monkeypatch.setattr(settings, "dashboard_password", "correct horse battery staple")
    _attempts.clear()
    with TestClient(app, client=("192.168.1.50", 50000)) as c:
        yield c
    _attempts.clear()


def test_a_forged_forwarded_for_does_not_reset_the_login_limit(lan_client):
    """Before: the limit was keyed on the FIRST X-Forwarded-For entry, which any client writes itself: a new value per
    attempt meant unlimited password guesses (the backend listens on every interface, so the LAN can reach it)."""
    codes = [lan_client.post("/api/auth/login", json={"password": f"guess{i}"},
                             headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]


def test_behind_the_tunnel_the_proxys_own_entry_is_used(monkeypatch):
    """Through ngrok (the peer is this PC) the address ngrok appended (the last entry) is the client's; a forged first
    entry changes nothing."""
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    monkeypatch.setattr(settings, "dashboard_password", "correct horse battery staple")
    _attempts.clear()
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        codes = [c.post("/api/auth/login", json={"password": "x"},
                        headers={"X-Forwarded-For": f"6.6.6.{i}, 203.0.113.9"}).status_code for i in range(6)]
        other = c.post("/api/auth/login", json={"password": "x"}, headers={"X-Forwarded-For": "198.51.100.7"})
    _attempts.clear()
    assert codes == [401] * 5 + [429] and other.status_code == 401  # another real client is not locked out


# ---------------------------------------------------------------- retention: keep everything unless a person says otherwise
def _recorded_call(uuid: str, ended_days_ago: int, *, rel: str | None = None):
    from datetime import timedelta

    from app.db import SessionLocal, utcnow
    from app.models import Call

    rec = settings.recordings_dir
    rec.mkdir(parents=True, exist_ok=True)
    rel = rel or f"{rec.name}/{uuid}.wav"
    path = settings.recordings_dir.parent / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF")
    with SessionLocal() as db:
        db.add(Call(uuid=uuid, status="completed", ended_at=utcnow() - timedelta(days=ended_days_ago),
                    recording_path=rel, recording_url=f"https://api.plivo.example/rec/{uuid}.mp3"))
        db.commit()
    return path


def _call(uuid: str):
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Call

    with SessionLocal() as db:
        return db.scalar(select(Call).where(Call.uuid == uuid))


def test_retention_keeps_everything_by_default(monkeypatch):
    from app.services import retention

    started: list = []
    monkeypatch.setattr(retention, "_task", {"task": None})
    monkeypatch.setattr(retention, "spawn", lambda coro: started.append(coro.close()) or "task")

    import uuid as u
    tag = u.uuid4().hex[:8]
    old = _recorded_call(f"keep-{tag}", 400)
    assert settings.retention_recordings_days == 0 and retention.start() is False and started == []
    monkeypatch.setattr(settings, "retention_recordings_days", 30)
    assert retention.start() is True and len(started) == 1  # (a number of days set: the daily sweep starts)
    monkeypatch.setattr(settings, "retention_recordings_days", 0)
    assert retention.sweep(settings.retention_recordings_days) == {"calls": 0, "files": 0}
    assert old.exists() and _call(f"keep-{tag}").recording_url


def test_retention_removes_old_recordings_and_the_providers_link_only():
    from app.services import retention

    import uuid as u
    tag = u.uuid4().hex[:8]
    old = _recorded_call(f"old-{tag}", 40)
    new = _recorded_call(f"new-{tag}", 5)
    outside = _recorded_call(f"out-{tag}", 40, rel=f"elsewhere-{tag}.wav")  # (a path outside the recordings folder)
    retention.sweep(30)
    assert not old.exists() and _call(f"old-{tag}").recording_path is None and _call(f"old-{tag}").recording_url is None
    assert new.exists() and _call(f"new-{tag}").recording_path
    assert outside.exists()  # never deleted, though the call forgets it
    outside.unlink()
