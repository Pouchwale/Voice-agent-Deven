"""Which provider failed, and what follows from it (audit 2026-12-02, N-8 and T-2; WS2 of the P0 plan).

N-8: an OpenAI quota error was read as the voice provider out of credit (the error text was searched for "quota"), the
call ended after the customer's first line, the next dial asked Sarvam (fine) and rang the next lead into the same failure,
and each lead counted as "connected", so a campaign marked its whole list done. Other AI failures repeated "your words
were cut" on every turn.
T-2: a dial that could not reach Plivo (our network) counted as a failed attempt and never paused the campaign.
R24 (roadmap 2026-12-03): a dial Plivo refused because it rejected our key counted as the lead's failed call too."""
from __future__ import annotations

import asyncio
import time

import httpx
import openai
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.models import Call, Campaign, CampaignLead, Lead, TranscriptTurn
from app.routers import settings as settings_router
from app.services import call_manager as cm_mod, plivo, preflight, session as session_mod, telephony, vobiz
from app.services.call_manager import CallError, manager, session_outcome
from app.services.dialer import Dialer
from app.services.provider_errors import ProviderFailure, classify
from app.services.session import CUT_LINE, ERROR_LINE, CallSession

from .fakes import FakeSTT, FakeTransport, FakeTTSStream, fake_tts_rest, tone

settings = get_settings()
_REQ = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")


def _openai(cls, status: int, code: str | None, etype: str, message: str):
    body = {"message": message, "type": etype, "code": code}
    return cls(f"Error code: {status} - {{'error': {body}}}", response=httpx.Response(status, request=_REQ), body=body)


def _quota():
    return _openai(openai.RateLimitError, 429, "insufficient_quota", "insufficient_quota",
                   "You exceeded your current quota, please check your plan and billing details.")


def _server():
    return _openai(openai.InternalServerError, 500, None, "server_error", "The server had an error")


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeSTT.instances.clear()
    FakeTTSStream.sentences.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(cm_mod, "tts_rest", fake_tts_rest)
    preflight.reset()
    yield
    preflight.reset()


class PhoneTransport(FakeTransport):
    channel = "phone"
    in_rate = 8000
    out_rate = 8000
    stt_encoding = "mulaw"


class FailingLLM:
    """Replaces stream_reply: each request either raises the next queued error or (None) answers normally. A reply that
    fails is asked twice (_reply_tokens tries a fresh request once more), so a failed reply uses two entries."""

    def __init__(self, outcomes: list[BaseException | None]):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def __call__(self, messages, cache_key=None):
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        for word in "जी, बताइए आपका product क्या है?".split(" "):
            await asyncio.sleep(0.005)
            yield word + " "


def _lead(phone: str) -> int:
    with SessionLocal() as db:
        lead = Lead(name="Kiran Patel", phone=phone, company="Patel Spices", city="Rajkot")
        db.add(lead)
        db.commit()
        return lead.id


async def _session(phone: str, llm, monkeypatch) -> tuple[CallSession, PhoneTransport]:
    monkeypatch.setattr(session_mod, "stream_reply", llm)
    call, lead_d = await manager.create_browser_call(_lead(phone), None, None)
    with SessionLocal() as db:
        call_id = db.scalar(select(Call.id).where(Call.uuid == call["uuid"]))
    t = PhoneTransport()
    cfg = dict(DEFAULT_AGENT_SETTINGS)
    cfg.update({"silence_timeout_sec": 30, "silence_final_wait_sec": 5, "filler_delay_ms": 5000})
    s = CallSession(call_id=call_id, call_uuid=call["uuid"], lead=lead_d, cfg=cfg, transport=t,
                    greeting_pcm=tone(300, t.out_rate, amp=0) or None, on_finished=manager.session_finished)
    manager.register(s)
    return s, t


