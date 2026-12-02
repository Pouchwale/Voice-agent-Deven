"""What a customer wants of the call now, in words no rule knows (line_reader.WANTS).

2026-12-01: in two sets of lines from somebody who never saw the rules, 27 people in each wanted to stop and said they had
told us so before. The word rules missed 15 of the 27 in the second set, and took 6 for a complaint about a repeated
question: then she says sorry, asks the next question and never ends the call. So the message she reads before she answers
now also says what they want of the call, with their own words as proof.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.services import call_memory, end_reader, line_reader
from app.services.call_memory import Known, Memory, merge
from app.services.endings import may_end, not_now, put_off
from app.services.line_reader import WANTS, build_request, parse
from app.services.pressing import CLOSING
from app.services.prompts import MOOD_NOTES, NO_CALLS_NOTE, TOLD_YOU_NOTE, says_already_told
from app.services.session import (CallSession, answer_kind, call_ending, call_plan, later_lines, pressed, read_first,
                                  told_already, wants_now)

from .fakes import FakeSTT, ScriptedLLM
from .test_call_memory import CFG
from .test_endings import _c, _h, _Said
from .test_humanize_live import _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)
from .test_pressing import _asked

PIECES = _h("आपको अभी कितने pieces चाहिए?")
LATER = "train में हूँ जी, कहा था ना कल सुबह घर पहुँचूँगा तब करना।"
NO = "हमें interest होता तो पहली बार में ही हाँ बोलते, समझ रही हैं ना आप"
NO_CALLS = "block करना पड़ेगा लगता है, बोलने से तो phone बंद हुए नहीं आपके"
TOLD = "पूरी रामायण सुना दी, अब पूछ रही हो सीता कौन थी"


def _read(said: str, wants: str, words: str, history=(PIECES,)) -> Memory:
    content = json.dumps({"facts": [], "products": [], "wants": wants, "wants_words": words}, ensure_ascii=False)
    got = parse(content, list(history), said, CFG, kind=answer_kind)
    assert got is not None
    return got


def meant(said: str, wants: str, last: dict = PIECES) -> dict:
    return {(said, last["content"]): wants}


# ---------------------------------------------------------------- the request and its proof
def test_one_request_also_says_what_they_want():
    rq = build_request([PIECES], LATER, CFG)
    schema = rq["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["wants"]["enum"] == list(WANTS) and {"wants", "wants_words"} <= set(schema["required"])
    for wants in WANTS:
        assert f'- "{wants}"' in rq["messages"][0]["content"]
    assert "whenever you aren't sure" in rq["messages"][0]["content"]


@pytest.mark.parametrize("wants, words, kept", [
    ("later", "train में हूँ", "later"), ("later", "कल सुबह घर पहुँचूँगा तब करना", "later"), ("later", "TRAIN में हूँ जी,", "later"),
    ("later", "गाड़ी चला रहा हूँ", ""),          # not their words
    ("later", "train कल सुबह", ""), ("later", "में हूँ घर", ""),  # put together from them
    ("later", "", ""), ("later", "।", ""), ("talk", "train में हूँ", ""), ("busy", "train में हूँ", ""), ("", "train में हूँ", "")])
def test_only_with_their_own_words(wants, words, kept):
    assert _read(LATER, wants, words).wants == kept


def test_an_answer_without_it_still_gives_the_facts():
    got = parse(json.dumps({"facts": [{"topic": "pieces", "value": "पाँच हज़ार"}], "products": []}), [PIECES],
                "पाँच हज़ार चाहिए हमें अभी के लिए बस इतना ही", CFG, kind=answer_kind)
    assert got.wants == "" and got.topics["pieces"] == Known("told", "पाँच हज़ार", 1)
    odd = parse(json.dumps({"facts": [], "products": [], "wants": ["later"], "wants_words": ["train"]}), [PIECES], LATER, CFG,
                kind=answer_kind)
    assert odd is not None and odd.wants == ""


def test_it_never_stays_in_the_notes():
    assert merge(Memory({}, 1), _read(LATER, "later", "train में हूँ")).wants == ""
    assert merge(_read(LATER, "later", "train में हूँ"), Memory({}, 2)).wants == ""


# ---------------------------------------------------------------- the rules
def test_wanting_to_stop_comes_before_i_told_you():
    said = "दूसरी line पे हूँ, बोल दिया ना, मैं खुद call कर लूंगा"
    assert says_already_told(said) and told_already([PIECES], said, None)
    for wants in ("later", "no", "no_calls"):
        assert not told_already([PIECES], said, meant(said, wants))
    assert told_already([PIECES], said, meant(said, "told"))
    assert not says_already_told(TOLD) and not told_already([PIECES], TOLD, {}) and told_already([PIECES], TOLD, meant(TOLD, "told"))


def test_a_reading_is_only_for_that_line_after_that_line_of_hers():
    reads = meant(LATER, "later")
    assert wants_now([PIECES], LATER, reads) == "later"
    assert wants_now([_h("नमस्ते!")], LATER, reads) == "" == wants_now([PIECES], "ठीक है", reads) == wants_now([], LATER, None)
    assert later_lines({**reads, **meant(NO, "no")}) == {(LATER, PIECES["content"])} and later_lines(None) == frozenset()


def test_not_now_stays_until_they_talk_on():
    later = later_lines(meant(LATER, "later"))
    assert not not_now([PIECES], LATER) and not_now([PIECES], LATER, later)
    call = [PIECES, _c(LATER), _h("जी, कल सुबह call करेंगे।")]
    assert not put_off(call) and put_off(call, later)
    assert not_now(call, "ठीक है", later) and not not_now(call, "ठीक है")
    on = [*call, _c("अच्छा सुनो, मुझे नमकीन के लिए दो हज़ार pouch चाहिए"), _h("जी।")]
    assert not put_off(on, later) and not not_now(on, "standup वाला", later)


def test_a_time_for_the_call_she_asked_about_is_not_later():
    when = _h("जी, कब call करूँ आपको?")
    later = later_lines(meant("कल दोपहर जब मैं घर पर रहूँगा तब ठीक रहेगा", "later", when))
    assert not not_now([when], "कल दोपहर जब मैं घर पर रहूँगा तब ठीक रहेगा", later)
    assert not put_off([when, _c("कल दोपहर जब मैं घर पर रहूँगा तब ठीक रहेगा")], later)


def _end(said: str, wants: str = "", read: bool | None = None):
    return call_ending([PIECES], said, call_plan([PIECES], said, CFG), read, meant(said, wants) if wants else None)


def test_which_endings_it_allows():
    assert not _end(LATER).ok and _end(LATER, "later").ok and _end(LATER, "later").why == "they are busy"
    # no: only when the second check agrees
    for said in (NO, NO_CALLS):
        for wants in ("no", "no_calls"):
            assert not _end(said, wants).ok and not _end(said, wants, False).ok and _end(said, wants, True).ok, (said, wants)
    assert not _end(TOLD, "told").ok and _end(TOLD, "told").why == "they complained"
    ending = may_end(LATER, [PIECES], asks=True, complains=False, unclear=False, questions_left=True,
                     later=later_lines(meant(LATER, "later")))
    assert not ending.ok and ending.why == "they asked something"  # the answer comes first


def test_no_closing_message_for_somebody_who_wants_to_stop():
    h = _asked(2)
    said = "rate बताओ, नहीं तो ये सब मेरे काम का नहीं है भाई"
    last = {"content": h[-1]["content"]}
    assert pressed(h, said).step == "closing"
    for wants in ("later", "no", "no_calls"):
        assert pressed(h, said, meant=meant(said, wants, last)).step == "", wants
    assert pressed(h, said, meant=meant(said, "told", last)).step == "closing"


def _notes(said: str, wants: str = "", no_calls: str | None = None) -> list[str]:
    stub = _Said(CFG, [_h("आप किस product के लिए packaging ढूँढ रहे हैं?"), _c("नमकीन के लिए"), PIECES])
    stub.meant = meant(said, wants) if wants else {}
    return CallSession._turn_notes(stub, said, None, no_calls, None)


def _asks_next(notes: list[str]) -> bool:
    return any("in this order:" in n for n in notes)


def test_her_notes():
    plain = _notes(LATER)  # no rule knows these words: "कहा था ना" was taken for a complaint, and she went on
    assert _asks_next(plain) and TOLD_YOU_NOTE in plain and MOOD_NOTES["busy"] not in plain
    for said, wants in ((LATER, "later"), (NO, "no"), (NO_CALLS, "no_calls")):
        got = _notes(said, wants)
        assert not _asks_next(got) and TOLD_YOU_NOTE not in got, (said, wants)
        assert (MOOD_NOTES["busy"] in got) is (wants == "later"), (said, wants)
    assert TOLD_YOU_NOTE in _notes(TOLD, "told") and TOLD_YOU_NOTE not in _notes(TOLD)
    assert MOOD_NOTES["busy"] not in _notes(LATER, "later", NO_CALLS_NOTE)
    when = _h("जी, कब call करूँ आपको?")
    stub = _Said(CFG, [when])
    stub.meant = meant("जब मैं शाम को घर पहुँचूँगा तब ठीक रहेगा", "later", when)
    assert MOOD_NOTES["busy"] not in CallSession._turn_notes(stub, "जब मैं शाम को घर पहुँचूँगा तब ठीक रहेगा", None, None, None)


def test_her_next_note_still_asks_nothing():
    """After "not now" in their own words comes "ठीक है": her questions wait until they talk on."""
    stub = _Said(CFG, [_h("आप किस product के लिए packaging ढूँढ रहे हैं?"), _c("नमकीन के लिए"), PIECES, _c(LATER), _h("जी, समझ गई।")])
    stub.meant = {}
    assert _asks_next(CallSession._turn_notes(stub, "अच्छा सुनो", None, None, None))
    stub.meant = meant(LATER, "later")
    assert not _asks_next(CallSession._turn_notes(stub, "हाँ ठीक है", None, None, None))


def test_a_complaint_is_read_even_when_she_has_nothing_to_ask():
    said = "अभी आपने बताया नहीं क्या, मैंने पहले ही बता दिया था सब कुछ"
    all_told = Memory({key: Known("told", "x", 1) for key in call_memory.TOPICS}, 1)
    assert call_plan([PIECES], said, CFG, all_told).next is None
    assert says_already_told(said) and read_first([PIECES], said, CFG, all_told)
    assert not read_first([PIECES], "ठीक है जी, हम लोग ये सब देख लेंगे फिर बाद में आराम से", CFG, all_told)


# ---------------------------------------------------------------- live calls
def _call(monkeypatch, phone: str, replies: list[str], lines: list[str], wants: dict[str, tuple[str, str]], *, go: bool = True):
    """(the session, the AI's requests, her spoken replies, the lines the second check read). wants: line -> its reading;
    go: the second check's answer."""
    checked: list[str] = []

    async def reading(history, text, cfg, *, kind):
        return _read(text, *wants.get(text, ("talk", "")), history=history)

    async def ask(history, text):
        checked.append(text)
        return go

    monkeypatch.setattr(line_reader, "read", reading)
    monkeypatch.setattr(end_reader, "ask", ask)

    async def scenario():
        llm = ScriptedLLM(replies)
        s, _ = await _session(phone, llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        for n, said in enumerate(lines, 1):
            await FakeSTT.instances[-1].on_event("final", {"text": said})
            await _wait(lambda n=n: (len(llm.calls) >= n and s.state == "listening") or s.ending)
        run.cancel()
        hers = [m["content"] for m in s.history if m["role"] == "assistant"][1:]
        return s, llm.calls, hers

    s, calls, hers = asyncio.run(scenario())
    return s, calls, hers, checked


def _system(call: list[dict]) -> list[str]:
    return [str(m["content"]) for m in call if m["role"] == "system"]


def test_later_in_a_call(monkeypatch):
    s, calls, hers, checked = _call(monkeypatch, "+919481108001", [
        "जी, कल सुबह call करेंगे। आपको कितने pieces चाहिए?", "जी, ठीक है। आपका design ready है?"], [LATER, "ठीक है"],
        {LATER: ("later", "train में हूँ")})
    assert MOOD_NOTES["busy"] in _system(calls[0]) and not _asks_next(_system(calls[0])) and not checked
    assert "कितने pieces" not in hers[0] and "design" not in hers[1]  # none of her questions, also after their "ठीक है"
    assert {e["kind"] for e in s.guard_events} == {"busy_question"} and list(s.meant.values()) == ["later"]


def test_no_in_a_call_needs_the_second_check(monkeypatch):
    s, calls, hers, checked = _call(monkeypatch, "+919481108002", ["जी, कोई बात नहीं। धन्यवाद! [END_CALL]"], [NO],
                                    {NO: ("no", "हमें interest होता तो पहली बार में ही हाँ बोलते")})
    assert checked == [NO] and s.ending and any("They are closing the conversation" in n for n in _system(calls[0]))
    s, calls, hers, checked = _call(monkeypatch, "+919481108003", ["जी, ठीक है। आपको कितने pieces चाहिए?"], [NO],
                                    {NO: ("no", "हमें interest होता तो पहली बार में ही हाँ बोलते")}, go=False)
    assert checked and set(checked) == {NO} and not s.ending and "कितने" not in hers[0] and not s.no_calls


def test_after_a_no_she_does_not_repeat_our_next_step(monkeypatch):
    step = "हमारी team आज ही आपको call करके exact quote देगी।"
    s, calls, hers, checked = _call(
        monkeypatch, "+919481108008", [f"जी, समझ गई। {step}", f"जी, ठीक है। {step}"],
        ["नमकीन के लिए standup pouch चाहिए हमें पाँच हज़ार pieces", NO],
        {NO: ("no", "हमें interest होता तो पहली बार में ही हाँ बोलते")}, go=False)
    assert step in hers[0] and "call" not in hers[1] and hers[1].startswith("जी")
    assert "repeated" in [e["kind"] for e in s.guard_events] and not s.ending


def test_no_more_calls_in_a_call(monkeypatch):
    words = "बोलने से तो phone बंद हुए नहीं आपके"
    s, calls, hers, checked = _call(monkeypatch, "+919481108004", ["माफ़ कीजिए जी। धन्यवाद! [END_CALL]"], [NO_CALLS],
                                    {NO_CALLS: ("no_calls", words)})
    assert s.no_calls and NO_CALLS_NOTE in _system(calls[0])
    s, calls, hers, checked = _call(monkeypatch, "+919481108005", ["जी, बताइए।"], [NO_CALLS], {NO_CALLS: ("no_calls", words)}, go=False)
    assert not s.no_calls and NO_CALLS_NOTE not in _system(calls[0]) and not s.ending


def test_told_in_a_call(monkeypatch):
    s, calls, hers, checked = _call(monkeypatch, "+919481108006", ["माफ़ कीजिए जी, समझ गई। आपका product क्या है?"], [TOLD],
                                    {TOLD: ("told", "पूरी रामायण सुना दी")})
    assert TOLD_YOU_NOTE in _system(calls[0]) and not checked and not s.ending


def test_without_proof_the_rules_decide(monkeypatch):
    s, calls, hers, checked = _call(monkeypatch, "+919481108007", ["जी, ठीक है।"], [LATER], {LATER: ("no", "मुझे नहीं चाहिए")})
    assert not checked and not s.meant and MOOD_NOTES["busy"] not in _system(calls[0])


def test_the_closing_message_still_comes_after_a_talk_reading(monkeypatch):
    h = _asked(2)
    assert pressed(h, "अब rate बताओ", meant={}).step == "closing" and CLOSING[0]
