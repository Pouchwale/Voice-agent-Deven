"""Call 101 (2026-12-01): a long message is read by the AI before she answers it, and her reply was only started after
that. 7 of her 32 replies came 1.25-1.6 s later, and 4 of those readings weren't even in time. Her reply is now written
meanwhile, and used when the reading changes nothing."""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from app.services import call_memory, line_reader, order_reader
from app.services import session as session_mod
from app.services.call_memory import Memory
from app.services.line_reader import parse
from app.services.session import CallSession, _Prefetch, answer_kind

from .fakes import FakeSTT, ScriptedLLM
from .test_humanize_live import _agent_lines, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)
from .test_line_reader import CFG, CHILTUR
from .test_reply_speed import SlowFirst

REAL_WRITE_AHEAD = CallSession.__dict__["_write_ahead"]  # conftest switches it off for scripted tests
LONG = "हमारा काम ये है कि हम लोग बहुत समय से ये सब करते हैं भाई"


@pytest.fixture(autouse=True)
def ahead(monkeypatch):
    monkeypatch.setattr(CallSession, "_write_ahead", REAL_WRITE_AHEAD)


def _reads(monkeypatch, seconds: float, found=None):
    """The AI reads a message in `seconds`. found(history, text): what it says. Returns (what was read, what was stopped)."""
    seen: list[str] = []
    stopped: list[str] = []

    async def reading(history, text, cfg, *, kind):
        seen.append(text)
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            stopped.append(text)
            raise
        return found(history, text) if found else Memory({}, 0)

    monkeypatch.setattr(line_reader, "read", reading)
    return seen, stopped


def _chiltur(history, text, wants: str = ""):
    content = json.dumps({"facts": [{"topic": "company", "value": "Chiltur"}], "products": ["chilli", "turmeric"],
                          "wants": wants or "talk", "wants_words": ""}, ensure_ascii=False)
    got = parse(content, history, text, CFG, kind=answer_kind)
    return got._replace(wants=wants) if wants else got


def _size(history, text):
    """Something only the AI found."""
    return Memory({"size": call_memory.Known("told", "250 gram", 1)}, 0)


async def _one_reply(phone: str, llm, monkeypatch, text: str = LONG, *, during=None, **cfg):
    """One line of theirs. (seconds until her words went to the voice, her lines, the session)."""
    s, t = await _session(phone, llm, monkeypatch, qualification_questions=CFG["qualification_questions"], **cfg)
    run = asyncio.create_task(s.run())
    await _wait(lambda: s.greeted and s.state == "listening")
    start = time.monotonic()
    await FakeSTT.instances[-1].say(text)
    if during:
        await during(s)
    await _wait(lambda: s._turn_sent_at > start)
    took = s._turn_sent_at - start
    await _wait(lambda: len(_agent_lines(t)) >= 2 and s.state == "listening")
    early = s._turn_early
    run.cancel()
    return took, _agent_lines(t)[1:], s, early


def test_a_reading_that_finds_nothing_costs_no_time(monkeypatch):
    """Her first words take 0.6 s, and so does the reading: together, not one after the other."""
    seen, _ = _reads(monkeypatch, 0.6)
    llm = SlowFirst(["जी, समझ गई।"], stall=[0.6])
    took, said, s, early = asyncio.run(_one_reply("+919482101001", llm, monkeypatch))
    assert seen == [LONG] and len(llm.calls) == 1 and said == ["जी, समझ गई।"]
    assert 0.55 < took < 1.0 and early == "written during the check"
    assert s.prefetch_used == 0  # (that counts replies started before their final words)


def test_what_the_reading_finds_is_in_her_reply(monkeypatch):
    """The reply that was started without it is stopped, and another one is written with it."""
    _reads(monkeypatch, 0.3, _size)
    llm = SlowFirst(["पहला reply", "जी, समझ गई।"], stall=[0.05, 0])
    took, said, s, early = asyncio.run(_one_reply("+919482101002", llm, monkeypatch))
    assert len(llm.calls) == 2 and said == ["जी, समझ गई।"] and early == "notes differ"
    asked, told = ("\n".join(str(m["content"]) for m in call if m["role"] == "system") for call in llm.calls)
    assert "250 gram" not in asked and "250 gram" in told and s.notes.topics["size"].value == "250 gram"


