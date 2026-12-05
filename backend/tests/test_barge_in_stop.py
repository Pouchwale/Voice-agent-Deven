"""S2-4 (SUPER CHAT_2): after a barge-in no audio of the cut reply plays (target 0), and her audio stops within 300 ms.

Our side of the stop is measured here with fake providers: the session's clear goes out in the same pass as the
interruption, and the phone transport sends Plivo's clearAudio within 300 ms even while a long reply is being sent.
How long Plivo itself takes to silence its buffer after clearAudio is NOT MEASURED (it needs a real call)."""
from __future__ import annotations

import asyncio
import base64
import json
import time

from app.routers.telephony import PhoneStreamTransport
from app.services import session as session_mod

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM, tone
from .test_session import _cfg, _lead, _new_session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)


class _SlowVoice(FakeTTSStream):
    """Like the real socket: each sentence's audio comes 0.5 s after the one before, and what is on its way still comes
    after the reply was cut (close() stops nothing that was already sent)."""

    on_the_way: list[asyncio.Task] = []  # (held here: a dropped socket object must not take its audio with it)

    def _queue(self, text: str, clip: bytes | None):
        self.sent.append(text)
        n = len(self._pending)

        async def deliver():
            await asyncio.sleep(0.5 * (n + 1))
            pcm = clip if clip is not None else tone(self.ms_per_sentence, self.rate)
            self.audio_bytes += len(pcm)
            await self.on_audio(pcm)

        self._pending.append(asyncio.create_task(deliver()))
        _SlowVoice.on_the_way.append(self._pending[-1])

    async def finish(self, timeout: float = 20.0):
        # as the real socket: waits for its audio without owning it (cancelling the wait leaves the audio coming)
        while not all(task.done() for task in self._pending):
            await asyncio.sleep(0.02)

    async def close(self):
        return None


def test_no_audio_of_the_cut_reply_reaches_the_line_after_the_barge_in(monkeypatch):
    FakeTTSStream.ms_per_sentence = 600
    monkeypatch.setattr(session_mod, "TTSStream", _SlowVoice)

    async def scenario():
        llm = ScriptedLLM(["हमारे पास stand-up pouch है। Zipper pouch भी है। Spout pouch भी है। Center seal भी है।"])
        s, t = await _new_session(_lead("+919800000941"), _cfg(silence_timeout_sec=30), llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.say("कौन से pouch हैं?")
        await _wait(lambda: s.state == "speaking" and s.agent_audible(), timeout=4)
        await stt.on_event("speech_start", {})
        asked = time.monotonic()
        await stt.on_event("partial", {"text": "रुकिए रुकिए एक minute"})
        stopped_in = time.monotonic() - asked
        at_cut = len(t.audio)
        await asyncio.sleep(2.0)  # the rest of the cut reply arrives from the voice meanwhile
        after = len(t.audio) - at_cut
        arrived = sum(1 for task in _SlowVoice.on_the_way if task.done() and not task.cancelled())
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return t, stopped_in, after, arrived

    try:
        t, stopped_in, after, arrived = asyncio.run(scenario())
    finally:
        FakeTTSStream.ms_per_sentence = 300
    assert t.clears == 1 and stopped_in < 0.3
    assert arrived >= 3  # the cut reply's later sentences did arrive from the voice after the cut ...
    assert after == 0  # ... and none of them reached the line (stale audio: 0)


class _SlowWS:
    """A provider socket that takes 5 ms per message (a busy network)."""

    def __init__(self):
        self.sent: list[tuple[float, dict]] = []

    async def send_text(self, text: str) -> None:
        await asyncio.sleep(0.005)
        self.sent.append((time.monotonic(), json.loads(text)))


def test_the_phone_gets_clear_audio_within_300_ms_even_mid_reply_and_nothing_after_it():
    ws = _SlowWS()
    t = PhoneStreamTransport(ws, "s1", None, "c1")

    async def scenario():
        reply = asyncio.create_task(t.send_audio(b"\x10\x00" * 8000 * 10))  # 10 s of her voice, 167 messages
        await asyncio.sleep(0.1)
        asked = time.monotonic()
        await t.clear()
        cleared_in = time.monotonic() - asked
        await reply
        return asked, cleared_in

    asked, cleared_in = asyncio.run(scenario())
    events = [m["event"] for _, m in ws.sent]
    cut = events.index("clearAudio")
    assert cleared_in < 0.3
    assert "playAudio" not in events[cut + 1:]  # the rest of the cut reply is never sent
    assert 0 < cut < 167


def test_her_next_reply_waits_for_the_providers_cleared_audio_but_not_forever():
    ws = _SlowWS()
    t = PhoneStreamTransport(ws, "s1", None, "c1")

    async def scenario():
        await t.clear()
        start = time.monotonic()
        await t.send_audio(b"\x10\x00" * 480)  # 60 ms; no clearedAudio comes: it goes after at most 0.5 s
        return time.monotonic() - start

    waited = asyncio.run(scenario())
    assert 0.45 < waited < 0.8
    assert [m["event"] for _, m in ws.sent] == ["clearAudio", "playAudio"]
    assert base64.b64decode(ws.sent[-1][1]["media"]["payload"])
