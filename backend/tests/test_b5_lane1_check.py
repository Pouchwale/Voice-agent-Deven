"""Lane 1's check of lane 2's B5 fix (on a copy): a new sentence begun after a release, when the late final arrives."""
from __future__ import annotations

import asyncio

from app.services import session as session_mod

from .fakes import FakeSTT, ScriptedLLM
from .test_end_of_turn import _stopped, _users
from .test_humanize_live import _session, _wait, fakes  # noqa: F401


def test_a_new_sentence_after_a_release_keeps_its_own_line(monkeypatch):
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी, 500 pouch बन जाएँगे।", "जी, zipper वाले भी बनते हैं।"], delay=0.05)
        s, t = await _session("+919480099902", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await asyncio.sleep(0.6)                                             # stable, then released
        await _wait(lambda: len(llm.calls) == 1)
        await stt.on_event("speech_start", {})                               # they go on with something new
        await stt.on_event("partial", {"text": "और zipper वाले भी चाहिए"})
        await stt.on_event("final", {"text": "मुझे 500 pouch चाहिए।"})      # the first line's late final arrives now
        await stt.on_event("partial", {"text": "और zipper वाले भी चाहिए"})
        await stt.on_event("speech_end", {})
        await stt.on_event("final", {"text": "और zipper वाले भी चाहिए"})
        await _wait(lambda: len(llm.calls) == 2, timeout=8)
        await asyncio.sleep(0.3)
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    lines = [(l["n"], l.get("what"), l.get("into"), l.get("text")) for l in s.lines]
    print("LINES", ascii(lines), "USERS", ascii(_users(s)))
    assert "zipper" in _users(s)[-1]                                      # the new sentence is answered
    assert not any(w == "joined" and "zipper" not in (txt or "") and n > 1 for n, w, _, txt in lines), lines