def test_what_the_code_knew_already_needs_no_second_request(monkeypatch):
    """The user's example (Chiltur, chilli and turmeric): the word patterns have found all of it."""
    _reads(monkeypatch, 0.3, _chiltur)
    llm = ScriptedLLM(["अच्छा जी, यानी दोनों के लिए अलग-अलग pouch।"])
    took, said, s, early = asyncio.run(_one_reply("+919482101013", llm, monkeypatch, CHILTUR))
    assert len(llm.calls) == 1 and early == "written during the check" and s.notes.topics["company"].status == "told"


def test_a_ready_reply_waits_only_a_moment(monkeypatch):
    """The reading takes 3 s: her reply, ready long before, goes out, and what the reading finds counts from the next one."""
    monkeypatch.setattr(session_mod, "READ_GRACE_SEC", 0.3)
    seen, stopped = _reads(monkeypatch, 1.6, lambda h, t: _chiltur(h, t, "later"))
    llm = ScriptedLLM(["जी, समझ गई।", "जी।"])

    async def scenario():
        took, said, s, early = await _one_reply("+919482101003", llm, monkeypatch, CHILTUR)
        before = dict(s.notes.topics), dict(s.meant)
        await _wait(lambda: s._newer_notes is not None, timeout=3)
        s._use_newer_notes()
        return took, said, s, early, before

    took, said, s, early, before = asyncio.run(scenario())
    assert 0.25 < took < 0.9 and early == "written during the check" and len(llm.calls) == 1
    assert before == ({}, {}) and not stopped
    assert s.notes.topics["company"].status == "told" and s.notes.items == ("chilli", "turmeric")
    assert list(s.meant.values()) == ["later"] and seen == [CHILTUR]


def test_with_no_words_yet_it_waits_for_the_reading_but_not_forever(monkeypatch):
    monkeypatch.setattr(session_mod, "READ_MAX_SEC", 0.7)
    _reads(monkeypatch, 3)
    llm = SlowFirst(["जी, समझ गई।"], stall=[1.0])
    took, said, s, early = asyncio.run(_one_reply("+919482101004", llm, monkeypatch))
    assert 0.95 < took < 1.5 and early == "written during the check" and len(llm.calls) == 1  # (no second request)


def test_the_reading_is_waited_for_while_it_can_still_come(monkeypatch):
    """Ready after 0.1 s, read after 0.4 s: inside the grace, so what it finds is in this reply."""
    _reads(monkeypatch, 0.4, _size)
    llm = ScriptedLLM(["पहला reply", "जी, समझ गई।"])
    took, said, s, early = asyncio.run(_one_reply("+919482101005", llm, monkeypatch))
    assert early == "notes differ" and len(llm.calls) == 2 and said == ["जी, समझ गई।"]


def test_a_sound_during_the_check_changes_nothing(monkeypatch):
    """Their words are final. A noise or a "हाँ" while she checks them doesn't throw away the reply to them."""
    _reads(monkeypatch, 0.6)
    llm = SlowFirst(["जी, समझ गई।"], stall=[0.6])

    async def noise(s):
        stt = FakeSTT.instances[-1]
        await asyncio.sleep(0.2)
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "हाँ"})
        await stt.on_event("speech_end", {})
        assert s._prefetch is not None and s._prefetch.ahead

    took, said, s, early = asyncio.run(_one_reply("+919482101006", llm, monkeypatch, during=noise))
    assert early == "written during the check" and len(llm.calls) == 1 and took < 1.0


