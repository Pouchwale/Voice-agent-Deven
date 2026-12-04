"""Roadmap B5 (4 Dec 2026): her answer starts sooner when the line sounds complete, later when it trails off.

Behind end_of_turn_v1, off by default (the call is as before). On: when they have stopped and the newest partial sounds
complete, a final that hasn't come 0.3 s later is not waited for; the late final is dropped when it says the same words
and answered as new words when it says more. A line ending on a hesitation or a connector gets more time. Speech
recognition and the AI are fakes: nothing reaches a provider."""
from __future__ import annotations

import asyncio
import time

import pytest

from app.services import end_of_turn as eot
from app.services import session as session_mod

from .fakes import FakeSTT, ScriptedLLM
from .test_humanize_live import _session, _wait, fakes  # noqa: F401  (the fixture)
from .test_line_dispositions import _hang_up, _metrics, _start


@pytest.mark.parametrize("text,whole", [
    ("मुझे 500 pouch चाहिए", True), ("rate कितना है?", True), ("हाँ।", True),
    ("मुझे pouch चाहिए और", False), ("हम्म", False), ("ठीक", False), ("", False),
    ("मुझे 500", False), ("मुझे पांच हज़ार", False), ("pouch five", False),   # a number may still be growing
])
def test_a_line_sounds_complete(text, whole):
    assert eot.complete(text) is whole


def test_a_trailing_line_waits_by_how_it_trails():
    assert eot.grace("मुझे pouch चाहिए हम्म") == eot.HESITATION_GRACE_SEC
    assert eot.grace("मुझे pouch चाहिए लेकिन") == eot.CONNECTOR_GRACE_SEC
    assert eot.grace("मुझे pouch चाहिए,") == session_mod.UNFINISHED_GRACE_SEC


async def _stopped(stt, partial: str) -> None:
    await stt.on_event("speech_start", {})
    await stt.on_event("partial", {"text": partial})
    await stt.on_event("speech_end", {})


def _users(s) -> list[str]:
    return [m["content"] for m in s.history if m["role"] == "user"]


