"""Roadmap B1 (3 Dec 2026): what happened to every customer line, and where the time before each reply went.

Empty transcripts, speech that never got one, reactions, words over the greeting and lines the noise gate dropped left
nothing a person could count, and in the transcript a line dropped on purpose looked like an answered one. Every line now
gets exactly one disposition in the call's metrics ("lines", "line_counts"), and every reply a timing record
("speech_trace"). Speech recognition, the voice and the AI are fakes: nothing here reaches a provider."""
from __future__ import annotations

import asyncio
import time

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Call
from app.services import call_manager as cm_mod
from app.services import session as session_mod
from app.services.call_manager import manager
from app.services.session import LINE_DISPOSITIONS

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM, fake_tts_rest, tone
from .test_conversation_memory import _session
from .test_session import _cfg, _lead, _new_session, _wait


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeSTT.instances.clear()
    FakeTTSStream.sentences.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(cm_mod, "tts_rest", fake_tts_rest)
    yield
    FakeTTSStream.ms_per_sentence = 300


def _metrics(call_uuid: str) -> dict:
    with SessionLocal() as db:
        return db.scalar(select(Call).where(Call.uuid == call_uuid)).metrics


def _every_line(metrics: dict) -> dict[int, str]:
    """Each line has exactly one disposition of the list, and the counts cover them all (roadmap: 100% of lines)."""
    lines = metrics["lines"]
    assert lines and all(line["what"] in LINE_DISPOSITIONS for line in lines), lines
    assert [line["n"] for line in lines] == list(range(1, len(lines) + 1))
    assert sum(metrics["line_counts"].values()) == len(lines)
    return {line["n"]: line["what"] for line in lines}


async def _start(phone: str, llm: ScriptedLLM, monkeypatch):
    s, t = await _new_session(_lead(phone), _cfg(silence_timeout_sec=30), llm, monkeypatch)
    run = asyncio.create_task(s.run())
    await _wait(lambda: s.greeted and s.state == "listening")
    return s, run, FakeSTT.instances[-1]


async def _hang_up(s, run) -> None:
    await s.end("manual_hangup")
    await asyncio.wait_for(run, timeout=5)


def test_answered_and_joined_lines_and_the_timing_of_each_reply(monkeypatch):
    async def scenario():
        llm = ScriptedLLM(["जी, हम pouch बनाते हैं। आपका product क्या है?", "जी, 500 zipper pouch बन जाएँगे।"])
        s, run, stt = await _start("+919811200001", llm, monkeypatch)
        await stt.say("हमें pouch चाहिए")
        await _wait(lambda: s._reply_heard and s.state == "listening", timeout=6)
        await stt.on_event("speech_start", {})  # two breaths, one answer
        await stt.on_event("final", {"text": "मुझे 500 pieces चाहिए"})
        await stt.on_event("speech_start", {})
        await stt.on_event("final", {"text": "zipper वाला pouch"})
        await _wait(lambda: len(llm.calls) == 2 and s._reply_heard and s.state == "listening", timeout=8)
        await _hang_up(s, run)
        return s

    m = _metrics(asyncio.run(scenario()).uuid)
    assert _every_line(m) == {1: "answered", 2: "joined", 3: "answered"}
    first, second, third = m["lines"]
    assert (first["text"], first["words"], second["into"]) == ("हमें pouch चाहिए", 3, 3)
    assert first["final_ms"] >= first["at_ms"] >= 0
    trace = m["speech_trace"]
    assert [r["lines"] for r in trace] == [[1], [2, 3]] and not any(r["cut"] for r in trace)
    assert all(r["start_ms"] is not None and r["first_audio_ms"] >= r["start_ms"] for r in trace)
    assert all(r["heard_from_ms"] >= r["first_audio_ms"] for r in trace)


