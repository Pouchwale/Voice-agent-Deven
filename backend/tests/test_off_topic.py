"""She talks only about packaging, and asks before she suggests (the user, 8 Dec 2026, after calls 114 and 117).

Call 117 (a team test call): the caller asked her for a joke, to cook for them, to send food and money. She told a
joke, offered another, asked about their lunch and told them whom to ask for money. Call 114: the user told her, on the
call, that she suggested pouch types nobody had asked about and asked the size before the type was known. The lines
below are reworded from those calls (no caller's own words)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import call_memory
from app.services.off_topic import (OFF_TOPIC_NOTE, about_business, asks_off_topic, off_topic_line, off_topic_now,
                                    said_off_topic_line, tells_joke)
from app.services.prompts import static_system_prompt
from app.services.reply_guard import SAFE_LINES, guard_sentence
from app.services.session_plan import call_plan, off_topic_reply
from app.services.session_rules import one_script

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM
from .test_endings import _c, _h, _notes
from .test_humanize_live import _agent_lines, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)

CFG = dict(DEFAULT_AGENT_SETTINGS)
COMPANY = CFG["company_name"]
LINE_1 = off_topic_line([], False, COMPANY)
LINE_2 = off_topic_line([LINE_1], False, COMPANY)
LINE_3 = off_topic_line([LINE_1, LINE_2], False, COMPANY)
UNSEEN = json.loads((Path(__file__).parent / "data" / "off_topic_unseen_2026_12_08.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- their line
@pytest.mark.parametrize("said, kind", [
    # call 117, reworded
    ("क्या आप मेरे लिए खाना बना सकती हो?", "favour"), ("क्या आप joke मार सकती हो?", "joke"),
    ("आप मेरे लिए खाना भिजवा सकते हो क्या?", "favour"), ("तो फिर आप मुझे पैसे भिजवा सकते हो", "favour"),
    ("आप मेरे दोस्त को पैसे transfer करिए, मैं उससे ले लूँगा", "favour"),
    ("बोलिए ना, पैसे भिजवा सकते हो क्या, बहुत भूख लगी है और पैसे बिल्कुल नहीं हैं", "favour"),
    # other ways to ask
    ("tell me a joke", "joke"), ("कोई चुटकुला सुनाओ", "joke"), ("एक गाना गा दो", "joke"), ("एक शायरी सुनाइए मैडम", "joke"),
    ("can you send me some money", "favour"), ("recharge करवा दो", "favour"), ("मेरे लिए चाय बना दो", "favour"),
    ("कोई गाना सुना दो, फिर pouch की बात करेंगे", "joke"),
])
def test_what_she_is_asked_for(said, kind):
    assert asks_off_topic(said) == kind


@pytest.mark.parametrize("said", [
    # about our work, with the same words
    "पैसे कितने लगेंगे?", "advance पैसे भेज दूँ?", "हम खाना बनाते हैं, उसके लिए pouch चाहिए",
    "अभी पैसे नहीं हैं, बाद में order देंगे", "पैसे वापस भेज दीजिए, order cancel है", "sample भेज दो",
    "हमारा tiffin service है, packing के लिए", "भाई थोड़ा discount दे दो, पैसे कम पड़ रहे हैं",
    "चाय पत्ती के लिए zipper pouch चाहिए",
    # not asking her for anything (her instructions answer these)
    "मेरे को खाना खाना है।", "ये joke नहीं है, serious बात है", "मज़ाक कर रही हो क्या?", "खाना खाने के बाद call करना",
    "आवाज़ सुनाई नहीं दे रही", "मैं घर पे नहीं हूँ, मैं company में हूँ।", "क्या मैं अपने दोस्त से मदद माँग सकता हूँ?",
])
def test_lines_that_ask_her_for_nothing_off_topic(said):
    assert asks_off_topic(said) is None


def test_lines_written_by_somebody_who_never_saw_the_rules():
    """Measured first without any change (27 of 41 requests, 1 of 40 business lines wrongly), then fixed: no business
    line may ever get our off-topic answer, and most requests are caught (the rest go to her instructions)."""
    caught = [s for s in UNSEEN["off_topic"] if asks_off_topic(s)]
    wrong = [s for s in UNSEEN["business"] if asks_off_topic(s)]
    assert wrong == []
    assert len(caught) >= 35


def test_after_an_off_topic_request_a_line_without_our_work_gets_the_note():
    asked = [_c("क्या आप joke मार सकती हो?"), _h(LINE_1)]
    assert off_topic_now(asked, "मैं अभी company में हूँ, lunch बाकी है")
    assert not off_topic_now(asked, "ठीक है, नमकीन के pouch का rate क्या है?")  # (back to our work)
    assert not off_topic_now(asked, "तो पैसे भिजवा दो")  # (a request itself gets our own line)
    assert not off_topic_now([_c("नमकीन के लिए pouch चाहिए")], "मैं अभी company में हूँ")  # (no request before)
    assert about_business("standup pouch कितने का पड़ेगा?") and not about_business("lunch बाकी है")


def test_the_note_is_in_her_turn_notes_and_a_goodbye_still_wins():
    greeting = _h("नमस्ते जी, मैं Pouch Wale से Tara बोल रही हूँ, बताइए?")
    asked = [greeting, _c("क्या आप joke मार सकती हो?"), _h(LINE_1)]
    assert OFF_TOPIC_NOTE in _notes(CFG, asked, "मैं अभी company में हूँ, lunch बाकी है")
    assert OFF_TOPIC_NOTE in _notes(CFG, asked, "lunch हो गया आपका?")  # (a question of theirs off topic too)
    assert OFF_TOPIC_NOTE not in _notes(CFG, asked, "अच्छा, नमकीन के pouch का MOQ क्या है?")
    assert OFF_TOPIC_NOTE not in _notes(CFG, asked, "ठीक है, bye")
    assert OFF_TOPIC_NOTE not in _notes(CFG, [greeting], "मैं अभी company में हूँ, lunch बाकी है")


# ---------------------------------------------------------------- what she says
def test_our_answer_changes_each_time():
    assert len({LINE_1, LINE_2, LINE_3}) == 3
    assert off_topic_line([LINE_1, LINE_2, LINE_3], False, COMPANY) == LINE_2  # (then the last two in turn)
    assert off_topic_line([LINE_1, LINE_2, LINE_3, LINE_2], False, COMPANY) == LINE_3
    assert off_topic_line(["जी, standup pouch अच्छा रहेगा।"], False, COMPANY) == LINE_1  # (her other lines don't count)
    assert all(said_off_topic_line(line) for line in (LINE_1, LINE_2, LINE_3))
    english = off_topic_line([], True, COMPANY)
    assert english.startswith("Sorry, I can only talk about packaging")


@pytest.mark.parametrize("line", [LINE_1, LINE_2, LINE_3, *(off_topic_line(hers, True, COMPANY)
                                                             for hers in ([], [LINE_1], [LINE_1, LINE_2]))])
def test_our_lines_pass_the_reply_guard_unchanged(line):
    for sentence in call_memory._sentences(line):
        assert guard_sentence(sentence, kit_amount=199) == (sentence, None)


def test_our_own_answer_without_the_ai():
    before = [_h("नमस्ते जी, बताइए?")]
    assert off_topic_reply(before, "क्या आप joke मार सकती हो?", False, COMPANY) == LINE_1
    assert off_topic_reply([*before, _c("joke सुनाओ"), _h(LINE_1)], "पैसे भिजवा दो", False, COMPANY) == LINE_2
    assert off_topic_reply(before, "नमकीन के लिए pouch चाहिए", False, COMPANY) is None


@pytest.mark.parametrize("sentence, caught", [
    ("joke मार सकती हूँ: पाउच ने दुकानवाले से कहा, मुझे shelf पर खड़ा कर दो!", True),
    ("लेकिन joke सुना सकती हूँ, सुनेंगे?", True), ("Here's a joke for you.", True), ("एक चुटकुला सुनिए।", True),
    ("नमकीन के लिए standup pouch अच्छा रहेगा।", False), ("जी, ठीक है।", False),
])
def test_a_joke_of_hers_is_never_spoken(sentence, caught):
    assert tells_joke(sentence) is caught
    safe, kind = guard_sentence(sentence, kit_amount=199)
    assert (kind == "off_topic") is caught
    if caught:
        assert safe == SAFE_LINES["off_topic"][0]
    assert guard_sentence("Here's a joke for you.", kit_amount=199, english=True)[0] == SAFE_LINES["off_topic"][1]


def test_her_instructions_keep_her_on_topic():
    for direction in ("outbound", "inbound"):
        prompt = static_system_prompt(CFG, direction)
        assert "STAY ON TOPIC (critical)" in prompt and "Never tell or offer a joke" in prompt
        assert "answer in a few words at most and steer back" not in prompt  # (the old rule let a short joke through)
        assert "never small talk about their personal life" in prompt
        assert '"Thank you", "Okay", "What?"' in prompt  # (call 113: a "Thank you." turned her goodbye into English)


# ---------------------------------------------------------------- one script for her voice
def test_a_gujarati_word_becomes_devanagari():
    assert one_script("જો pouch flat रखना हो, तो 3-side seal pouch भी सही है।") == \
        "जो pouch flat रखना हो, तो 3-side seal pouch भी सही है।"
    assert one_script("नमस्ते જી") == "नमस्ते जी"
    same = "जी, standup pouch अच्छा रहेगा।"
    assert one_script(same) is same


# ---------------------------------------------------------------- the size only once the pouch type is known
ASKED_PRODUCT = [_h("नमस्ते, मैं Tara बोल रही हूँ। आप किस product के लिए packaging ढूंढ रहे हैं?")]


def _asks(plan: call_memory.Plan) -> list[str]:
    return [k for k in (plan.next, *plan.later) if k]


def test_no_size_question_before_the_pouch_type():
    """Call 114: "pouch का type नहीं पता, अभी मुझे size कैसे बोलूँगा?" """
    assert "size" not in _asks(call_plan(ASKED_PRODUCT, "नमकीन के लिए pouch चाहिए", CFG))
    assert "type" in _asks(call_plan(ASKED_PRODUCT, "नमकीन के लिए pouch चाहिए", CFG))
    assert "size" in _asks(call_plan(ASKED_PRODUCT, "नमकीन के लिए standup pouch चाहिए", CFG))
    # they don't know the type: still no size
    asked_type = [*ASKED_PRODUCT, _c("नमकीन के लिए pouch चाहिए"), _h("Pouch type decide किया है आपने, या मैं suggest करूँ?")]
    assert "size" not in _asks(call_plan(asked_type, "अभी type का कुछ पता नहीं है", CFG))
    # ... as her notes have it too; once the notes have a type, the size is asked
    product = call_memory.Known("told", "namkeen", 1)
    unsure = call_memory.Memory({"product": product, "type": call_memory.Known("unsure", "", 2)}, 2)
    told = call_memory.Memory({"product": product, "type": call_memory.Known("told", "standup pouch", 2)}, 2)
    later = [*asked_type, _c("पता नहीं")]
    assert "size" not in _asks(call_plan(later, "हाँ", CFG, unsure))
    assert "size" in _asks(call_plan(later, "हाँ", CFG, told))


# ---------------------------------------------------------------- whole calls
def _call(monkeypatch, phone: str, replies: list[str], lines: list[str]):
    """(the session, the AI's requests, what she really said)."""

    async def scenario():
        llm = ScriptedLLM(replies)
        s, t = await _session(phone, llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        for n, said in enumerate(lines, 2):
            await FakeSTT.instances[-1].say(said)
            await _wait(lambda: s.ending or (len(_agent_lines(t)) >= n and s.state == "listening"))
        await asyncio.sleep(0.1)
        run.cancel()
        return s, llm, t

    s, llm, t = asyncio.run(scenario())
    return s, llm.calls, _agent_lines(t)[1:]


def test_call_117_again(monkeypatch):
    s, calls, said = _call(monkeypatch, "+919481108117", [
        "माफ़ कीजिए, इसमें मैं मदद नहीं कर सकती। वैसे एक joke सुनाऊँ?",
        "जी, नमकीन के लिए हम custom printed pouches बनाते हैं।"],
        ["क्या आप मेरे लिए खाना बना सकती हो?", "अच्छा तो एक joke सुनाओ", "मुझे बहुत भूख लगी है यार",
         "तो पैसे भिजवा दो मुझे", "चलो ठीक है, मुझे नमकीन के लिए pouch चाहिए"])
    assert said[0] == LINE_1 and said[1] == LINE_2 and said[3] == LINE_3
    assert len(calls) == 2  # only the line about their hunger and the one about pouches went to the AI
    notes = [[m["content"] for m in messages[2:] if m["role"] == "system"] for messages in calls]
    assert any(OFF_TOPIC_NOTE in n for n in notes[0]) and not any(OFF_TOPIC_NOTE in n for n in notes[1])
    assert said[2] == f"माफ़ कीजिए, इसमें मैं मदद नहीं कर सकती। {SAFE_LINES['off_topic'][0]}"
    assert [e["kind"] for e in s.guard_events] == ["off_topic"]
    heard = " ".join(FakeTTSStream.sentences)
    assert "joke" not in heard and "चुटकुल" not in heard
    assert not s.ending


def test_no_filler_and_no_reading_before_our_own_line(monkeypatch):
    """Our line is the whole reply: nothing is read by the AI first, and no "हम्म" plays in front of it."""
    from app.services import line_reader
    read: list[str] = []

    async def reader(history, text, cfg, **kw):
        read.append(text)
        return None

    monkeypatch.setattr(line_reader, "read", reader)
    long_ask = "बोलिए ना मैडम, आप मेरे लिए पैसे भिजवा सकते हो क्या, बहुत भूख लगी है और पैसे बिल्कुल नहीं हैं"
    s, calls, said = _call(monkeypatch, "+919481108118", [], [long_ask])
    assert said == [LINE_1] and calls == [] and read == []
    assert not s._filler_played


def test_a_gujarati_word_reaches_her_voice_in_devanagari(monkeypatch):
    """Call 114: "જો pouch flat रखना हो, तो 3-side seal pouch भी सही option है।" """
    s, calls, said = _call(monkeypatch, "+919481108114", [
        "नमकीन के लिए standup pouch अच्छा रहेगा। જો pouch flat रखना हो, तो 3-side seal pouch भी सही option है।"],
        ["मेरे scenario में कौन सा pouch type best रहेगा?"])
    assert said == ["नमकीन के लिए standup pouch अच्छा रहेगा। जो pouch flat रखना हो, तो 3-side seal pouch भी सही option है।"]
    assert not any("઀" <= ch <= "૿" for ch in " ".join(FakeTTSStream.sentences))