async def _wait(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time")


def _agent_lines(call_uuid: str) -> list[str]:
    with SessionLocal() as db:
        call = db.scalar(select(Call).where(Call.uuid == call_uuid))
        return [t.text for t in db.scalars(select(TranscriptTurn).where(
            TranscriptTurn.call_id == call.id, TranscriptTurn.role == "agent").order_by(TranscriptTurn.id))]


def _call_error(call_uuid: str) -> str | None:
    with SessionLocal() as db:
        return db.scalar(select(Call.error).where(Call.uuid == call_uuid))


# ---------------------------------------------------------------- what failed, and how
def test_the_provider_comes_from_where_it_failed_and_the_kind_from_the_error():
    cases = [
        (_quota(), "openai", ("quota", False)),
        (_openai(openai.RateLimitError, 429, "rate_limit_exceeded", "requests", "Rate limit reached"), "openai",
         ("rate_limit", True)),
        (_openai(openai.AuthenticationError, 401, "invalid_api_key", "invalid_request_error", "Incorrect API key"),
         "openai", ("auth", False)),
        (_server(), "openai", ("server", True)),
        (openai.APITimeoutError(request=_REQ), "openai", ("timeout", True)),
        (openai.APIConnectionError(request=_REQ), "openai", ("network", True)),
        (asyncio.TimeoutError("the AI model gave no first word"), "openai", ("timeout", True)),
        (RuntimeError("the AI model gave no reply"), "openai", ("unknown", False)),
        (RuntimeError('Sarvam TTS 402: {"error":{"message":"No credits available."}}'), "sarvam_tts", ("quota", False)),
        (RuntimeError("Sarvam TTS 500: upstream"), "sarvam_tts", ("server", True)),
        ({"message": "Credits exhausted. Visit the API Dashboard."}, "sarvam_stt", ("quota", False)),
        (plivo.PlivoError("Plivo could not be reached (ConnectError)", transport=True), "plivo", ("network", True)),
        (plivo.PlivoError("Plivo POST /Call/ failed (503)", 503), "plivo", ("server", True)),
        (plivo.PlivoError("Plivo POST /Call/ failed (400): bad number", 400), "plivo", ("refused", False)),
    ]
    for err, provider, want in cases:
        f = classify(err, provider)
        assert (f.provider, (f.kind, f.retryable)) == (provider, want), (err, f)
    # the words of an error never decide the provider: OpenAI's quota error says "quota", and stays OpenAI's
    f = classify(_quota(), "openai")
    assert f.stops_the_provider and f.message.startswith("OpenAI (the AI model) is out of credit")
    assert classify(ProviderFailure(f), "sarvam_tts") is f


def test_a_call_counts_as_retry_when_it_failed_before_any_answer():
    quota = classify(_quota(), "openai")
    assert session_outcome(5, "error", 3000, quota, 0) == "provider_error"   # N-8: failed on their first line
    assert session_outcome(5, "error", 3000, quota, 2) == "connected"        # they had answers before it failed
    assert session_outcome(5, "error", 0, None, 0) == "provider_error"       # they heard nothing from us
    assert session_outcome(0, "error", 0, None, 0) == "provider_error"       # (as before)
    assert session_outcome(8, "agent_ended", 9000, None, 3) == "connected"
    assert session_outcome(0, "silence_timeout", 4000, None, 0) == "no_answer"


# ---------------------------------------------------------------- on a call
def test_openai_out_of_credit_is_named_holds_dialing_and_retries_the_lead(monkeypatch):
    """Regression for N-8."""
    async def scenario():
        s, t = await _session("+919470000201", FailingLLM([_quota(), _quota()]), monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening" and "error" in s.clips)
        await FakeSTT.instances[-1].say("हाँ जी बताइए")
        await _wait(lambda: run.done(), timeout=10)
        await _wait(lambda: _call_error(s.uuid) is not None)  # written by session_finished
        return s, t

    s, t = asyncio.run(scenario())
    assert s.end_reason == "error" and _agent_lines(s.uuid)[-1] == ERROR_LINE
    assert (s.failure.provider, s.failure.kind) == ("openai", "quota")
    details = [e.get("detail", "") for e in t.events if e.get("type") == "error"]
    assert details and all("OpenAI" in d and "Sarvam" not in d for d in details)
    assert preflight.voice_suspect() is None                # the voice provider is not suspected for OpenAI's failure
    # the call's page names the cause first; the post-call scoring, failing for the same reason, is added after it
    assert (_call_error(s.uuid) or "").startswith("OpenAI (the AI model) is out of credit")
    blockers = asyncio.run(preflight.call_blockers())        # the next dial is held, no request needed to know it
    assert len(blockers) == 1 and "OpenAI" in blockers[0]
    assert session_outcome(s.user_words, s.end_reason, s.agent_audio_ms, s.failure, s.replies_ok) == "provider_error"


def test_a_second_failure_in_a_row_ends_the_call_honestly(monkeypatch):
    """Other AI failures used to answer every turn with "your words were cut, say it again"."""
    async def scenario():
        s, t = await _session("+919470000202", FailingLLM([_server()] * 4), monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening" and "error" in s.clips)
        stt = FakeSTT.instances[-1]
        await stt.say("हमें pouch चाहिए")
        await _wait(lambda: CUT_LINE in _agent_lines(s.uuid) and s.state == "listening", timeout=8)
        assert not s.ending  # one failure: she asks them to say it again
        await stt.say("मैंने कहा pouch चाहिए")
        await _wait(lambda: run.done(), timeout=10)
        return s

    s = asyncio.run(scenario())
    assert s.end_reason == "error" and _agent_lines(s.uuid)[-2:] == [CUT_LINE, ERROR_LINE]
    assert (s.failure.provider, s.failure.kind) == ("openai", "server")
    assert preflight.ai_down_reason() is None  # a server error is no reason to hold every call


def test_a_reply_that_works_resets_the_count_and_clears_the_hold(monkeypatch):
    preflight.ai_down("OpenAI (the AI model) is out of credit.")

    async def scenario():
        s, t = await _session("+919470000203", FailingLLM([_server(), _server(), None, _server(), _server()]),
                              monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening" and "error" in s.clips)
        stt = FakeSTT.instances[-1]
        await stt.say("हमें pouch चाहिए")
        await _wait(lambda: _agent_lines(s.uuid).count(CUT_LINE) == 1 and s.state == "listening")
        await stt.say("stand-up pouch")
        await _wait(lambda: s.replies_ok == 1 and s.state == "listening")  # (the "say it again" line is no answer)
        assert preflight.ai_down_reason() is None  # the AI answered: calls may be dialed again
        await stt.say("कितना time लगेगा?")
        await _wait(lambda: _agent_lines(s.uuid).count(CUT_LINE) == 2 and s.state == "listening")
        assert not s.ending  # the success between them reset the count: one failure in a row again
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return s

    s = asyncio.run(scenario())
    assert s.end_reason == "manual_hangup"


def test_the_hold_is_cleared_by_a_working_ai_in_test_providers(monkeypatch):
    preflight.ai_down("OpenAI (the AI model) is out of credit.")

    class _Msg:
        content = "OK"

    class _Choice:
        message = _Msg()

    class _Completions:
        async def create(self, **kw):
            return type("R", (), {"choices": [_Choice()]})()

    fake = type("C", (), {"chat": type("Chat", (), {"completions": _Completions()})()})()
    monkeypatch.setattr(settings_router, "client", lambda: fake)

    async def ok3(*a, **k):
        return True, "ok", 1

    async def ok2(*a, **k):
        return True, "ok"

    for name in ("check_tts", "check_tts_stream", "check_stt_stream"):
        monkeypatch.setattr(settings_router, name, ok3)
    monkeypatch.setattr(telephony, "check_auth", ok2, raising=False)
    monkeypatch.setattr(telephony.active(), "check_auth", ok2)
    out = asyncio.run(settings_router.test_providers())
    assert out["openai"]["ok"] and preflight.ai_down_reason() is None


# ---------------------------------------------------------------- dialing
def _unreachable(monkeypatch, exc_type=httpx.ConnectError):
    def boom(request):
        raise exc_type("no route to host", request=request)

    transport = httpx.MockTransport(boom)
    monkeypatch.setattr(plivo, "_client", lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout))


@pytest.mark.parametrize("exc_type,kind", [(httpx.ConnectError, "network"), (httpx.ConnectTimeout, "timeout"),
                                           (httpx.ReadTimeout, "timeout")])
def test_plivo_out_of_reach_is_retryable(monkeypatch, exc_type, kind):
    monkeypatch.setattr(settings, "telephony_provider", "plivo")
    _unreachable(monkeypatch, exc_type)
    with pytest.raises(plivo.PlivoError) as e:
        asyncio.run(plivo.make_call("u" * 32, "+919460000001", 300))
    assert e.value.transport and e.value.retryable and telephony.is_retryable(e.value)
    assert classify(e.value, "plivo").kind == kind


def test_a_dial_that_cannot_reach_plivo_keeps_the_attempt(monkeypatch):
    """Regression for T-2: the outcome is a provider error (retried, attempt refunded), not a failed call."""
    monkeypatch.setattr(settings, "telephony_provider", "plivo")
    _unreachable(monkeypatch)
    outcomes: list[str] = []

    async def spy(call_uuid, outcome):
        outcomes.append(outcome)

    monkeypatch.setattr(manager, "done_hooks", [spy])
    lead_id = _lead("+919470000301")

    async def scenario():
        with pytest.raises(CallError) as e:
            await manager.start_phone_call(lead_id)
        return e.value

    err = asyncio.run(scenario())
    assert err.retryable and outcomes == ["provider_error"]


def _plivo_answers(monkeypatch, status: int, body: dict) -> list[str]:
    """Plivo's API answers every request with `status` and `body`; returns the paths it was asked for."""
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(status, json=body)

    monkeypatch.setattr(settings, "telephony_provider", "plivo")
    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(plivo, "_client", lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout))
    return asked


def _dial_refused(monkeypatch, phone: str) -> tuple[CallError, list[str], Call]:
    outcomes: list[str] = []

    async def spy(call_uuid, outcome):
        outcomes.append(outcome)

    monkeypatch.setattr(manager, "done_hooks", [spy])
    lead_id = _lead(phone)

    async def scenario():
        with pytest.raises(CallError) as e:
            await manager.start_phone_call(lead_id)
        return e.value

    err = asyncio.run(scenario())
    with SessionLocal() as db:
        return err, outcomes, db.scalar(select(Call).where(Call.lead_id == lead_id))


def test_only_a_rejected_key_or_no_credit_stops_the_phone_provider():
    """Roadmap R24: the refusals no dial can get past until a person acts. A 403 refuses one number (plivo.py: a trial
    account calling a number it has not verified), so it is that call's failure, like any other 4xx."""
    cases = [(401, "auth", True), (402, "quota", True), (403, "refused", False), (400, "refused", False),
             (404, "refused", False)]
    for status, kind, stops in cases:
        for provider, err in (("plivo", plivo.PlivoError(f"Plivo POST /Call/ failed ({status})", status)),
                              ("vobiz", vobiz.VobizError(f"Vobiz POST /Call/ failed ({status})", status))):
            f = classify(err, provider)
            assert (f.kind, f.stops_the_provider, f.retryable) == (kind, stops, False), (provider, status, f)
    assert classify(plivo.PlivoError("x", 402), "plivo").message.startswith("Plivo is out of credit")


def test_a_rejected_key_keeps_the_attempt_and_says_what_to_fix(monkeypatch):
    """Regression for R24 (roadmap 2026-12-03, found by drill D2): a dial Plivo refused with 401 counted as the lead's
    failed call, so a campaign used up its whole list on a wrong key."""
    asked = _plivo_answers(monkeypatch, 401, {"api_id": "t1", "error": "authentication failed"})
    err, outcomes, call = _dial_refused(monkeypatch, "+919470000302")
    assert len(asked) == 1 and asked[0].endswith("/Call/")
    assert (err.reason, err.retryable, err.status_code) == ("provider_stopped", False, 502)
    assert str(err).startswith("Plivo rejected our API key. Check its key in backend/.env")  # Call now shows this
    assert outcomes == ["provider_stopped"]  # the dialer keeps the attempt and pauses (tests/test_alerts.py)
    assert call.status == "failed" and call.error.startswith("Plivo rejected our API key")
    assert "401" in call.error and "authentication failed" in call.error  # Plivo's own answer stays on the call's page


def test_a_refused_number_is_still_that_calls_failure(monkeypatch):
    """R24's boundary: nothing pauses for a refusal of one number, and the attempt counts as before."""
    _plivo_answers(monkeypatch, 403, {"api_id": "t2", "error": "not allowed"})
    err, outcomes, call = _dial_refused(monkeypatch, "+919470000303")
    assert (err.reason, err.retryable) == (None, False) and outcomes == ["failed"]
    assert call.status == "failed" and "403" in call.error


def test_provider_errors_across_campaigns_pause_every_running_campaign():
    with SessionLocal() as db:
        leads = [Lead(name=f"Outage {i}", phone=f"+91947000040{i}") for i in range(4)]
        db.add_all(leads)
        camps = [Campaign(name=f"outage-{i}", status="running", concurrency=2, max_attempts=3, retry_delay_min=15,
                          respect_call_window=False) for i in range(3)]
        db.add_all(camps)
        db.flush()
        rows = [(0, 0, "outage-a"), (1, 1, "outage-b"), (0, 2, "outage-c")]
        db.add_all([CampaignLead(campaign_id=camps[c].id, lead_id=leads[l].id, status="dialing", attempts=1,
                                 last_call_uuid=u) for c, l, u in rows])
        db.add(CampaignLead(campaign_id=camps[2].id, lead_id=leads[3].id, status="pending", attempts=0))
        db.commit()
        ids = [c.id for c in camps]

    def statuses() -> list[str]:
        with SessionLocal() as db:
            return [db.get(Campaign, i).status for i in ids]

    d = Dialer()

    async def run():
        await d.on_call_done("outage-a", "provider_error")
        await d.on_call_done("outage-b", "provider_error")
        assert statuses() == ["running"] * 3  # two errors in two campaigns: no campaign has hit its own limit
        await d.on_call_done("outage-c", "provider_error")

    asyncio.run(run())
    assert statuses() == ["paused"] * 3  # the third within 10 minutes: every running campaign, even the untouched one
    with SessionLocal() as db:
        items = db.scalars(select(CampaignLead).where(CampaignLead.last_call_uuid.in_(
            ["outage-a", "outage-b", "outage-c"]))).all()
        assert all(it.status == "pending" and it.attempts == 0 for it in items)  # nobody's attempt was used up
