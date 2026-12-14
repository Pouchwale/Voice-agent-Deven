"""Security S2 (14 Dec 2026): access protection. Host names (DNS rebinding), login limits and logout, webhook tokens
before any body is read, request size, recordings only for recent calls, Plivo's signature, a campaign starts only
with the confirmed number of leads, and the AI limit on a re-analysis."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import security
from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.main import app
from app.models import Call, Lead
from app.services import plivo, spend_caps, telephony, webhook_signature

settings = get_settings()
LOCAL = ("127.0.0.1", 50000)
REMOTE = ("203.0.113.7", 50000)
TUNNEL = {"X-Forwarded-For": "198.51.100.23"}


@pytest.fixture(autouse=True)
def _fresh_limits():
    security._attempts.clear()
    yield
    security._attempts.clear()


# ---------------------------------------------------------------- host names
@pytest.mark.parametrize("host, ok", [
    ("localhost:8100", True), ("127.0.0.1:8100", True), ("[::1]:8100", True), ("agent.example.com", True),
    ("testserver", True), ("evil.example:8100", False), ("", False), ("localhost.evil.example", False),
])
def test_only_this_pc_and_the_tunnel_host_are_answered(host, ok):
    assert security.host_allowed(host) is ok


def test_a_rebinding_page_cannot_read_the_api_from_this_pc():
    with TestClient(app, client=LOCAL) as c:
        assert c.get("/api/leads").status_code == 200
        r = c.get("/api/leads", headers={"Host": "attacker.example:8100"})
        assert r.status_code == 421
        assert c.get("/api/health", headers={"Host": "attacker.example"}).status_code == 421


def test_the_host_check_has_a_rollback_switch(monkeypatch):
    monkeypatch.setattr(settings, "host_check", False)
    with TestClient(app, client=LOCAL) as c:
        assert c.get("/api/leads", headers={"Host": "attacker.example"}).status_code == 200


# ---------------------------------------------------------------- login
@pytest.fixture()
def password(monkeypatch):
    monkeypatch.setattr(settings, "dashboard_password", "s3cret-pass")
    security._KEY.clear()
    yield "s3cret-pass"
    security._KEY.clear()


def test_wrong_passwords_in_the_header_are_limited_like_logins(password):
    with TestClient(app, client=LOCAL) as c:
        codes = [c.get("/api/leads", headers={**TUNNEL, "Authorization": "Bearer wrong"}).status_code for _ in range(7)]
        assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]
        # another client is not locked out by the first one's guesses
        other = c.get("/api/leads", headers={"X-Forwarded-For": "198.51.100.99", "Authorization": f"Bearer {password}"})
        assert other.status_code == 200


def test_logout_ends_the_session_on_the_server(password):
    with TestClient(app, client=LOCAL) as c:
        assert c.post("/api/auth/login", json={"password": password}, headers=TUNNEL).status_code == 200
        cookie = c.cookies.get(security.COOKIE)
        assert cookie and c.get("/api/leads", headers=TUNNEL).status_code == 200
        c.post("/api/auth/logout", headers=TUNNEL)
        c.cookies.set(security.COOKIE, cookie)  # a copy of the old cookie, kept somewhere
        assert c.get("/api/leads", headers=TUNNEL).status_code == 401


def test_the_session_key_is_not_the_password_alone(password):
    import hashlib
    import hmac
    import time

    issued = str(int(time.time()))
    old_key = hashlib.sha256(("va-session:" + password).encode()).digest()  # how it was made before S2
    forged = f"{issued}.{hmac.new(old_key, issued.encode(), hashlib.sha256).hexdigest()}"
    assert not security.valid_session(forged)
    assert security.valid_session(security.make_session())


# ---------------------------------------------------------------- webhooks
@pytest.mark.parametrize("path", ["stream-status", "record-start"])
def test_every_call_webhook_checks_its_token(path):
    with TestClient(app, client=REMOTE) as c:
        assert c.post(f"/plivo/{path}/some-call/wrong-token", data={"Event": "x"}).status_code == 403
        assert c.post(f"/plivo/{path}/some-call/{telephony.url_token('some-call')}", data={"Event": "x"}).status_code == 200


def test_tokens_refuse_everything_without_the_provider_auth_token(monkeypatch):
    tok = plivo.url_token("abc")
    monkeypatch.setattr(settings, "plivo_auth_token", "")
    assert not plivo.verify_token("abc", tok) and not plivo.verify_token("abc", plivo.url_token("abc"))


def test_an_oversized_webhook_body_is_refused_before_it_is_read():
    with TestClient(app, client=REMOTE) as c:
        r = c.post(f"/plivo/stream-status/x/{telephony.url_token('x')}", content=b"a" * (300 * 1024),
                   headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert r.status_code == 413


def _finished_call(ended_hours_ago: float) -> str:
    import uuid

    with SessionLocal() as db:
        lead = Lead(name="Rec", phone=f"+9197{uuid.uuid4().int % 10**8:08d}")
        db.add(lead)
        db.flush()
        call = Call(uuid=str(uuid.uuid4()), lead_id=lead.id, status="completed", to_number=lead.phone,
                    ended_at=utcnow() - timedelta(hours=ended_hours_ago))
        db.add(call)
        db.commit()
        return call.uuid


@pytest.mark.parametrize("hours, url, kept", [
    (1, "https://media.plivo.com/v1/Account/X/Recording/r1.mp3", True),
    (7, "https://media.plivo.com/v1/Account/X/Recording/r2.mp3", False),  # an old call: a replayed link
    (1, "https://evil.example/r3.mp3", False),                             # not the provider's storage
])
def test_a_recording_link_is_kept_only_for_a_recent_call_on_provider_storage(hours, url, kept):
    uid = _finished_call(hours)
    with TestClient(app, client=REMOTE) as c:
        assert c.post(f"/plivo/recording/{uid}/{telephony.url_token(uid)}", data={"RecordUrl": url}).status_code == 200
    with SessionLocal() as db:
        assert (db.scalar(select(Call.recording_url).where(Call.uuid == uid)) == url) is kept


def test_a_recording_redirect_may_not_leave_the_provider_storage():
    assert telephony.is_recording_url("https://s3.amazonaws.com/recordings/x.mp3")
    assert not telephony.is_recording_url("http://127.0.0.1:8100/api/leads")


# ---------------------------------------------------------------- Plivo's own signature
def _signed_headers(url: str, params: dict, nonce: str = "12345678901234567890") -> dict:
    sig = webhook_signature.expected(settings.plivo_auth_token, "POST", url, params, nonce)
    return {"X-Plivo-Signature-V3": sig, "X-Plivo-Signature-V3-Nonce": nonce}


def test_the_signature_is_checked_and_only_logged_by_default(monkeypatch):
    monkeypatch.setattr(telephony, "name", lambda: "plivo")
    webhook_signature._STATS.clear()
    path = f"/plivo/stream-status/c1/{telephony.url_token('c1')}"
    params = {"Event": "StartStream"}
    with TestClient(app, client=REMOTE) as c:
        good = _signed_headers(settings.public_base_url.rstrip("/") + path, params)
        assert c.post(path, data=params, headers=good).status_code == 200
        assert c.post(path, data=params, headers={**good, "X-Plivo-Signature-V3": "AAAA"}).status_code == 200
        assert c.post(path, data=params).status_code == 200
    assert webhook_signature.stats() == {"ok": 1, "MISMATCH": 1, "missing": 1}


def test_an_enforced_signature_refuses_a_forgery(monkeypatch):
    monkeypatch.setattr(telephony, "name", lambda: "plivo")
    monkeypatch.setattr(settings, "plivo_signature", "enforce")
    path = f"/plivo/stream-status/c2/{telephony.url_token('c2')}"
    params = {"Event": "StartStream"}
    with TestClient(app, client=REMOTE) as c:
        assert c.post(path, data=params).status_code == 403
        good = _signed_headers(settings.public_base_url.rstrip("/") + path, params)
        assert c.post(path, data=params, headers=good).status_code == 200


def test_the_signed_string_follows_plivos_rule():
    base = webhook_signature.base_string("POST", "https://h.example/plivo/x?b=2&a=1", {"Z": "9", "A": "1"})
    assert base == "https://h.example/plivo/x?a=1&b=2.A1Z9"
    assert webhook_signature.base_string("GET", "https://h.example/p?b=2", {"a": "1"}) == "https://h.example/p?a=1&b=2"


# ---------------------------------------------------------------- costly and wide actions
def test_a_campaign_starts_only_with_the_confirmed_number_of_leads():
    with TestClient(app, client=LOCAL) as c:
        ids = [c.post("/api/leads", json={"name": f"Conf {i}", "phone": f"+91977700{i:04d}"}).json()["id"] for i in range(2)]
        camp = c.post("/api/campaigns", json={"name": "Confirm me", "lead_ids": ids, "concurrency": 1,
                                              "respect_call_window": False}).json()
        assert c.post(f"/api/campaigns/{camp['id']}/start").status_code == 409
        r = c.post(f"/api/campaigns/{camp['id']}/start?confirm_count=5")
        assert r.status_code == 409 and "2 are waiting" in r.json()["detail"]
        ok = c.post(f"/api/campaigns/{camp['id']}/start?confirm_count=2")
        assert ok.status_code == 200 and ok.json()["status"] == "running"
        c.post(f"/api/campaigns/{camp['id']}/pause")


def test_a_reanalysis_respects_the_monthly_ai_limit(monkeypatch):
    uid = _finished_call(1)
    monkeypatch.setattr(spend_caps, "call_blocker", lambda cfg, model: "This month's AI spending limit is reached")
    with TestClient(app, client=LOCAL) as c:
        r = c.post(f"/api/calls/{uid}/reanalyze")
        assert r.status_code == 409 and "limit" in r.json()["detail"]
