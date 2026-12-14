"""CHAT_3's requests to CHAT_2 (S3-4, docs/resilience-report-2026-12-05.md), both behind switches that are OFF:
G2 (STT_SILENCE_CHECK): speech recognition that answers nothing, not even the pong, while we send it sound is replaced;
G3 (VOICE_REST_RETRY): a sentence of her reply said through the REST voice gets 5 s and one retry, not 20 s and none."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from websockets.asyncio.server import serve

from app.services import sarvam


class _Stt:
    def __init__(self):
        self.deaf = True  # takes everything, answers nothing (a half-open connection)
        self.connections = 0

    async def __call__(self, ws):
        self.connections += 1
        mine = self.connections
        async for raw in ws:
            if json.loads(raw).get("event") == "ping" and (not self.deaf or mine > 1):
                await ws.send(json.dumps({"event": "pong"}))


def _run_stt(monkeypatch, *, switch: bool) -> tuple[int, int]:
    monkeypatch.setattr(sarvam, "PING_SEC", 0.1)
    monkeypatch.setattr(sarvam, "QUIET_SEC", 0.5)
    monkeypatch.setattr(sarvam, "PROBE_SEC", 0.1)  # the ping-based check (14 Dec): 2 unanswered pings
    monkeypatch.setattr(sarvam, "ALIVE_SEC", 0.1)
    monkeypatch.setattr(sarvam.settings, "stt_silence_check", switch)
    server = _Stt()

    async def scenario():
        async with serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(sarvam.settings, "sarvam_ws_url", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN",
                                     on_event=lambda k, d: asyncio.sleep(0))
            await stt.start()
            for _ in range(30):  # 1.5 s of their sound, 50 ms at a time
                stt.send_audio(b"\x7f" * 400)
                await asyncio.sleep(0.05)
            await stt.close()
            return server.connections, stt.replaced

    return asyncio.run(scenario())


def test_a_connection_that_answers_nothing_is_replaced_with_the_switch_on(monkeypatch):
    connections, replaced = _run_stt(monkeypatch, switch=True)
    assert replaced == 1 and connections == 2  # the new one answers its pongs and is kept


def test_with_the_switch_off_it_is_kept_as_before(monkeypatch):
    assert sarvam.settings.stt_silence_check is False  # shipped default
    connections, replaced = _run_stt(monkeypatch, switch=False)
    assert replaced == 0 and connections == 1


def _voice(monkeypatch, answers: list, *, switch: bool, live: bool) -> tuple[list[float | None], bytes | Exception]:
    seen: list[float | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions.get("timeout", {}).get("read"))
        what = answers[min(len(seen), len(answers)) - 1]
        if isinstance(what, Exception):
            raise what
        return httpx.Response(what, json={"audios": []} if what < 300 else {"error": "x"})

    monkeypatch.setattr(sarvam, "_http", httpx.AsyncClient(base_url="http://sarvam.test", timeout=20.0,
                                                           transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(sarvam.settings, "voice_rest_retry", switch)
    monkeypatch.setattr(sarvam.settings, "sarvam_api_key", "test")

    async def say():
        token = sarvam.LIVE_SENTENCE.set(live)
        try:
            return await sarvam.one_take("जी, बिल्कुल।", {"voice": "aparna_hi_customer"}, 8000)
        except Exception as e:  # noqa: BLE001
            return e
        finally:
            sarvam.LIVE_SENTENCE.reset(token)

    return seen, asyncio.run(say())


def test_a_live_sentence_gets_five_seconds_and_one_more_try(monkeypatch):
    seen, out = _voice(monkeypatch, [httpx.ReadTimeout("slow"), 200], switch=True, live=True)
    assert seen == [5.0, 5.0] and out == b""
    seen, out = _voice(monkeypatch, [503, 200], switch=True, live=True)
    assert len(seen) == 2 and out == b""
    seen, out = _voice(monkeypatch, [400], switch=True, live=True)  # a refusal is not tried again
    assert len(seen) == 1 and isinstance(out, RuntimeError)


@pytest.mark.parametrize("switch, live", [(False, True), (True, False)])
def test_otherwise_one_request_with_the_clients_twenty_seconds(monkeypatch, switch, live):
    seen, out = _voice(monkeypatch, [httpx.ReadTimeout("slow"), 200], switch=switch, live=live)
    assert seen == [20.0] and isinstance(out, httpx.ReadTimeout)


def test_the_switch_is_off_and_her_rest_sentences_are_marked_live(monkeypatch):
    from types import SimpleNamespace

    from app.services import session as session_mod

    assert sarvam.settings.voice_rest_retry is False  # shipped default
    marked: list[bool] = []

    async def fake_rest(text, cfg, rate):
        marked.append(sarvam.LIVE_SENTENCE.get())
        return b"\x00\x00" * 80

    async def played(pcm, turn):
        return None

    monkeypatch.setattr(session_mod, "tts_rest", fake_rest)
    stand_in = SimpleNamespace(_steady_clip=lambda text: None, _voice_cfg=lambda: {}, t=SimpleNamespace(out_rate=8000),
                               _play_pcm=played)
    asyncio.run(session_mod.CallSession._play_rest(stand_in, "जी, बिल्कुल।", 1))
    assert marked == [True] and sarvam.LIVE_SENTENCE.get() is False  # only while that sentence is made