def test_a_real_interruption_stops_both(monkeypatch):
    _, stopped = _reads(monkeypatch, 5)
    llm = SlowFirst(["जी, समझ गई।"], stall=[5])

    async def scenario():
        s, t = await _session("+919482101007", llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].say(LONG)
        await _wait(lambda: len(llm.calls) == 1)
        writing = s._prefetch
        await s.interrupt("speech")
        await asyncio.sleep(0.2)
        out = s._prefetch, writing.task.cancelled(), list(llm.stopped), list(stopped)  # (the end stops every task anyway)
        run.cancel()
        return out

    assert asyncio.run(scenario()) == (None, True, [0], [LONG])


def test_the_end_of_the_call_stops_it_too(monkeypatch):
    _reads(monkeypatch, 5)
    llm = SlowFirst(["जी, समझ गई।"], stall=[5])

    async def scenario():
        s, t = await _session("+919482101008", llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].say(LONG)
        await _wait(lambda: len(llm.calls) == 1)
        await s.end("user_hangup")
        await asyncio.sleep(0.1)
        return s

    s = asyncio.run(scenario())
    assert llm.stopped == [0] and s._prefetch is None


@pytest.mark.parametrize("n,text,over", [(1, "हाँ", {}), (2, "पाउच", {}), (3, LONG, {"fast_replies": False})])
def test_nothing_to_wait_for_nothing_is_started(monkeypatch, n, text, over):
    seen, _ = _reads(monkeypatch, 0.2)
    started: list[_Prefetch] = []
    real = _Prefetch.__init__

    def init(self, *a, **kw):
        real(self, *a, **kw)
        if self.ahead:
            started.append(self)

    monkeypatch.setattr(_Prefetch, "__init__", init)
    llm = ScriptedLLM(["जी, समझ गई।"])
    asyncio.run(_one_reply(f"+91948210110{n}", llm, monkeypatch, text, **over))
    assert not started and len(llm.calls) == 1


def test_an_order_check_is_not_waited_for_first_either(monkeypatch):
    """The check of a quantity agrees with the code's own reading: the reply written meanwhile is used."""
    async def ask(history, text, numbers):
        await asyncio.sleep(0.5)
        return None  # (no answer: the patterns decide, so nothing changes)

    monkeypatch.setattr(order_reader, "ask", ask)
    monkeypatch.setattr(session_mod, "worth_checking", lambda text: True)
    llm = SlowFirst(["जी, समझ गई।"], stall=[0.5])
    took, said, s, early = asyncio.run(_one_reply("+919482101010", llm, monkeypatch, "मुझे 5000 चाहिए"))
    assert early == "written during the check" and 0.45 < took < 0.9 and len(llm.calls) == 1


def test_one_failed_reply_is_written_again(monkeypatch):
    _reads(monkeypatch, 0.3)
    llm = SlowFirst(["", "जी, समझ गई।"], stall=[RuntimeError("no"), 0])
    took, said, s, early = asyncio.run(_one_reply("+919482101011", llm, monkeypatch))
    assert said == ["जी, समझ गई।"] and early == "failed" and len(llm.calls) == 2


def test_notes_that_come_during_the_check_keep_what_it_found(monkeypatch):
    """The call's notes, written in the background, may come while a message is read. Both count from the next reply on."""
    async def scenario():
        async def during(s):
            await asyncio.sleep(0.1)
            s._newer_notes = call_memory.merge(s.notes, Memory({"size": call_memory.Known("told", "250 gram", 1)}, 1))

        _reads(monkeypatch, 0.4, _chiltur)
        llm = ScriptedLLM(["पहला reply", "जी, समझ गई।"])
        took, said, s, early = await _one_reply("+919482101012", llm, monkeypatch, CHILTUR, during=during)
        here = dict(s.notes.topics)
        s._use_newer_notes()
        return here, s.notes

    here, later = asyncio.run(scenario())
    assert "company" in here and {"company", "size"} <= set(later.topics) and later.items == ("chilli", "turmeric")


def test_the_reading_itself_may_take_longer_than_she_waits():
    assert session_mod.READ_GRACE_SEC < session_mod.READ_MAX_SEC < line_reader.TIMEOUT_SEC
