"""STT_SILENCE_CHECK timing fix (14 Dec 2026, switch stays OFF): a dead speech-recognition connection must be found
before the silence goodbye, told apart from a silent customer and from shop noise, and never replaced needlessly.

Health is the server's answer to our ping (it answers whatever the customer does). Situations, each against a real
WebSocket server stand-in (times scaled down: PROBE_SEC 0.15 s, ALIVE_SEC 0.1 s):
1. a silent customer          -> never replaced, hearing stays ok;
2. loud background shop noise -> never replaced, hearing stays ok;
3. a half-open connection     -> found after 2 unanswered pings, replaced once, hearing ok again on the new one;
4. a connection that is cut   -> reconnects; hearing not ok while it is away, ok again after;
5. the customer speaks while it reconnects -> that sound reaches the new connection;
and in the call: while hearing is not ok the watchdog says no "are you there?" and no goodbye, and the silence clock
starts again once it hears. With the switch OFF everything is as before.
"""
from __future__ import annotations

import asyncio
import json
import random

import pytest
from websockets.asyncio.server import serve

from app.services import sarvam

from .fakes import FakeSTT, ScriptedLLM
from .test_line_dispositions import fakes  # noqa: F401  (autouse: fake speech, voice and AI in the call test)
from .test_session import _cfg, _lead, _new_session, _wait

SILENCE = b"\xff" * 400            # mu-law silence, 50 ms at 8 kHz
random.seed(7)
NOISE = bytes(random.randrange(0, 256) for _ in range(400))  # loud, random: a busy shop


class Server:
    """mode per connection number: "ok" answers pongs; "deaf" takes sound and answers nothing (half-open);
    "cut" closes the connection after `cut_after` seconds."""

    def __init__(self, modes: list[str], cut_after: float = 0.3):
        self.modes, self.cut_after = modes, cut_after
        self.connections = 0
        self.audio: dict[int, int] = {}

    async def __call__(self, ws):
        self.connections += 1
        n = self.connections
        mode = self.modes[min(n, len(self.modes)) - 1]
        self.audio[n] = 0
        if mode == "cut":
            async def closer():
                await asyncio.sleep(self.cut_after)
                await ws.close()
            asyncio.create_task(closer())
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("event") == "ping" and mode != "deaf":
                await ws.send(json.dumps({"event": "pong"}))
            elif msg.get("event") == "audio_input":
                self.audio[n] += 1


def _run(monkeypatch, server: Server, *, on: bool, seconds: float, sound: bytes = SILENCE,
         marks: list | None = None) -> tuple[sarvam.RealtimeSTT, list[bool]]:
    monkeypatch.setattr(sarvam, "PROBE_SEC", 0.15)
    monkeypatch.setattr(sarvam, "ALIVE_SEC", 0.1)
    monkeypatch.setattr(sarvam, "PING_SEC", 0.15)
    monkeypatch.setattr(sarvam.settings, "stt_silence_check", on)
    seen: list[bool] = []

    async def scenario():
        async with serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(sarvam.settings, "sarvam_ws_url", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            monkeypatch.setattr(sarvam, "keep_trying", lambda: True, raising=False)
            stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN",
                                     on_event=lambda k, d: asyncio.sleep(0))
            await stt.start()
            await asyncio.wait_for(stt.connected.wait(), 3)
            for i in range(int(seconds / 0.05)):
                stt.send_audio(sound)
                seen.append(stt.hearing_ok())
                if marks is not None:
                    marks.append((stt.ws is None, server.connections))
                await asyncio.sleep(0.05)
            await stt.close()
            return stt

    return asyncio.run(scenario()), seen


@pytest.mark.parametrize("sound", [SILENCE, NOISE], ids=["silent customer", "shop noise"])
def test_a_live_connection_is_never_replaced_whatever_the_customer_does(monkeypatch, sound):
    server = Server(["ok"])
    stt, seen = _run(monkeypatch, server, on=True, seconds=2.0, sound=sound)
    assert server.connections == 1 and stt.replaced == 0
    assert all(seen[4:])  # hearing stays ok (after the first probe)


def test_a_half_open_connection_is_found_after_two_pings_and_replaced_once(monkeypatch):
    server = Server(["deaf", "ok"])
    stt, seen = _run(monkeypatch, server, on=True, seconds=2.0)
    assert stt.replaced == 1 and server.connections == 2
    assert False in seen and seen[-1] is True  # not ok while it was deaf, ok again on the new connection


def test_found_well_before_the_silence_goodbye():
    # real settings: 2 pings x (3 s + 1.5 s) = at most 9 s, the watchdog's goodbye comes at 10 + 3 = 13 s
    assert sarvam.PROBE_MISSES * (sarvam.PROBE_SEC + sarvam.ALIVE_SEC) <= 9.0


def test_a_cut_connection_reconnects_and_hearing_follows_it(monkeypatch):
    server = Server(["cut", "ok"], cut_after=0.3)
    marks: list = []
    stt, seen = _run(monkeypatch, server, on=True, seconds=2.0, marks=marks)
    assert server.connections >= 2 and stt.replaced == 0  # a cut is the normal reconnect, not a "replaced"
    away = [ok for (gone, _), ok in zip(marks, seen) if gone]
    assert away and not any(away)  # while it is away: not ok
    assert seen[-1] is True


def test_speech_while_it_reconnects_reaches_the_new_connection(monkeypatch):
    server = Server(["cut", "ok"], cut_after=0.3)
    stt, _ = _run(monkeypatch, server, on=True, seconds=1.5, sound=NOISE)
    assert server.audio.get(2, 0) > 0  # sound sent during the reconnect is not lost: it went to the new one


def test_with_the_switch_off_a_half_open_connection_is_kept_as_before(monkeypatch):
    server = Server(["deaf", "ok"])
    stt, _ = _run(monkeypatch, server, on=False, seconds=1.5)
    assert stt.replaced == 0 and server.connections == 1


# ---------------------------------------------------------------- in the call: the watchdog waits while we can't hear
def test_no_are_you_there_and_no_goodbye_while_recognition_cannot_hear(monkeypatch):
    monkeypatch.setattr(sarvam.settings, "stt_silence_check", True)
    hearing = {"ok": True}
    monkeypatch.setattr(FakeSTT, "hearing_ok", lambda self: hearing["ok"], raising=False)

    async def scenario():
        s, _ = await _new_session(_lead("+919811390101"), _cfg(silence_timeout_sec=0.6, silence_final_wait_sec=0.3),
                                  ScriptedLLM(["जी।"]), monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        hearing["ok"] = False                       # recognition goes deaf right after the greeting
        await asyncio.sleep(2.0)                    # 3x the silence limit passes
        assert s.silence_stage == 0 and not s.ending  # no "are you there?", no goodbye
        hearing["ok"] = True                        # it hears again: the silence clock starts from now
        await _wait(lambda: s.silence_stage == 1, timeout=3)
        await s.end("manual_hangup")
        await run

    asyncio.run(scenario())
