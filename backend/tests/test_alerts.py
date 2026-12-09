"""Alerts that reach a person (audit 2026-12-02, P-4; WS3 of the P0 plan).

Every outage so far was found by somebody looking at the dashboard: the backend stopped and stayed down, AI and voice
credit ran out, campaigns paused, and nobody was told. Each trigger here must send exactly one alert, a channel that is
down must never touch a call, and no alert may carry customer details. All channels are fakes."""
from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque
from uuid import uuid4

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.config import get_settings
from app.db import SessionLocal
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.main import app
from app.models import ActivityLog, Alert, Call, Campaign, CampaignLead, Lead, TranscriptTurn
from app.services import alerts, call_manager as cm_mod, inbound_audio, plivo, preflight, session as session_mod
from app.services.call_manager import CallError, manager
from app.services.dialer import PROVIDER_ERROR_PAUSE, Dialer
from app.services.session import ERROR_LINE, CallSession

from .fakes import FakeSTT, FakeTransport, FakeTTSStream, fake_tts_rest, tone

settings = get_settings()
LOCAL = ("127.0.0.1", 50000)
CUSTOMER = {"name": "Meera Shah", "company": "Shah Namkeen", "city": "Rajkot"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    alerts.reset()
    preflight.reset()
    FakeSTT.instances.clear()
    FakeTTSStream.sentences.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(cm_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(manager, "_error_times", deque())  # provider errors of earlier tests don't count here
    yield
    alerts.reset()
    preflight.reset()


@pytest.fixture()
def since() -> int:
    """Alerts recorded by this test are the ones after this id (the test database is shared)."""
    with SessionLocal() as db:
        return db.scalar(select(func.max(Alert.id))) or 0


# ---------------------------------------------------------------- fake channels
class Webhook:
    """A team chat's incoming webhook: keeps every message posted to it."""

    def __init__(self, monkeypatch, status: int = 200, delay: float = 0.0):
        self.posts: list[dict] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            if delay:
                await asyncio.sleep(delay)
            self.posts.append(json.loads(request.content))
            return httpx.Response(status)

        transport = httpx.MockTransport(handler)
        monkeypatch.setattr(settings, "alert_webhook_url", "https://chat.example.com/v1/spaces/ops/messages")
        monkeypatch.setattr(alerts, "_http",
                            lambda: httpx.AsyncClient(transport=transport, timeout=alerts.DELIVERY_TIMEOUT_SEC))


class FakeSMTP:
    """smtplib.SMTP stand-in: keeps what was asked of it, or refuses the connection like a mail server that is down."""
    made: list["FakeSMTP"] = []
    refuse = False

    def __init__(self, host, port, timeout=None, context=None):
        if FakeSMTP.refuse:
            raise ConnectionRefusedError(10061, "No connection could be made")
        self.host, self.port, self.steps, self.messages = host, port, [], []
        FakeSMTP.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.steps.append("starttls")

    def login(self, user, password):
        self.steps.append(f"login {user}")

    def send_message(self, msg):
        self.messages.append(msg)


class FakeSMTPSSL(FakeSMTP):
    pass


@pytest.fixture()
def mailbox(monkeypatch):
    FakeSMTP.made.clear()
    FakeSMTP.refuse = False
    monkeypatch.setattr(alerts.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(alerts.smtplib, "SMTP_SSL", FakeSMTPSSL)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_user", "alerts@example.com")
    monkeypatch.setattr(settings, "smtp_password", "app-password")
    monkeypatch.setattr(settings, "alert_email_to", "ops@example.com, owner@example.com")
    yield FakeSMTP
    FakeSMTP.refuse = False


# ---------------------------------------------------------------- helpers
def _rows(since: int, kind: str | None = None) -> list[Alert]:
    with SessionLocal() as db:
        q = select(Alert).where(Alert.id > since)
        if kind:
            q = q.where(Alert.kind == kind)
        return list(db.scalars(q.order_by(Alert.id)))


async def _until(cond, timeout: float = 8.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time")


async def _delivered(since: int, kind: str) -> None:
    """Wait for the alert to be recorded (after every channel was tried), then a moment more for a duplicate."""
    await _until(lambda: _rows(since, kind))
    await asyncio.sleep(0.25)


def _wait_rows(since: int, kind: str, timeout: float = 8.0) -> list[Alert]:
    end = time.monotonic() + timeout
    while time.monotonic() < end and not _rows(since, kind):
        time.sleep(0.02)
    time.sleep(0.25)
    return _rows(since, kind)


def _phone() -> str:
    return f"+91948{uuid4().int % 10**7:07d}"


def _lead(phone: str) -> int:
    with SessionLocal() as db:
        lead = Lead(phone=phone, **CUSTOMER)
        db.add(lead)
        db.commit()
        return lead.id


def _campaign(name: str, items: int, *, dialing: bool = True) -> tuple[int, list[str]]:
    """A running campaign with `items` leads: 'dialing' (each with its call uuid) or 'pending'."""
    uuids = [f"alert-{uuid4().hex[:12]}" for _ in range(items)]
    with SessionLocal() as db:
        camp = Campaign(name=name, status="running", concurrency=2, max_attempts=3, retry_delay_min=15,
                        respect_call_window=False)
        db.add(camp)
        db.flush()
        for u in uuids:
            lead = Lead(phone=_phone(), **CUSTOMER)
            db.add(lead)
            db.flush()
            db.add(CampaignLead(campaign_id=camp.id, lead_id=lead.id, status="dialing" if dialing else "pending",
                                attempts=1 if dialing else 0, last_call_uuid=u if dialing else None))
        db.commit()
        return camp.id, uuids


def _status(campaign_id: int) -> str:
    with SessionLocal() as db:
        return db.get(Campaign, campaign_id).status


@contextlib.contextmanager
def _only_my_campaigns():
    """Campaigns other tests left running would be paused (or dialed) too: park them for this test."""
    with SessionLocal() as db:
        parked = list(db.scalars(select(Campaign.id).where(Campaign.status == "running")).all())
        if parked:
            db.execute(update(Campaign).where(Campaign.id.in_(parked)).values(status="paused"))
            db.commit()
    try:
        yield
    finally:
        if parked:
            with SessionLocal() as db:
                db.execute(update(Campaign).where(Campaign.id.in_(parked), Campaign.status == "paused")
                           .values(status="running"))
                db.commit()


def _no_customer_details(texts: list[str]) -> None:
    for text in texts:
        for detail in (*CUSTOMER.values(), "+91948", "+91947"):
            assert detail not in text, (detail, text)


# ---------------------------------------------------------------- an OpenAI quota error on a live call
class PhoneTransport(FakeTransport):
    channel = "phone"
    in_rate = 8000
    out_rate = 8000
    stt_encoding = "mulaw"


def _quota() -> openai.RateLimitError:
    body = {"message": "You exceeded your current quota, please check your plan and billing details.",
            "type": "insufficient_quota", "code": "insufficient_quota"}
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    return openai.RateLimitError(f"Error code: 429 - {{'error': {body}}}", response=httpx.Response(429, request=request),
                                 body=body)


async def _no_credit_llm(messages, cache_key=None):
    raise _quota()
    yield ""  # (an async generator, like stream_reply)


def _agent_lines(call_uuid: str) -> list[str]:
    with SessionLocal() as db:
        call_id = db.scalar(select(Call.id).where(Call.uuid == call_uuid))
        return list(db.scalars(select(TranscriptTurn.text).where(
            TranscriptTurn.call_id == call_id, TranscriptTurn.role == "agent").order_by(TranscriptTurn.id)))


def _quota_call(monkeypatch, since: int) -> CallSession:
    """A call whose every reply hits OpenAI's quota error: the customer speaks once and the call ends honestly."""
    monkeypatch.setattr(session_mod, "stream_reply", _no_credit_llm)

    async def scenario():
        call, lead_d = await manager.create_browser_call(_lead(_phone()), None, None)
        with SessionLocal() as db:
            call_id = db.scalar(select(Call.id).where(Call.uuid == call["uuid"]))
        t = PhoneTransport()
        cfg = dict(DEFAULT_AGENT_SETTINGS)
        cfg.update({"silence_timeout_sec": 30, "silence_final_wait_sec": 5, "filler_delay_ms": 5000})
        s = CallSession(call_id=call_id, call_uuid=call["uuid"], lead=lead_d, cfg=cfg, transport=t,
                        greeting_pcm=tone(300, t.out_rate, amp=0) or None, on_finished=manager.session_finished)
        manager.register(s)
        run = asyncio.create_task(s.run())
        await _until(lambda: s.greeted and s.state == "listening" and "error" in s.clips)
        await FakeSTT.instances[-1].say("हाँ जी बताइए")
        await _until(run.done, timeout=10)
        await _delivered(since, "openai_down")
        return s

    return asyncio.run(scenario())


def test_an_openai_quota_error_on_a_call_sends_one_alert(monkeypatch, since):
    """Two places report it (the reply that failed holds dialing, the call's end names the cause): one alert."""
    hook = Webhook(monkeypatch)
    s = _quota_call(monkeypatch, since)
    assert s.end_reason == "error" and (s.failure.provider, s.failure.kind) == ("openai", "quota")
    rows = _rows(since)
    assert [r.kind for r in rows] == ["openai_down"] and rows[0].delivered and rows[0].channels == "webhook"
    assert rows[0].text.startswith("OpenAI (the AI model) is out of credit")
    assert len(hook.posts) == 1 and hook.posts[0]["text"].startswith("[Tara] OpenAI (the AI model) is out of credit")
    _no_customer_details([rows[0].text, hook.posts[0]["text"]])


def test_channels_that_are_down_never_touch_the_call(monkeypatch, mailbox, since):
    """The plan's test: with the email server down (and the chat hanging), calls go on unchanged."""
    mailbox.refuse = True
    Webhook(monkeypatch, delay=3.0)
    monkeypatch.setattr(alerts, "DELIVERY_TIMEOUT_SEC", 0.3)
    s = _quota_call(monkeypatch, since)
    assert s.end_reason == "error" and _agent_lines(s.uuid)[-1] == ERROR_LINE  # exactly as without alerts (WS2)
    rows = _rows(since, "openai_down")
    assert len(rows) == 1 and not rows[0].delivered and rows[0].channels == "email,webhook"
    assert "email: failed: ConnectionRefusedError" in rows[0].error
    assert "webhook: failed: TimeoutError" in rows[0].error


# ---------------------------------------------------------------- each trigger, exactly once
def test_sarvam_without_credit_alerts_once(monkeypatch, since):
    hook = Webhook(monkeypatch)

    async def no_credit():
        return preflight.NO_CREDIT_STATUS

    monkeypatch.setattr(preflight, "_voice_status", no_credit)
    preflight.suspect_voice("a call ended with an error")

    async def run():
        found = [await preflight.call_blockers(), await preflight.call_blockers()]
        await _delivered(since, "sarvam_down")
        return found

    assert asyncio.run(run()) == [[preflight.NO_CREDIT]] * 2  # every dial is still refused, the alert went once
    assert [r.kind for r in _rows(since)] == ["sarvam_down"] and len(hook.posts) == 1


def test_the_tunnel_offline_alerts_once(monkeypatch, since):
    hook = Webhook(monkeypatch)
    monkeypatch.setattr(preflight, "checkable_link", lambda: "https://heer-test.ngrok-free.app")

    async def offline(url):
        return 404, preflight.TUNNEL_OFFLINE

    monkeypatch.setattr(preflight, "_link_answer", offline)

    async def run():
        found = [await preflight.call_blockers(), await preflight.call_blockers()]
        await _delivered(since, "tunnel_offline")
        return found

    assert asyncio.run(run()) == [[preflight.NO_TUNNEL]] * 2
    rows = _rows(since)
    assert [r.kind for r in rows] == ["tunnel_offline"] and len(hook.posts) == 1
    assert "inbound callers can't reach Tara" in rows[0].text


def test_three_failed_calls_on_any_line_within_ten_minutes_alert_once(monkeypatch, since):
    """Manual and inbound calls have no breaker of their own: the count covers every line."""
    hook = Webhook(monkeypatch)
    monkeypatch.setattr(manager, "done_hooks", [])
    tag = uuid4().hex[:8]

    async def run():
        now = time.monotonic()
        manager._error_times.extend([now - 700, now - 650])  # older than the window: they don't count
        for i, outcome in enumerate(["provider_error", "connected", "no_answer", "provider_error", "failed"]):
            await manager._run_hooks(f"line-{tag}-{i}", outcome)
        await asyncio.sleep(0.25)
        assert _rows(since) == []  # two provider errors within the window: no alert yet
        for i in range(5, 9):  # the third, then three more within the repeat window
            await manager._run_hooks(f"line-{tag}-{i}", "provider_error")
        await manager._run_hooks(f"line-{tag}-5", "provider_error")  # the same call finishing twice counts once
        await _delivered(since, "provider_errors")

    asyncio.run(run())
    rows = _rows(since)
    assert [r.kind for r in rows] == ["provider_errors"] and len(hook.posts) == 1
    assert rows[0].text.startswith("3 calls ended in a provider error within 10 minutes")


def test_a_campaign_paused_by_its_breaker_alerts_once_with_its_name(monkeypatch, since):
    hook = Webhook(monkeypatch)
    cid, uuids = _campaign("Rajkot snack makers", 2)
    d = Dialer()
    d._provider_errors[cid] = PROVIDER_ERROR_PAUSE - 1  # errors in a row, longer ago than the outage window

    async def run():
        await d.on_call_done(uuids[0], "provider_error")
        await _delivered(since, "campaign_paused")

    asyncio.run(run())
    assert _status(cid) == "paused"
    rows = _rows(since)
    assert [r.kind for r in rows] == ["campaign_paused"] and len(hook.posts) == 1
    assert rows[0].text.startswith('Campaign "Rajkot snack makers" was paused after 3 provider errors in a row')
    assert "resumes it on the Campaigns page" in rows[0].text


def test_an_outage_pauses_every_campaign_with_one_alert(monkeypatch, since):
    hook = Webhook(monkeypatch)
    with _only_my_campaigns():
        a, ua = _campaign("Outage North", 2)
        b, ub = _campaign("Outage South", 1)
        d = Dialer()

        async def run():
            for u in (ua[0], ub[0], ua[1]):  # three provider errors within 10 minutes, across both campaigns
                await d.on_call_done(u, "provider_error")
            await _delivered(since, "campaign_paused")

        asyncio.run(run())
    assert _status(a) == _status(b) == "paused"
    rows = _rows(since)
    assert [r.kind for r in rows] == ["campaign_paused"] and len(hook.posts) == 1
    assert rows[0].text.startswith('Campaigns "Outage North", "Outage South" were paused after 3 provider errors '
                                   "within 10 minutes")


def test_a_pre_dial_refusal_that_pauses_a_campaign_alerts(monkeypatch, since):
    hook = Webhook(monkeypatch)

    async def refused(lead_id, campaign_id=None, call_uuid=None):
        raise CallError(f"{preflight.REFUSED} {preflight.NO_CREDIT}")  # (400: the list is not burned)

    monkeypatch.setattr(manager, "start_phone_call", refused)
    with _only_my_campaigns():
        cid, _ = _campaign("Surat dry fruits", 1, dialing=False)

        async def run():
            await Dialer()._tick()
            await _delivered(since, "campaign_paused")

        asyncio.run(run())
    assert _status(cid) == "paused"
    rows = _rows(since)
    assert [r.kind for r in rows] == ["campaign_paused"] and len(hook.posts) == 1
    assert rows[0].text.startswith('Campaign "Surat dry fruits" was paused: Cannot place call: Sarvam')
    with SessionLocal() as db:
        item = db.scalar(select(CampaignLead).where(CampaignLead.campaign_id == cid))
        assert (item.status, item.attempts) == ("pending", 0)  # unchanged: the attempt was not used


def test_a_rejected_phone_key_pauses_every_campaign_at_the_first_dial(monkeypatch, since):
    """Regression for R24 (roadmap 2026-12-03, found by drill D2): Plivo refusing our key (401) used each lead's attempt
    in turn while the campaign kept running, and nobody was told. The real dial path runs here, with Plivo faked."""
    hook = Webhook(monkeypatch)
    dials: list[str] = []

    def plivo_answer(request: httpx.Request) -> httpx.Response:
        dials.append(request.url.path)
        return httpx.Response(401, json={"api_id": "t3", "error": "authentication failed"})

    monkeypatch.setattr(settings, "telephony_provider", "plivo")
    transport = httpx.MockTransport(plivo_answer)
    monkeypatch.setattr(plivo, "_client", lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout))
    with _only_my_campaigns():
        cid, _ = _campaign("Jamnagar papad makers", 3, dialing=False)  # concurrency 2: two of its leads per round
        other, _ = _campaign("Morbi tiles", 1, dialing=False)
        d = Dialer()
        monkeypatch.setattr(manager, "done_hooks", [d.on_call_done])

        async def run():
            await d._tick()
            await _delivered(since, "campaign_paused")

        asyncio.run(run())
        statuses = (_status(cid), _status(other))
    assert len(dials) == 1  # the first refusal ended the round: nobody else was dialed into it
    assert statuses == ("paused", "paused")  # one account behind every campaign: all of them stop
    with SessionLocal() as db:
        items = db.scalars(select(CampaignLead).where(CampaignLead.campaign_id.in_((cid, other)))).all()
        assert sorted((it.status, it.attempts) for it in items) == [("pending", 0)] * 4  # no lead's attempt was used
    rows = _rows(since)
    assert [r.kind for r in rows] == ["campaign_paused"] and len(hook.posts) == 1
    assert rows[0].text.startswith('Campaigns "Jamnagar papad makers", "Morbi tiles" were paused: Plivo rejected our '
                                   "API key. Check its key in backend/.env")
    assert rows[0].text.endswith("Their remaining leads wait until someone resumes them on the Campaigns page.")
    _no_customer_details([r.text for r in rows])


def test_a_start_after_a_stop_without_shutdown_alerts_once(monkeypatch, since):
    """A closed terminal or a crash ends the backend without its shutdown: the next start says so. The very first start
    (no run known yet) and a start after a clean shutdown say nothing."""
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    flag = alerts.running_flag()
    flag.unlink(missing_ok=True)
    with _only_my_campaigns():
        with TestClient(app, client=LOCAL):  # the first start
            assert flag.exists()
        assert not flag.exists()  # removed by the clean shutdown
        flag.write_text("2026-12-02T14:52:23+05:30", encoding="utf-8")  # a run that never reached its shutdown
        with TestClient(app, client=LOCAL):
            rows = _wait_rows(since, "unclean_restart")
        with TestClient(app, client=LOCAL):  # after a clean stop: nothing
            time.sleep(0.3)
    assert [r.kind for r in _rows(since)] == ["unclean_restart"] and rows[0].severity == "warning"
    assert "after stopping without a clean shutdown" in rows[0].text and "last sign of life in the log" in rows[0].text


def test_the_last_sign_of_life_is_read_from_the_previous_runs_log(tmp_path):
    log_file = tmp_path / "backend.log"
    log_file.write_text("2026-12-02 14:51:58,004 INFO calls: call 7 ended\n"
                        "2026-12-02 14:52:23,117 INFO inbound_sync: no missed calls\n"
                        "Traceback (most recent call last):\n  File \"x.py\", line 1\n", encoding="utf-8")
    assert alerts.last_log_time(log_file) == "2026-12-02 14:52:23"
    assert alerts.last_log_time(tmp_path / "missing.log") is None


# ---------------------------------------------------------------- the alert itself
def test_the_same_subject_is_sent_once_per_repeat_window(monkeypatch, since):
    hook = Webhook(monkeypatch)

    async def run():
        sent = [alerts.alert("openai_down", "OpenAI is out of credit.", key="openai_down") for _ in range(3)]
        sent.append(alerts.alert("campaign_paused", 'Campaign "A" was paused.', key="campaign_paused:1"))
        await _until(lambda: len(hook.posts) == 2)
        alerts._last_sent["openai_down"] -= settings.alert_repeat_min * 60 + 1  # the window has passed
        sent.append(alerts.alert("openai_down", "OpenAI is out of credit.", key="openai_down"))
        await _until(lambda: len(_rows(since)) == 3)
        return sent

    assert asyncio.run(run()) == [True, False, False, True, True]
    # (deliveries run side by side, so they are recorded in the order they finish)
    assert sorted(r.kind for r in _rows(since)) == ["campaign_paused", "openai_down", "openai_down"]


def test_email_alerts_use_tls_and_reach_every_recipient(monkeypatch, mailbox):
    assert asyncio.run(alerts.send_test()) == {"email": "sent"}
    smtp = mailbox.made[-1]
    assert (type(smtp), smtp.host, smtp.port) == (FakeSMTP, "smtp.example.com", 587)
    assert smtp.steps == ["starttls", "login alerts@example.com"]  # never a password over plain text
    msg = smtp.messages[0]
    assert msg["To"] == "ops@example.com, owner@example.com" and msg["From"] == "alerts@example.com"
    assert msg["Subject"] == "[Tara] Test alert from Tara: if you can read this, alerts reach you here"
    monkeypatch.setattr(settings, "smtp_port", 465)  # TLS from the start
    assert asyncio.run(alerts.send_test()) == {"email": "sent"}
    assert type(mailbox.made[-1]) is FakeSMTPSSL and mailbox.made[-1].steps == ["login alerts@example.com"]


def test_without_a_channel_an_alert_is_only_logged_and_recorded(since):
    async def run():
        assert alerts.alert("tunnel_offline", "The ngrok tunnel is not running.")
        await _delivered(since, "tunnel_offline")

    asyncio.run(run())
    row = _rows(since)[0]
    assert (row.channels, row.delivered, row.error) == ("", False, "no alert channel is set")


def test_an_alert_never_raises(monkeypatch, since):
    def broken(coro):
        coro.close()
        raise RuntimeError("the event loop is closing")

    monkeypatch.setattr(alerts, "spawn", broken)

    async def run():
        return alerts.alert("tunnel_offline", "The ngrok tunnel is not running.")

    assert asyncio.run(run()) is False
    assert "tunnel_offline" not in alerts._last_sent  # not sent, so not held back either


def test_alerts_can_be_switched_off(monkeypatch, since):
    """ALERTS_ENABLED=false is the plan's rollback: nothing is sent or recorded, the log still says it."""
    hook = Webhook(monkeypatch)
    monkeypatch.setattr(settings, "alerts_enabled", False)

    async def run():
        sent = alerts.alert("openai_down", "OpenAI is out of credit.")
        await asyncio.sleep(0.3)
        return sent

    assert asyncio.run(run()) is False and hook.posts == [] and _rows(since) == []
    assert "switched off" in TestClient(app, client=LOCAL).post("/api/alerts/test").json()["detail"]


def test_the_test_send_says_how_each_channel_went(monkeypatch, since):
    c = TestClient(app, client=LOCAL)
    out = c.post("/api/alerts/test").json()
    assert out["channels"] == [] and "No alert channel is set" in out["detail"]
    hook = Webhook(monkeypatch)
    assert c.post("/api/alerts/test").json() == {"channels": ["webhook"], "results": {"webhook": "sent"}}
    assert hook.posts[0]["text"].startswith("[Tara] Test alert from Tara")
    listing = c.get("/api/alerts").json()
    assert listing["channels"] == ["webhook"]
    assert (listing["items"][0]["kind"], listing["items"][0]["delivered"]) == ("test", True)
    Webhook(monkeypatch, status=500)  # the chat refuses: the result says so instead of "sent"
    assert c.post("/api/alerts/test").json()["results"]["webhook"].startswith("failed: HTTPStatusError")
    with SessionLocal() as db:  # a check that changes nothing, like Test providers: no activity-log entry
        assert not db.scalar(select(func.count()).select_from(ActivityLog).where(ActivityLog.summary.contains("/api/alerts")))