@pytest.mark.parametrize("on", [False, True])
def test_no_final_yet_a_complete_line_is_answered_from_the_partial(monkeypatch, on):
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", on)

    async def scenario():
        llm = ScriptedLLM(["जी, 500 pouch बन जाएँगे।", "जी।"])
        s, t = await _session(f"+91948000030{int(on)}", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await asyncio.sleep(0.8)
        answered_early = len(llm.calls)
        await stt.on_event("final", {"text": "मुझे 500 pouch चाहिए।"})  # the late final: the same words
        await asyncio.sleep(0.5)
        run.cancel()
        return s, llm, answered_early

    s, llm, answered_early = asyncio.run(scenario())
    if on:
        assert answered_early == 1 and len(llm.calls) == 1  # answered from the partial; the late final dropped
        assert _users(s) == ["मुझे 500 pouch चाहिए"] and s.__dict__.get("eot_released") == 1
    else:
        assert answered_early == 0 and len(llm.calls) == 1  # as before: answered when the final came
        assert _users(s) == ["मुझे 500 pouch चाहिए।"]


def test_a_late_final_with_more_words_is_answered_as_new_words(monkeypatch):
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी, 500 pouch बन जाएँगे।", "जी, zipper वाले भी बन जाएँगे।"], delay=0.05)
        s, t = await _session("+919480000310", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await _wait(lambda: len(llm.calls) == 1)
        await stt.on_event("final", {"text": "मुझे 500 pouch चाहिए zipper वाले"})
        await _wait(lambda: len(llm.calls) == 2)
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert "zipper वाले" in [m for m in llm.calls[1] if m["role"] == "user"][-1]["content"]


def test_they_go_on_talking_nothing_is_released(monkeypatch):
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी।"])
        s, t = await _session("+919480000311", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await asyncio.sleep(0.1)
        armed = s.__dict__.get("_eot_task")
        await stt.on_event("speech_start", {})  # they go on
        await asyncio.sleep(0.05)
        assert armed is not None and armed.done() and s.__dict__.get("_eot_task") is None  # (cancelled)
        await asyncio.sleep(0.6)
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert len(llm.calls) == 0 and not s.__dict__.get("eot_released")


def test_a_partial_still_changing_is_not_released(monkeypatch):
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी।"])
        s, t = await _session("+919480000314", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await asyncio.sleep(eot.RELEASE_AFTER_SEC - 0.1)
        await stt.on_event("partial", {"text": "मुझे 500 pouch चाहिए अभी"})  # changed just before the release
        await asyncio.sleep(0.3)
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert len(llm.calls) == 0 and not s.__dict__.get("eot_released")


def test_a_repeated_partial_before_the_late_final_leaves_nothing_behind(monkeypatch):
    """Review of d1680e6: the late final with the same words also clears the partial and closes the line a repeated
    partial opened, so a cough after it releases nothing and the line records stay right."""
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी, 500 pouch बन जाएँगे।", "जी।"])
        s, run, stt = await _start("+919811290110", llm, monkeypatch)
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await _wait(lambda: len(llm.calls) == 1)
        await stt.on_event("partial", {"text": "मुझे 500 pouch चाहिए"})
        await stt.on_event("final", {"text": "मुझे 500 pouch चाहिए।"})
        assert s._last_partial == "" and s._open_line is None
        await _wait(lambda: s._reply_heard and s.state == "listening" and not s.agent_audible(), timeout=8)
        await stt.on_event("speech_start", {})  # a cough
        await stt.on_event("speech_end", {})
        await asyncio.sleep(0.8)
        await _hang_up(s, run)
        return s, llm

    s, llm = asyncio.run(scenario())
    assert len(llm.calls) == 1 and s.__dict__.get("eot_same") == 1
    lines = [(x["n"], x["what"], x.get("into")) for x in _metrics(s.uuid)["lines"]]
    assert lines[0] == (1, "answered", None) and all(x[1] != "answered" for x in lines[1:]), lines
    assert s.barge_ins == 0  # the repeated partial did not cut her off


def test_a_late_final_with_the_released_words_clears_a_newer_partial(monkeypatch):
    """A partial with other words came between the release and the late final (which says the released words): the
    final drops it all, so a later end of speech with no words (a cough) releases nothing, and its line is closed."""
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी, 500 pouch बन जाएँगे।", "जी।", "जी।"])
        s, run, stt = await _start("+919811290111", llm, monkeypatch)
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await _wait(lambda: len(llm.calls) == 1)
        await _wait(lambda: s._reply_heard and s.state == "listening" and not s.agent_audible(), timeout=8)
        await stt.on_event("partial", {"text": "मुझे 500 pouch चाहिए zipper"})
        await stt.on_event("final", {"text": "मुझे 500 pouch चाहिए।"})
        assert s._last_partial == "" and s._open_line is None
        await stt.on_event("speech_start", {})  # a cough
        await stt.on_event("speech_end", {})
        await asyncio.sleep(0.8)
        await _hang_up(s, run)
        return s, llm

    s, llm = asyncio.run(scenario())
    assert len(llm.calls) == 1
    lines = [(x["n"], x["what"], x.get("into")) for x in _metrics(s.uuid)["lines"]]
    assert lines[:2] == [(1, "answered", None), (2, "joined", 1)], lines


def test_the_same_words_said_again_after_new_speech_are_new_speech(monkeypatch):
    """Only the recogniser's repeat (no new speech start) is ignored; a customer who starts again and says the same
    words is heard (review of the fix, lane 1)."""
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी, 500 pouch बन जाएँगे।", "जी।"])
        s, t = await _session("+919480000315", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stopped(stt, "मुझे 500 pouch चाहिए")
        await _wait(lambda: len(llm.calls) == 1)
        before = len(s.lines)
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "मुझे 500 pouch चाहिए"})
        opened = (s._open_line is not None and len(s.lines) == before + 1
                  and s._last_partial == "मुझे 500 pouch चाहिए")  # (heard: kept as their newest words)
        run.cancel()
        return opened

    assert asyncio.run(scenario())


def test_off_by_default():
    assert session_mod.settings.end_of_turn_v1 is False and not eot.on()


def test_nothing_is_released_while_they_speak(monkeypatch):
    """(Even if their end of speech armed it and nothing cancelled it.)"""
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी।"])
        s, t = await _session("+919480000313", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await _stopped(FakeSTT.instances[-1], "मुझे 500 pouch चाहिए")
        s.user_speaking = True  # (speaking again, as the energy detector or a late event would say)
        await asyncio.sleep(0.6)
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert len(llm.calls) == 0 and not s.__dict__.get("eot_released")


def test_an_unfinished_partial_is_not_released(monkeypatch):
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", True)

    async def scenario():
        llm = ScriptedLLM(["जी।"])
        s, t = await _session("+919480000312", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await _stopped(FakeSTT.instances[-1], "मुझे pouch चाहिए और")
        await asyncio.sleep(0.6)
        run.cancel()
        return llm

    assert len(asyncio.run(scenario()).calls) == 0


@pytest.mark.parametrize("on,ending,wait", [(False, "और", 0.7), (True, "और", 1.2), (True, "हम्म", 1.5)])
def test_a_line_that_trails_off_waits_longer(monkeypatch, on, ending, wait):
    monkeypatch.setattr(session_mod.settings, "end_of_turn_v1", on)

    async def scenario():
        llm = ScriptedLLM(["जी, बताइए।"])
        s, t = await _session(f"+9194800003{20 + int(on) * 2 + (ending == 'हम्म')}", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        await stt.on_event("speech_end", {})
        t0 = time.monotonic()
        await stt.on_event("final", {"text": f"मुझे pouch चाहिए {ending}"})
        await _wait(lambda: len(llm.calls) == 1, timeout=4)
        took = time.monotonic() - t0
        run.cancel()
        return took

    took = asyncio.run(scenario())
    assert wait - 0.05 <= took <= wait + 0.4, took  # (off: 0.7 s, not the 1.2 s of a connector)
