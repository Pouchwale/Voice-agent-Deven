"""Review of B5 (lane 1, on a copy): a late final dropped as 'the same words' leaves a stale partial behind."""
from __future__ import annotations

import asyncio

from app.services import session as session_mod

from .fakes import FakeSTT, ScriptedLLM
from .test_end_of_turn import _stopped, _users
from .test_humanize_live import _session, _wait, fakes  # noqa: F401


def test_a_stale_partial_is_never_answered_twice(monkeypatch):
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी, 500 pouch बन जाएँगे।", "जी।", "जी।"])
        s, t = await _session("+919480099901", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await _wait(lambda: len(llm.calls) == 1)                              # released from the partial
        await stt.on_event("partial", {"text": "मुझे 500 pouch चाहिए"})     # the recogniser repeats its partial
        await stt.on_event("final", {"text": "मुझे 500 pouch चाहिए।"})      # the late final: the same words, dropped
        await _wait(lambda: s.state == "listening" and not s.agent_audible(), timeout=8)
        await stt.on_event("speech_start", {})                                # a cough: no words at all
        await stt.on_event("speech_end", {})
        await asyncio.sleep(1.0)
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    open_lines = [line for line in s.lines if line.get("what") is None]
    print("calls:", len(llm.calls), "users:", ascii(_users(s)), "open lines:", ascii(open_lines), "partial:", ascii(s._last_partial), "lines:", ascii([(l["n"], l.get("what")) for l in s.lines]))
    assert len(llm.calls) == 1, _users(s)
