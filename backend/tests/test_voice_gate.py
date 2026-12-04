"""Roadmap B4 (4 Dec 2026): the gate asks whether a quiet line is the customer's own voice; a dropped line of more than
one word gets a short "say that again". Behind voice_gate_v1, off by default: off, nothing is measured and the call is
as before. Its numbers wait for the D7 listening labels (tools/replay_bench.py --voice-gate)."""
from __future__ import annotations

import asyncio
import math
from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

from app.services import final_gate
from app.services import session as session_mod

from .fakes import ScriptedLLM
from .test_line_dispositions import _hang_up, _metrics, _start, fakes  # noqa: F401  (the fixture)

RATE = 8000


def _voice(sec: float, f0: float, amp: int = 900) -> bytes:
    t = np.arange(int(sec * RATE)) / RATE
    x = amp * sum(math.pow(0.6, k) * np.sin(2 * np.pi * f0 * (k + 1) * t) for k in range(5)) / 2.2
    return x.astype("<i2").tobytes()


class _Quiet:
    """A session at the moment a quiet line's final transcript arrives: below min_voice_level (near-silent), voice-like."""

    def __init__(self, f0: float, *, known: list[float] | None = None, share: float = 0.9):
        self._share = share
        self.cfg = {"noise_gate_v2": False}
        self.t = SimpleNamespace(channel="phone", in_rate=RATE)
        pcm = _voice(1.5, f0)
        self._recent_pcm = deque((9.0 + i * 0.02, pcm[i * 320:(i + 1) * 320]) for i in range(len(pcm) // 320))
        if known:
            self.__dict__["_voice_pitches"] = deque(known, maxlen=12)

    def _filter_on(self):
        return True

    def _noise_gate_v2(self):
        return False

    def _voice_level(self, now):
        return 500

    def _is_background(self, level):
        return True

    def _no_voice(self, now):
        return False, 0.0

    def _words_since(self, now):
        return 9.0

    def _voice_behind(self, now):
        return self._share, 60


@pytest.fixture
def gate_on(monkeypatch):
    monkeypatch.setattr(session_mod.settings, "voice_gate_v1", True)


def test_a_quiet_line_in_the_customers_own_voice_is_answered(gate_on):
    g = final_gate.decide(_Quiet(150, known=[150, 151, 149]), 10.5, "हाँ जी बिल्कुल")
    assert g.own is True and not g.background and g.pitch == pytest.approx(150, rel=0.03)


def test_another_voice_one_word_or_too_little_known_stays_dropped(gate_on):
    assert final_gate.decide(_Quiet(220, known=[150, 151, 149]), 10.5, "हाँ जी बिल्कुल").background  # not theirs
    assert final_gate.decide(_Quiet(150, known=[150, 151, 149]), 10.5, "हाँ").background           # one word
    g = final_gate.decide(_Quiet(150, known=[150, 151]), 10.5, "हाँ जी बिल्कुल")                    # 2 answers known
    assert g.background and g.own is None
    g = final_gate.decide(_Quiet(150, known=[150, 151, 149], share=0.3), 10.5, "हाँ जी बिल्कुल")  # hardly voice-like
    assert g.own is True and g.background


def test_switched_off_nothing_is_measured():
    s = _Quiet(150, known=[150, 151, 149])
    g = final_gate.decide(s, 10.5, "हाँ जी बिल्कुल")
    assert g.background and g.own is None and g.pitch is None
    final_gate.learn_pitch(s, g)
    assert list(s._voice_pitches) == [150, 151, 149]


def test_an_answered_line_teaches_the_customers_pitch(gate_on):
    s = _Quiet(180)
    g = final_gate.decide(s, 10.5, "मुझे pouch चाहिए")
    final_gate.learn_pitch(s, g)
    assert list(s._voice_pitches) == [pytest.approx(180, rel=0.03)]


class _Talking:
    def __init__(self, **over):
        self.ending = False
        self.pending_user: list[str] = []
        self.english = False
        self._busy = over.get("busy", False)

    def responding(self):
        return self._busy

    def agent_audible(self):
        return False


def test_say_again_once_every_30_seconds_never_over_her_reply(gate_on):
    s = _Talking()
    assert final_gate.say_again(s, 1, now=100.0) is None                       # one word: no
    assert final_gate.say_again(s, 3, now=100.0) == final_gate.SAY_AGAIN_LINE["hindi"]
    assert final_gate.say_again(s, 3, now=120.0) is None                       # within 30 s
    assert final_gate.say_again(s, 3, now=131.0) is not None
    assert final_gate.say_again(_Talking(busy=True), 3, now=100.0) is None    # she is answering
    s2 = _Talking()
    s2.english = True
    assert final_gate.say_again(s2, 3, now=100.0) == final_gate.SAY_AGAIN_LINE["english"]


def test_say_again_off_by_default():
    assert final_gate.say_again(_Talking(), 3, now=100.0) is None


def test_an_answered_line_on_a_call_teaches_its_pitch(monkeypatch, gate_on):
    monkeypatch.setattr(final_gate, "pitch_of", lambda s, now: 170.0)
    monkeypatch.setattr(session_mod.CallSession, "_filter_on", lambda self: True)  # (a phone call: the gate runs)
    decide = final_gate.decide  # (no audio in this test: the line is answered, its pitch is the stand-in above)
    monkeypatch.setattr(final_gate, "decide",
                        lambda s, now, text: decide(s, now, text)._replace(background=False, noise=False))

    async def scenario():
        s, run, stt = await _start("+919811240080", ScriptedLLM(["जी, बताइए।"]), monkeypatch)
        await stt.say("हमें pouch चाहिए")
        await asyncio.sleep(0.3)
        await _hang_up(s, run)
        return s

    s = asyncio.run(scenario())
    assert list(s.__dict__.get("_voice_pitches", [])) == [170.0]


@pytest.mark.parametrize("on", [False, True])
def test_a_dropped_multi_word_line_gets_say_again_on_a_call(monkeypatch, on):
    monkeypatch.setattr(session_mod.settings, "voice_gate_v1", on)
    decide = final_gate.decide
    monkeypatch.setattr(final_gate, "decide", lambda s, now, text: decide(s, now, text)._replace(background=True))
    said: list[str] = []

    async def scenario():
        s, run, stt = await _start(f"+91981124070{int(on)}", ScriptedLLM(["जी।"]), monkeypatch)
        real = s._speak_system

        async def speak(key, text, **kw):
            said.append(key)
            return await real(key, text, **kw)

        s._speak_system = speak
        await stt.say("हमें pouch चाहिए")
        await asyncio.sleep(0.3)
        await stt.say("और कुछ बताइए")   # (a second drop within 30 s: no second "say that again")
        await asyncio.sleep(0.3)
        await _hang_up(s, run)
        return s

    m = _metrics(asyncio.run(scenario()).uuid)
    assert said.count("say_again") == (1 if on else 0)
    assert [line.get("say_again") for line in m["lines"]] == ([True, None] if on else [None, None])
    assert [line["what"] for line in m["lines"]] == ["near_silent", "near_silent"]
