"""SUPER S3-4 (5 Dec 2026): failure handling. Each test here is a defect proven on the code first (it failed before the
fix), with a fake provider or a fake tunnel standing in for the outside service."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import httpx
import pytest

from app.config import get_settings
from app.services import alerts

settings = get_settings()
POLICY = Path(__file__).resolve().parents[2] / "ngrok-policy.yml"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    alerts._heartbeat.update(fails=0, task=None)
    monkeypatch.setattr(settings, "alert_heartbeat_url", "https://hc-ping.com/abc-uuid")
    monkeypatch.setattr(settings, "public_base_url", "https://heer.example.app")
    yield
    alerts._heartbeat.update(fails=0, task=None)


def _tunnel_like_ngrok(monkeypatch, backend_up: bool = True) -> list[str]:
    """The public tunnel as ngrok-policy.yml makes it: only the paths the policy lets through reach the backend; every
    other path gets the edge's 404 "Not found" (the dashboard API stays private)."""
    allowed = re.findall(r"startsWith\('([^']+)'\)", POLICY.read_text(encoding="utf-8"))
    assert allowed, "the policy names the paths it lets through"
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host != "heer.example.app":
            return httpx.Response(200)  # the dead-man service
        if not any(request.url.path.startswith(p) for p in allowed):
            return httpx.Response(404, text="Not found")
        if not backend_up:
            return httpx.Response(502, text="ngrok: the agent's upstream did not answer")
        if request.url.path == f"/{settings.provider}/ping":
            return httpx.Response(200, text="ok")
        return httpx.Response(404, json={"detail": "Not Found"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(alerts, "_http", lambda: httpx.AsyncClient(transport=transport, timeout=5))
    return seen


def test_the_outside_check_passes_through_the_real_tunnel_policy(monkeypatch):
    """Before: it asked for /api/health, which the policy keeps private: every check failed, a false "tunnel down"
    alert came within 2 minutes and the dead-man ping was never sent."""
    seen = _tunnel_like_ngrok(monkeypatch)
    assert asyncio.run(alerts.heartbeat_once()) is None
    assert seen == [f"https://heer.example.app/{settings.provider}/ping", "https://hc-ping.com/abc-uuid"]


def test_the_outside_check_still_alerts_when_the_backend_behind_the_tunnel_is_down(monkeypatch):
    seen = _tunnel_like_ngrok(monkeypatch, backend_up=False)
    sent: list[str] = []
    monkeypatch.setattr(alerts, "alert", lambda kind, text, **kw: sent.append(kind) or True)
    assert "502" in asyncio.run(alerts.heartbeat_once())
    asyncio.run(alerts.heartbeat_once())
    assert sent == ["tunnel_down"] and "hc-ping.com" not in " ".join(seen)


# ---------------------------------------------------------------- an alert whose delivery failed is not held back
def test_an_alert_that_no_channel_delivered_may_be_sent_again(monkeypatch):
    """Before: the repeat hold started when the alert was queued, so when every channel failed (network down) the same
    alert was silenced for ALERT_REPEAT_MIN although nobody had received it."""
    monkeypatch.setattr(settings, "alerts_enabled", True)
    monkeypatch.setattr(settings, "alert_repeat_min", 30)
    monkeypatch.setattr(settings, "alert_ntfy_url", "https://ntfy.sh/heer-x")
    up = {"ok": False}

    async def handler(request):
        return httpx.Response(200 if up["ok"] else 503)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(alerts, "_http", lambda: httpx.AsyncClient(transport=transport, timeout=5))
    monkeypatch.setattr(alerts, "_record", lambda *a, **k: None)
    alerts.reset()

    async def scenario():
        assert alerts.alert("stt_down", "Speech recognition is down.") is True
        await asyncio.sleep(0.2)  # its delivery fails on every channel
        up["ok"] = True
        assert alerts.alert("stt_down", "Speech recognition is down.") is True  # not held back
        await asyncio.sleep(0.2)
        assert alerts.alert("stt_down", "Speech recognition is down.") is False  # delivered once: now held

    asyncio.run(scenario())
    alerts.reset()


# ---------------------------------------------------------------- every log line of a call names the call
def test_every_log_line_inside_a_call_names_it_and_no_other_line_does():
    """Before: only lines that passed the uuid by hand named the call; speech, voice and reader errors (sarvam.py,
    the readers) never did, so with several calls at once nobody could tell which call failed."""
    import logging

    from app.services import resilience

    records: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda r: records.append(handler.format(r))
    resilience.tag_handler(handler)
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        async def one_call(uuid: str):
            resilience.in_call(uuid)

            async def inner():  # a task the call starts (its speech socket, a reader)
                logging.getLogger("app.services.sarvam").warning("STT socket closed")
            await asyncio.create_task(inner())
            resilience.on_line(4)
            logging.getLogger("app.services.line_reader").warning("reading failed")

        async def scenario():
            await asyncio.gather(asyncio.create_task(one_call("call-aaa")), asyncio.create_task(one_call("call-bbb")))
            logging.getLogger("app").warning("dialer tick")

        asyncio.run(scenario())
    finally:
        root.removeHandler(handler)
    stt = [r for r in records if "STT socket closed" in r]
    assert sorted(r.split("[call ")[1].split("]")[0] for r in stt) == ["call-aaa", "call-bbb"]
    assert any("[call call-aaa line 4]" in r and "reading failed" in r for r in records)
    assert [r for r in records if "dialer tick" in r][0].count("[call") == 0


def test_registering_a_session_tags_its_call():
    from app.services import resilience
    from app.services.call_manager import manager

    class S:
        uuid = "tag-test-uuid"

    async def scenario():
        assert manager.register(S())
        try:
            return resilience.current()
        finally:
            manager.sessions.pop("tag-test-uuid", None)

    assert asyncio.run(scenario()) == ("tag-test-uuid", None)


def test_a_new_call_in_the_same_task_starts_without_the_last_calls_line():
    from app.services import resilience

    async def scenario():
        resilience.in_call("call-one")
        resilience.on_line(7)
        resilience.in_call("call-two")
        return resilience.current()

    assert asyncio.run(scenario()) == ("call-two", None)


def test_the_tag_names_the_call_and_its_line():
    import logging

    from app.services import resilience

    async def scenario():
        resilience.in_call("call-x")
        resilience.on_line(3)
        record = logging.LogRecord("app.services.sarvam", logging.WARNING, __file__, 1, "STT closed", None, None)
        resilience.CallTag().filter(record)
        return record.call

    assert asyncio.run(scenario()) == " [call call-x line 3]"


def test_a_customer_line_that_begins_tags_the_log_lines_that_follow():
    """G10 (integration): the session opens a customer line -> log lines from then on name it."""
    import types

    from app.services import resilience
    from app.services.session import CallSession

    fake = types.SimpleNamespace(_open_line=None, lines=[{"n": 1}], _ms=lambda now: 0)

    async def scenario():
        resilience.in_call("call-y")
        line = CallSession._line_begins(fake, 0.0)
        return line["n"], resilience.current()

    assert asyncio.run(scenario()) == (2, ("call-y", 2))


# ---------------------------------------------------------------- an unreadable answer from Vobiz is not the lead's fault
def test_a_vobiz_dial_answered_with_no_json_keeps_the_leads_attempt(monkeypatch):
    """Before: a 2xx reply that wasn't JSON (a proxy's HTML page, an empty body) raised a bare ValueError, which counts
    as a failed call: the lead lost an attempt for an outage on Vobiz's side."""
    from app.services import telephony, vobiz

    real_client = httpx.AsyncClient

    def client(**kw):
        return real_client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>busy</html>")),
                           **{k: v for k, v in kw.items() if k != "transport"})

    monkeypatch.setattr(vobiz.httpx, "AsyncClient", client)
    monkeypatch.setattr(settings, "vobiz_auth_id", "MA_TEST")
    monkeypatch.setattr(settings, "vobiz_auth_token", "test-token")
    with pytest.raises(vobiz.VobizError) as err:
        asyncio.run(vobiz.make_call("u-1", "+919800000000", 300))
    assert err.value.retryable and telephony.is_retryable(err.value)


# ---------------------------------------------------------------- a reply that stops in the middle (switch LLM_STALL_SEC)
class _Stream:
    """An OpenAI stream stand-in: a few words, then silence (the connection stays open, nothing comes)."""

    def __init__(self, words, then_wait: float):
        self.words, self.wait = list(words), then_wait

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.words:
            from types import SimpleNamespace as NS
            return NS(usage=None, choices=[NS(delta=NS(content=self.words.pop(0)))])
        await asyncio.sleep(self.wait)
        raise StopAsyncIteration

    async def close(self):
        pass


def _reply_with(monkeypatch, stream):
    from app.services import llm

    class Completions:
        async def create(self, **kw):
            return stream

    class Chat:
        completions = Completions()

    class Client:
        chat = Chat()

    monkeypatch.setattr(llm, "client", lambda: Client())
    return llm


async def _read(llm) -> list[str]:
    return [w async for w in llm.stream_reply([{"role": "user", "content": "rate?"}])]


def test_a_reply_that_stalls_mid_stream_is_given_up_when_the_switch_is_on(monkeypatch):
    """Before: after the first words nothing bounded the wait for the next ones but the client's 20 s read timeout."""
    import time

    llm = _reply_with(monkeypatch, _Stream(["जी, ", "बिल्कुल "], then_wait=3.0))
    monkeypatch.setattr(settings, "llm_stall_sec", 0.3)
    start = time.monotonic()
    with pytest.raises(TimeoutError):
        asyncio.run(_read(llm))
    assert time.monotonic() - start < 2.0


def test_with_the_switch_off_a_slow_stream_is_read_to_its_end(monkeypatch):
    llm = _reply_with(monkeypatch, _Stream(["जी, ", "बिल्कुल "], then_wait=0.5))
    monkeypatch.setattr(settings, "llm_stall_sec", 0.0)
    assert asyncio.run(_read(llm)) == ["जी, ", "बिल्कुल "]
    assert type(settings).model_fields["llm_stall_sec"].default == 0.0  # off unless switched on
