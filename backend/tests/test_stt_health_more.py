"""STT_SILENCE_CHECK timing fix, part 2 (14 Dec 2026, the switch stays OFF outside these tests).

- every piece of their sound reaches ONE connection at most (nothing sent twice, so no duplicate transcript), and the
  sound said while it reconnects reaches the new one;
- recovery timing: from the moment it goes deaf to "replaced" and to "hearing again";
- the timeout counts only REAL unanswered pings: a late pong within ALIVE_SEC, one missed pong between answered ones, or
  a connection that answers with transcripts instead of pongs is alive;
- a healthy connection with a silent customer is never replaced over a long stretch;
- the silence watchdog resumes fully once hearing is back: the "are you there?" after a whole silence limit, then the
  goodbye, as before.
"""
from __future__ import annotations

import asyncio
import json
import time

from websockets.asyncio.server import serve

from app.services import sarvam

from .fakes import FakeSTT, ScriptedLLM
from .test_line_dispositions import fakes  # noqa: F401  (autouse: fake speech, voice and AI in the call test)
from .test_session import _call, _cfg, _lead, _new_session, _wait

PROBE, ALIVE = 0.15, 0.1


class Server:
    """Records every sound chunk by its number. pong: "always" | "never" | "every_other" | "late" (after 0.06 s, within
    ALIVE) | "transcripts" (no pong, but a transcript event after each ping). deaf_after / cut_after: connection 1 stops
    answering, or closes, after that many seconds."""

    def __init__(self, pong="always", *, deaf_after=None, cut_after=None):
        self.pong, self.deaf_after, self.cut_after = pong, deaf_after, cut_after
        self.connections = 0
        self.chunks: dict[int, list[int]] = {}
        self.opened: dict[int, float] = {}

    async def __call__(self, ws):
        self.connections += 1
        n = self.connections
        self.chunks[n] = []
        self.opened[n] = time.monotonic()
        pings = 0
        if n == 1 and self.cut_after is not None:
            async def closer():
                await asyncio.sleep(self.cut_after)
                await ws.close()
            asyncio.create_task(closer())
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("event") == "audio_input":
                import base64
                data = base64.b64decode(msg["audio"])
                self.chunks[n] += sorted({int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data), 400)})
                continue
            if msg.get("event") != "ping":
                continue
            pings += 1
            deaf = n == 1 and self.deaf_after is not None and time.monotonic() - self.opened[n] > self.deaf_after
            if deaf or (self.pong == "never" and n == 1):
                continue
            if self.pong == "every_other" and pings % 2 == 0:
                continue
            if self.pong == "late":
                await asyncio.sleep(0.06)
            if self.pong == "transcripts":
                await ws.send(json.dumps({"type": "events", "data": {"signal_type": "START_SPEECH"}}))
            else:
                await ws.send(json.dumps({"event": "pong"}))


def _chunk(i: int) -> bytes:
    return i.to_bytes(2, "big") + b"\x7f" * 398  # 50 ms of sound carrying its number


def _run(monkeypatch, server: Server, seconds: float, *, on: bool = True):
    monkeypatch.setattr(sarvam, "PROBE_SEC", PROBE)
    monkeypatch.setattr(sarvam, "ALIVE_SEC", ALIVE)
    monkeypatch.setattr(sarvam, "PING_SEC", PROBE)
    monkeypatch.setattr(sarvam.settings, "stt_silence_check", on)
    timeline: list[tuple[float, bool, int]] = []

    async def scenario():
        async with serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(sarvam.settings, "sarvam_ws_url", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN",
                                     on_event=lambda k, d: asyncio.sleep(0))
            await stt.start()
            await asyncio.wait_for(stt.connected.wait(), 3)
            t0 = time.monotonic()
            for i in range(int(seconds / 0.05)):
                stt.send_audio(_chunk(i))
                timeline.append((time.monotonic() - t0, stt.hearing_ok(), stt.replaced))
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)  # let the last sound go out
            await stt.close()
            return stt

    return asyncio.run(scenario()), timeline


def test_no_sound_is_sent_twice_across_a_reconnect_and_new_sound_reaches_the_new_one(monkeypatch):
    for server in (Server(deaf_after=0.3), Server(cut_after=0.3)):
        _run(monkeypatch, server, 2.0)
        sent = [c for n in sorted(server.chunks) for c in server.chunks[n]]
        assert len(sent) == len(set(sent))  # every chunk at most once: no duplicate transcript from re-sent sound
        assert server.connections == 2 and server.chunks[2]  # what they said after the switch reached the new one
        assert min(server.chunks[2]) > max(server.chunks[1])  # in order: nothing old replayed into the new one


def test_recovery_timing(monkeypatch):
    server = Server(deaf_after=0.3)
    _, timeline = _run(monkeypatch, server, 2.5)
    deaf_at = 0.3
    replaced_at = next(t for t, _, r in timeline if r >= 1)
    hearing_again = next(t for t, ok, r in timeline if r >= 1 and ok)
    limit = sarvam.PROBE_MISSES * (PROBE + ALIVE)
    assert replaced_at - deaf_at <= limit + PROBE + 0.15  # at most 2 probes (+ one partly gone) after it went deaf
    assert hearing_again - replaced_at <= PROBE + ALIVE + 0.3  # the new one proves itself at its first probe
    # at the real settings this is: found within 2 x (3 + 1.5) = 9 s (+ up to 3 s of the probe it went deaf in),
    # hearing again about 3-5 s later, while the watchdog holds its silence goodbye meanwhile


def test_a_late_pong_or_one_missed_pong_is_not_a_dead_connection(monkeypatch):
    for pong in ("late", "every_other", "transcripts"):
        server = Server(pong)
        stt, _ = _run(monkeypatch, server, 2.5)
        assert stt.replaced == 0 and server.connections == 1, pong


def test_two_pings_in_a_row_unanswered_is_dead(monkeypatch):
    server = Server("never")
    stt, timeline = _run(monkeypatch, server, 1.5)
    assert stt.replaced == 1 and server.connections == 2
    first_miss = next(t for t, ok, _ in timeline if not ok)
    assert first_miss >= PROBE + ALIVE - 0.06  # not before a ping was actually left unanswered


def test_a_healthy_silent_connection_is_never_replaced_over_a_long_stretch(monkeypatch):
    server = Server("always")
    stt, timeline = _run(monkeypatch, server, 6.0)  # 40 probes
    assert stt.replaced == 0 and server.connections == 1 and all(ok for _, ok, _ in timeline[6:])


def test_the_silence_watchdog_resumes_fully_once_hearing_is_back(monkeypatch):
    monkeypatch.setattr(sarvam.settings, "stt_silence_check", True)
    hearing = {"ok": True}
    monkeypatch.setattr(FakeSTT, "hearing_ok", lambda self: hearing["ok"], raising=False)

    async def scenario():
        s, _ = await _new_session(_lead("+919811390102"), _cfg(silence_timeout_sec=0.6, silence_final_wait_sec=0.3),
                                  ScriptedLLM(["जी।"]), monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        hearing["ok"] = False
        await asyncio.sleep(1.5)
        assert s.silence_stage == 0 and not s.ending
        back = time.monotonic()
        hearing["ok"] = True
        await _wait(lambda: s.silence_stage == 1, timeout=3)
        prompt_after = time.monotonic() - back
        await asyncio.wait_for(run, timeout=6)  # then the goodbye ends the call, as before
        return s.uuid, prompt_after

    uuid, prompt_after = asyncio.run(scenario())
    assert prompt_after >= 0.55  # a whole silence limit after hearing came back, not at once
    assert _call(uuid).end_reason == "silence_timeout"