def test_reactions_quick_replies_and_repeated_hellos(monkeypatch):
    FakeTTSStream.ms_per_sentence = 1500

    async def scenario():
        llm = ScriptedLLM(["हमारे पास stand-up pouch है। Zipper pouch भी है। Spout pouch भी है।"])
        s, run, stt = await _start("+919811200002", llm, monkeypatch)
        await stt.say("Hello?")      # a ready clip answers it
        await asyncio.sleep(0.05)
        await stt.say("Hello")       # the same check again, already being answered
        await _wait(lambda: not s.agent_audible(), timeout=8)
        await stt.say("कौन से pouch हैं?")
        await _wait(lambda: s.agent_audible() and s.play_until - time.monotonic() > 1.5, timeout=6)
        await stt.say("हाँ")         # a reaction while she talks: never a turn
        await _hang_up(s, run)
        return s

    m = _metrics(asyncio.run(scenario()).uuid)
    assert _every_line(m) == {1: "quick_reply", 2: "repeated_hello", 3: "answered", 4: "reaction"}
    assert m["line_counts"] == {"quick_reply": 1, "repeated_hello": 1, "answered": 1, "reaction": 1}


def test_words_over_the_greeting_wait_for_her(monkeypatch):
    async def scenario():
        s, t = await _session("+919811200003", _cfg(silence_timeout_sec=30), ScriptedLLM([]), monkeypatch,
                              greeting_text="नमस्ते जी! Pouch Wale से बोल रही हूँ।", greeting_pcm=tone(3000, 24000))
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeting_playing, timeout=4)
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        await stt.on_event("final", {"text": "कौन बोल रहा है?"})  # her greeting says who she is
        await _hang_up(s, run)
        return s

    assert _every_line(_metrics(asyncio.run(scenario()).uuid)) == {1: "over_greeting"}


def test_empty_transcripts_speech_without_one_and_lines_left_waiting(monkeypatch):
    monkeypatch.setattr(session_mod, "NO_FINAL_SEC", 0.3)

    async def scenario():
        llm = ScriptedLLM(["जी, बताइए आपका product क्या है?"], delay=0.4)  # slow: the call ends before her answer
        s, run, stt = await _start("+919811200004", llm, monkeypatch)
        await stt.on_event("speech_start", {})
        await stt.on_event("final", {"text": ""})          # speech recognition closed it with no words
        await stt.on_event("speech_start", {})
        await stt.on_event("speech_end", {})               # and no transcript ever comes for this one
        await _wait(lambda: len(s.lines) == 2 and s.lines[-1]["what"] == "no_final", timeout=4)
        await stt.say("rate कितना है?")                     # they hang up before her answer
        await _hang_up(s, run)
        return s

    assert _every_line(_metrics(asyncio.run(scenario()).uuid)) == {1: "empty", 2: "no_final", 3: "unanswered"}


def test_lines_the_noise_gate_drops_and_a_false_start(monkeypatch):
    async def scenario():
        s, run, stt = await _start("+919811200005", ScriptedLLM(["जी।"]), monkeypatch)
        s._is_background = lambda level: True
        await stt.say("दूर से कोई बोल रहा है")              # near-silent
        s._is_background = lambda level: False
        s._no_voice = lambda now: (True, 0.1)
        await stt.say("ठक")                                 # loud, but no voice in it
        s._no_voice = lambda now: (False, 0.9)

        async def cut(text, now):  # (the code's own false start: a "हाँ" that cut her reply as it began)
            return True

        s._false_start = cut
        await stt.say("हाँ")
        await _hang_up(s, run)
        return s

    assert _every_line(_metrics(asyncio.run(scenario()).uuid)) == {1: "near_silent", 2: "no_voice", 3: "false_start"}


