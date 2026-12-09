"""Roadmap A3 (4 Dec 2026): alerts the team actually sees.

Which channel the team reads is decision D4, so every one works and none sends until its keys are set: email and a
chat webhook (WS3), and now Telegram, ntfy (a free phone push) and WhatsApp's Business Cloud API. The outside check:
every minute the backend asks for its own health through the public URL (the tunnel) and only then pings a dead-man
service, so a sleeping PC, a stopped backend or a broken tunnel are noticed from outside; two failed checks in a row
(about 2 minutes) also alert the team directly. All channels are fakes; nothing leaves this PC."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.config import get_settings
from app.services import alerts

settings = get_settings()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    alerts.reset()
    alerts._heartbeat.update(fails=0, task=None)
    for key in ("alert_webhook_url", "alert_telegram_token", "alert_telegram_chat_id", "alert_ntfy_url",
                "alert_whatsapp_token", "alert_whatsapp_phone_id", "alert_whatsapp_to", "alert_heartbeat_url",
                "smtp_host", "alert_email_to"):
        monkeypatch.setattr(settings, key, "")
    yield
    alerts.reset()
    alerts._heartbeat.update(fails=0, task=None)


class Net:
    """Every request any channel makes, answered by `answer(request)`."""

    def __init__(self, monkeypatch, answer=lambda r: httpx.Response(200)):
        self.requests: list[httpx.Request] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return answer(request)
        transport = httpx.MockTransport(handler)
        monkeypatch.setattr(alerts, "_http", lambda: httpx.AsyncClient(transport=transport, timeout=5))

    def urls(self) -> list[str]:
        return [str(r.url) for r in self.requests]


def test_no_channel_sends_until_its_keys_are_set(monkeypatch):
    net = Net(monkeypatch)
    assert alerts.channels() == []
    assert asyncio.run(alerts.send_test()) == {}
    assert net.requests == []
    monkeypatch.setattr(settings, "alert_telegram_token", "123:abc")
    assert alerts.channels() == []  # a token without a chat is not a channel
    monkeypatch.setattr(settings, "alert_whatsapp_token", "t")
    monkeypatch.setattr(settings, "alert_whatsapp_phone_id", "55")
    assert alerts.channels() == []  # no number to send to


def test_telegram_ntfy_and_whatsapp_deliver(monkeypatch):
    net = Net(monkeypatch)
    monkeypatch.setattr(settings, "alert_telegram_token", "123:abc")
    monkeypatch.setattr(settings, "alert_telegram_chat_id", "-100200")
    monkeypatch.setattr(settings, "alert_ntfy_url", "https://ntfy.sh/heer-secret-topic")
    monkeypatch.setattr(settings, "alert_whatsapp_token", "wa-token")
    monkeypatch.setattr(settings, "alert_whatsapp_phone_id", "5550001")
    monkeypatch.setattr(settings, "alert_whatsapp_to", "+91 98765 43210, 919812345678")
    assert alerts.channels() == ["telegram", "ntfy", "whatsapp"]
    out = asyncio.run(alerts.send_test())
    assert out == {"telegram": "sent", "ntfy": "sent", "whatsapp": "sent"}
    tg = next(r for r in net.requests if "api.telegram.org" in str(r.url))
    assert str(tg.url).endswith("/bot123:abc/sendMessage") and json.loads(tg.content)["chat_id"] == "-100200"
    push = next(r for r in net.requests if "ntfy.sh" in str(r.url))
    assert push.headers["Title"].startswith("[Tara]") and "Test alert" in push.content.decode()
    wa = [json.loads(r.content) for r in net.requests if "graph.facebook.com" in str(r.url)]
    assert [w["to"] for w in wa] == ["919876543210", "919812345678"] and wa[0]["type"] == "text"


def test_a_channel_that_fails_is_reported_not_raised(monkeypatch):
    Net(monkeypatch, answer=lambda r: httpx.Response(401))
    monkeypatch.setattr(settings, "alert_ntfy_url", "https://ntfy.sh/x")
    out = asyncio.run(alerts.send_test())
    assert out["ntfy"].startswith("failed: HTTPStatusError")


def _outside(monkeypatch, tunnel_up: bool):
    def answer(request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith("https://heer.example.app"):
            if not tunnel_up:
                raise httpx.ConnectError("tunnel down")
            return httpx.Response(200, text="ok")  # (the provider's /ping: the tunnel lets only those through)
        return httpx.Response(200)
    monkeypatch.setattr(settings, "public_base_url", "https://heer.example.app")
    monkeypatch.setattr(settings, "alert_heartbeat_url", "https://hc-ping.com/abc-uuid")
    return Net(monkeypatch, answer)


def test_the_outside_check_pings_only_through_the_tunnel(monkeypatch):
    net = _outside(monkeypatch, tunnel_up=True)
    assert asyncio.run(alerts.heartbeat_once()) is None
    assert net.urls() == [f"https://heer.example.app/{settings.provider}/ping", "https://hc-ping.com/abc-uuid"]


def test_a_tunnel_down_alerts_on_the_second_check_and_stops_the_ping(monkeypatch):
    """The acceptance: an injected failure alerts within 2 minutes (two checks, a minute apart)."""
    net = _outside(monkeypatch, tunnel_up=False)
    sent: list[tuple] = []
    monkeypatch.setattr(alerts, "alert", lambda kind, text, **kw: sent.append((kind, text)) or True)
    assert "didn't answer" in asyncio.run(alerts.heartbeat_once())
    assert sent == []  # one miss can be a blip
    asyncio.run(alerts.heartbeat_once())
    assert [k for k, _ in sent] == ["tunnel_down"] and "RUNBOOK" in sent[0][1]
    asyncio.run(alerts.heartbeat_once())
    assert len(sent) == 1  # not again every minute (alert() also limits repeats)
    assert "hc-ping.com" not in " ".join(net.urls())  # no ping: the outside service alerts as well
    assert alerts.TUNNEL_FAILS_TO_ALERT * max(15, settings.alert_heartbeat_sec) <= 120


def test_the_outside_check_runs_only_for_a_public_backend(monkeypatch):
    monkeypatch.setattr(settings, "public_base_url", "http://localhost:8100")
    assert alerts.start_heartbeat() is False
    assert "not a public https address" in asyncio.run(alerts.tunnel_answers())


def test_the_outside_check_has_an_off_switch(monkeypatch):
    monkeypatch.setattr(settings, "public_base_url", "https://heer.example.app")
    assert settings.alert_outside_check is False  # (off in the tests: tests/conftest.py)
    assert alerts.start_heartbeat() is False