def test_a_real_false_start_and_the_reply_that_starts_again(monkeypatch):
    """The code's own false start (tests/test_false_start_and_lists.py): a "ठीक है?" that cut her reply as it began is
    not their answer, and the reply that starts again answers their line again."""
    FakeTTSStream.ms_per_sentence = 700

    async def scenario():
        reply = "माफ़ कीजिए, आवाज़ साफ़ नहीं आई। एक बार फिर बोलेंगे? मैं सुन रही हूँ।"
        llm = ScriptedLLM([reply, reply])
        s, run, stt = await _start("+919811200008", llm, monkeypatch)
        await stt.say("वो भी है ना")
        await _wait(lambda: len(llm.calls) == 1 and s.agent_audible() and s._turn_first_audio > 0, timeout=4)
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "मैं"})
        await stt.on_event("speech_end", {})
        await stt.on_event("final", {"text": "ठीक है?"})
        await _wait(lambda: s.false_starts == 1 and len(llm.calls) == 2 and s._reply_heard, timeout=6)
        await _hang_up(s, run)
        return s

    m = _metrics(asyncio.run(scenario()).uuid)
    assert _every_line(m) == {1: "answered", 2: "false_start"}
    assert [r["lines"] for r in m["speech_trace"]] == [[1], [1]]  # the reply that started again took line 1 back
    assert m["speech_trace"][0]["cut"] is True


def test_a_reply_cancelled_before_it_was_heard_gives_its_lines_to_the_next(monkeypatch):
    async def scenario():
        # slow enough that the second line comes before the first reply makes a sound, even on a busy machine
        llm = ScriptedLLM(["जी, बताइए आपका product क्या है?", "जी, makhana के लिए stand-up pouch अच्छा रहेगा।"], delay=0.3)
        s, run, stt = await _start("+919811200006", llm, monkeypatch)
        await stt.say("हमें pouch चाहिए")
        await _wait(lambda: s.responding() and not s._reply_heard, timeout=4)  # thinking: nothing heard yet
        await stt.say("makhana के लिए")                                         # new words: that reply is dropped
        # wait for the outcome, not for a number of AI requests or turns: when the second line comes within a few ms
        # of the first, both are taken as one turn and answered by one reply (also right); the checks below decide
        # (14 Dec 2026: this waited for exactly 2 requests and failed in about half the runs, the live code too)
        await _wait(lambda: s._reply_heard and s.state == "listening" and not s.responding(), timeout=10)
        await _hang_up(s, run)
        return s

    m = _metrics(asyncio.run(scenario()).uuid)
    assert _every_line(m) == {1: "joined", 2: "answered"} and m["lines"][0]["into"] == 2
    assert [r["lines"] for r in m["speech_trace"]] == [[1, 2]]


def test_a_ready_line_she_plays_is_never_her_answer(monkeypatch):
    """A system line (a ready clip: the closing line at the time limit, "मैं सुन रही हूँ") that plays while her reply is
    still being written doesn't answer their words."""
    async def scenario():
        llm = ScriptedLLM(["जी, बताइए आपका product क्या है?"], delay=0.5)
        s, run, stt = await _start("+919811200009", llm, monkeypatch)
        await stt.say("rate कितना है?")
        await _wait(lambda: s.responding() and not s._reply_heard, timeout=4)
        await s._speak_system("hello_reply", "जी, मैं सुन रही हूँ।")
        await _hang_up(s, run)
        return s

    assert _every_line(_metrics(asyncio.run(scenario()).uuid)) == {1: "unanswered"}


def test_words_after_the_call_began_to_end_are_counted(monkeypatch):
    async def scenario():
        s, t = await _new_session(_lead("+919811200007"), _cfg(), ScriptedLLM([]), monkeypatch)
        try:
            s.ending = True
            await s._on_stt("final", {"text": "hello hello"})
            await s._on_stt("final", {"text": "  "})  # nothing said: no line
        finally:  # never run: the app's shutdown in a later test would wait for it forever
            manager.sessions.pop(s.uuid, None)
        return s

    s = asyncio.run(scenario())
    assert [(line["what"], line["text"]) for line in s.lines] == [("after_end", "hello hello")]
