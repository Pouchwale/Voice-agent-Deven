"""Tara never asks again for something the customer has told her or agreed to (services/call_memory.py).

Call 99 (2026-11-30): she suggested a quad seal bag, the customer agreed, and she asked for the pouch type again; she
asked for the quantity nine times. The wrong readings below are ones the model really gave on calls 90-99."""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import call_memory as memory
from app.services.call_memory import (EMPTY, Known, Memory, exchanges, memory_note, merge, one_question, parse, plan,
                                      questions_for, spoken_question, topics_asked)
from app.services.order_size import order_so_far, types_refused
from app.services.prompts import COMPANY_NAME_NOTE, NO_PACKAGING_NOTE, company_name_note, supplier_name_note
from app.services.session import CallSession, answer_kind, call_plan

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM
from .test_humanize_live import REAL_PREFETCH, _agent_lines, _session, _wait, fakes  # noqa: F401  (autouse fixture)

CFG = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
CFG["qualification_questions"] = [  # the team's list on 2026-11-30
    "आप किस product के लिए packaging ढूंढ रहे हैं? (product category)",
    "क्या मैं आपकी कंपनी का नाम जान सकती हूँ?",
    "क्या आपका design ready है? अगर नहीं, तो पूछिए: आपका design कब तक ready हो जाएगा? (Record: Ready / Not ready + by when)",
    "क्या pouch type already decided है, या हमारी team suggest करे?",
    "अभी आपको कितने pieces चाहिए? (quantity needed now)",
    "क्या आप अभी अपने product के लिए किसी तरह की packaging use कर रहे हैं? अगर हाँ, तो अगले turn में पूछिए: आप अभी किस company "
    "की packaging use कर रहे हैं? (उस company का नाम दोहराइए मत।)",
    "आपको कितने अलग-अलग designs या flavours चाहिए? (number of designs)",
    "क्या आपको pouch का size पता है? अगर नहीं, तो बताइए कि हमारी team सही size चुनने में help करेगी। (pouch size)",
    "Packaging कब तक चाहिए? (timeline / urgency)",
]
HEER, THEM = "assistant", "user"


def _call(*lines: str) -> list[dict]:
    """"H: ..." is Tara, "C: ..." the customer."""
    return [{"role": HEER if x.startswith("H:") else THEM, "content": x[2:].strip()} for x in lines]


# ---------------------------------------------------------------- her questions
@pytest.mark.parametrize("question, topics", [
    ("अच्छा जी, आपकी quantity कितनी होगी?", {"pieces"}), ("आप 3 side seal pouch के लिए quantity बता सकती हैं?", {"pieces"}),
    ("सही है जी, start कर रही हैं तो अभी कितने pieces चाहिए आपको?", {"pieces"}), ("How many pieces do you need now?", {"pieces"}),
    ("हर महीने लगभग कितने pouches लगते हैं?", {"pieces"}), ("आपकी quantity per order या per month कितनी है?", {"pieces"}),
    ("अभी pouch type decide है या हमारी team suggest करे?", {"type"}), ("आपको किस तरह का pouch चाहिए?", {"type"}),
    ("आप किस product के लिए packaging देख रहे हैं?", {"product"}), ("तो बताइए, आपका product क्या है?", {"product"}),
    ("आपकी company का नाम जान सकती हूँ?", {"company"}), ("आप अभी किस company की packaging use कर रहे हैं?", {"supplier"}),
    ("क्या अभी आप अपने product के लिए packaging use कर रहे हैं?", {"packaging_now"}),
    ("आपकी design ready है या अभी बन रही है?", {"design"}), ("आपका design कब तक ready हो जाएगा?", {"design_when"}),
    ("क्या आपका design ready है, या design कब तक ready होगा?", {"design", "design_when"}),
    ("आपके इस product के कितने अलग-अलग variants या SKUs हैं?", {"designs"}), ("क्या आपको pouch का size पता है?", {"size"}),
    ("आप packaging कब तक लेना चाहती हैं?", {"date"}), ("कोई urgency है?", {"date"}),
    ("क्या आप sample kit लेना चाहेंगे?", {"kit"}), ("कब call करूँ आपको, convenient टाइम बताएँ?", {"call_time"}),
    ("आपकी quantity कितनी चाहिए, और design ready है?", {"pieces", "design"}),
    # saying it back, offering one kind, anything else, or no question at all
    ("तो 2000 pieces, सही है?", set()), ("क्या मैं आपकी quantity confirm कर लूँ, लगभग एक हज़ार pieces?", set()),
    ("आप standup pouch लेना चाहेंगे?", set()), ("और कुछ जानना है आपको?", set()), ("WhatsApp इसी number पर ठीक रहेगा?", set()),
    ("MOQ एक हज़ार pieces per design है।", set()), ("माफ़ कीजिए, आवाज़ साफ़ नहीं आई, एक बार फिर बोलेंगे?", set()),
])
def test_what_her_question_is_about(question, topics):
    assert topics_asked(question) == topics


def test_the_teams_own_list_is_recognised():
    assert [keys for _, keys in questions_for(CFG)] == [
        ("product",), ("company",), ("design", "design_when"), ("type",), ("pieces",), ("packaging_now", "supplier"),
        ("designs",), ("size",), ("date",)]
    own = {**CFG, "qualification_questions": ["आपका budget कितना है?", "Packaging कब तक चाहिए?"]}
    assert [keys for _, keys in questions_for(own)] == [("q1",), ("date",)]
    assert spoken_question("q1", own, False) == "आपका budget कितना है?"
    for key, topic in memory.TOPICS.items():  # what code asks in its place is recognised as that question itself
        assert key in topics_asked(topic.hindi) and key in topics_asked(topic.english), key
        assert key in topics_asked(spoken_question(key, CFG, False)), key
    # the team's own words, without their notes; a follow-up inside a question has words of its own
    assert spoken_question("product", CFG, False) == "आप किस product के लिए packaging ढूंढ रहे हैं?"
    assert spoken_question("design", CFG, False) == "क्या आपका design ready है?"
    assert spoken_question("design_when", CFG, False) == "आपका design कब तक ready हो जाएगा?"
    assert spoken_question("date", CFG, False) == "Packaging कब तक चाहिए?"


# ---------------------------------------------------------------- the notes: only what the call proves
def _notes(history: list[dict], **said) -> Memory:
    none = {"status": "none", "line": 0, "value": ""}
    answer = {key: none for key in memory._topic_meanings(CFG)}
    answer |= {key: {"status": s, "line": line, "value": value} for key, (s, line, value) in said.items()}
    notes = parse(json.dumps(answer, ensure_ascii=False), history, CFG, kind=answer_kind)
    assert notes is not None
    return notes


def test_proved_answers_are_kept():
    call = _call("H: आपका product क्या है?", "C: Coffee beans की product है।", "H: आपका design ready है?",
                 "C: नहीं अभी ready नहीं है।", "H: Packaging कब तक चाहिए?", "C: 10 दिन में मुझे pouches चाहिए।",
                 "H: आपकी company का नाम जान सकती हूँ?", "C: Brew Brothers", "H: Pouch का size पता है आपको?", "C: अभी पता नहीं है")
    notes = _notes(call, product=("told", 1, "Coffee beans"), design=("told", 2, "not ready"), date=("told", 3, "10 दिन में"),
                   company=("told", 4, "Brew Brothers"), size=("unsure", 5, ""))
    assert notes.topics == {
        "product": Known("told", "Coffee beans", 1), "design": Known("told", "not ready", 2),
        "date": Known("told", "10 दिन में", 3), "company": Known("told", "told", 4), "size": Known("unsure", "", 5)}
    assert notes.upto == 5 and "Brew" not in str(notes.topics)  # what she is shown never has the name
    assert notes.names == {"Brew Brothers"}  # held during the call, only to keep it out of her reply (without_name)


def test_what_the_line_does_not_show_is_dropped():
    call = _call("H: जी, MOQ एक हज़ार है।", "C: Okay. और मुझे 2030 चाहिए तो क्या rate रहेगा?",
                 "H: कब call करूँ आपको?", "C: 10 AM tomorrow", "H: Packaging कब तक चाहिए?", "C: हाँ। हाँ।",
                 "H: आपका product क्या है?", "C: मतलब समझ नहीं आया क्या बोल रहे हैं अभी।", "H: आपकी company का नाम?", "C: हाँ।",
                 "H: जी, sample kit free है।", "C: हाँ।")
    wrong = dict(date=("told", 1, "2030"), designs=("unsure", 1, ""), size=("told", 1, "2030"), pieces=("told", 4, "minimum quantity"),
                 product=("told", 4, "product"), company=("told", 5, "हाँ"), packaging_now=("told", 6, "yes"))
    assert _notes(call, **wrong).topics == {}
    assert _notes(call, date=("told", 2, "tomorrow")).topics == {}       # when we should call is not when they need pouches
    assert _notes(call, date=("unsure", 3, "")).topics == {}             # a "हाँ" doesn't say they haven't decided
    assert _notes(call, product=("told", 99, "coffee")).topics == {}     # a line that doesn't exist
    assert _notes(call, extras=("told", 1, "foil")).topics == {}         # they never said it
    assert _notes(call, pieces=("told", 1, "2030")).topics == {"pieces": Known("told", "2030", 1)}


def test_add_ons_and_their_situation_are_remembered():
    call = _call("H: जी, बताइए।", "C: उसमें मुझे foil चाहिए", "H: जी।", "C: मेरा launching है ना")
    notes = _notes(call, extras=("told", 1, "foil चाहिए"), situation=("told", 2, "मेरा launching है"))
    note = memory_note(plan(CFG, call, "ठीक है", notes, kind=answer_kind), CFG, False)
    assert "foil चाहिए" in note and "launching" in note


@pytest.mark.parametrize("content", ["", "not json", "[]", "null", '{"product": 5}', '{"product": {"status": "told"}}'])
def test_a_broken_answer_changes_nothing(content):
    notes = parse(content, _call("C: coffee"), CFG, kind=answer_kind)
    assert notes is None or notes.topics == {}


def test_a_proved_answer_stays_until_a_later_line_changes_it():
    first = Memory({"design": Known("told", "ready", 11), "date": Known("told", "10 दिन में", 21)}, 21)
    assert merge(first, Memory({}, 25)).topics == first.topics                          # the next reading missed them
    assert merge(first, Memory({"design": Known("unsure", "", 4)}, 25)).topics["design"].value == "ready"  # an older line
    later = merge(first, Memory({"design": Known("told", "not ready", 19)}, 25))
    assert later.topics["design"] == Known("told", "not ready", 19, since=11) and later.upto == 25
    assert merge(Memory({"size": Known("unsure", "", 5)}, 5), Memory({"size": Known("told", "250 gram", 5)}, 6)
                 ).topics["size"].value == "250 gram"


def test_a_failed_request_is_no_notes(monkeypatch, real_notes_read):
    from app.services import llm

    class Broken:
        class chat:  # noqa: N801
            class completions:  # noqa: N801
                @staticmethod
                async def create(**kw):
                    raise RuntimeError("no answer")

    monkeypatch.setattr(llm, "client", lambda: Broken)
    assert asyncio.run(real_notes_read(_call("C: coffee"), CFG, kind=answer_kind)) is None


def test_the_request_numbers_their_lines_and_covers_every_topic():
    request = memory.build_request(_call("H: नमस्ते", "C: हाँ जी", "H: आपका product?", "C: chips"), CFG)
    assert "Customer 1: हाँ जी" in request["messages"][1]["content"] and "Customer 2: chips" in request["messages"][1]["content"]
    schema = request["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == set(schema["properties"]) == {*memory.TOPICS, *memory.ALSO}
    own = {**CFG, "qualification_questions": ["आपका budget कितना है?"]}
    assert "आपका budget कितना है?" in memory.build_request([], own)["messages"][0]["content"]


# ---------------------------------------------------------------- the plan
def test_the_next_question_follows_the_teams_order():
    p = call_plan([], "हाँ बोलिए", CFG)
    assert p.next == "product" and p.later[0] == "company" and not p.settled
    call = _call("H: आपका product क्या है?", "C: coffee beans")
    assert call_plan(call[:1], "coffee beans", CFG).next == "company"  # they have just answered it
    p = call_plan(_call("H: आपका product क्या है?", "C: coffee beans", "H: आपकी company का नाम?"), "Brew Brothers", CFG)
    assert p.next == "design" and p.settled["company"] == "told" and "Brew" not in str(p)


def test_a_suggested_type_they_did_not_turn_down_is_settled():
    call = _call("H: आपका product क्या है?", "C: Coffee beans",
                 "H: अच्छा जी, coffee beans के लिए quad seal bag best रहता है freshness के लिए। आपकी company का नाम जान सकती हूँ?")
    p = call_plan(call, "Okay.", CFG)
    assert p.settled["type"].startswith("quad seal (you suggested it")
    assert one_question("अभी pouch type decide है या हमारी team suggest करे?", p, CFG, english=False, may_ask=True,
                        spoken=[])[1] == {"type"}
    refused = call_plan(call, "quad seal नहीं चाहिए", CFG)
    assert "type" not in refused.settled and types_refused("quad seal नहीं चाहिए") == {"quad seal"}
    assert order_so_far(call, "quad seal नहीं चाहिए").types == frozenset()
    later = [*call, *_call("C: quad seal नहीं चाहिए", "H: जी।")]  # still turned down two replies later
    assert order_so_far(later, "2000 pieces चाहिए").types == frozenset() and "type" not in call_plan(later, "ठीक है", CFG).settled
    several = _call("H: snacks के लिए standup pouch या center seal pouch अच्छा रहेगा।")
    assert "type" not in call_plan(several, "हाँ", CFG).settled  # she named two: nothing is agreed yet


def test_quantity_and_type_from_the_order_code_are_settled():
    call = _call("H: अभी कितने pieces चाहिए?", "C: हाँ 2000 minimum चाहिए मुझे।", "H: जी।")
    p = call_plan(call, "मुझे quad seal pouch चाहिए।", CFG)
    assert p.settled["pieces"] == "2,000" and p.settled["type"] == "quad seal"


def test_words_that_are_no_answer_settle_nothing():
    ask = _call("H: आपका product क्या है?")
    for line in ("Hello?", "मतलब समझ नहीं आया क्या बोल रहे हैं अभी।", "फिर से बोलिए", "आपका MOQ कितना है?", "हाँ", "Okay"):
        assert "product" not in call_plan([*ask, *_call(f"C: {line}", "H: जी।")], "ठीक है", CFG).settled, line
    assert call_plan(_call("H: आपका design ready है?", "C: हाँ", "H: जी।"), "ठीक है", CFG).settled["design"] == 'they said "हाँ"'


def test_a_reply_about_something_else_leaves_the_question_open():
    off = _call("H: आपकी company का नाम?", "C: हमें 20 दिन में चाहिए", "H: जी।", "C: ठीक है")
    assert "company" in plan(CFG, off, "ठीक है", EMPTY, kind=answer_kind).settled        # the notes don't reach it yet
    assert "company" not in plan(CFG, off, "ठीक है", Memory({}, 2), kind=answer_kind).settled  # they do, and see no answer
    vague = _call("H: आपकी design ready है?", "C: वो तो देखते हैं", "H: जी।", "C: ठीक है")  # an answer, if a vague one
    assert "design" in plan(CFG, vague, "ठीक है", Memory({}, 2), kind=answer_kind).settled


def test_what_only_the_notes_call_told_is_never_brought_up_by_code():
    """The notes say it was told, no line proves it: asking could be a repeat, so code doesn't bring it up (she may ask
    it once herself). A newer reading that no longer says so opens it again."""
    call = _call("H: बताइए?", "C: वही वाला कर दीजिए", "H: जी।")
    answer = json.dumps({"size": {"status": "told", "line": 1, "value": "वही वाला"},
                         "date": {"status": "unsure", "line": 1, "value": ""}})
    notes = parse(answer, call, CFG, kind=answer_kind)
    assert notes.likely == {"size"} and "size" in notes.claimed and not notes.topics
    p = plan(CFG, call, "ठीक है", notes, kind=answer_kind)
    assert "size" not in (p.next, *p.later) and "size" not in p.settled and "date" in p.later  # "unsure" is no claim
    assert merge(notes, Memory({}, 1)).likely == frozenset()
    assert merge(Memory({}, 1), notes._replace(topics={"size": Known("told", "", 1)})).likely == frozenset()


@pytest.mark.parametrize("said, value", [
    ("चालीस हजार दोनों मिलाके, मैंने पहले भी बोला था", "चालीस हजार"), ("साढ़े बारह हजार चाहिए, तीनों designs मिलाके", "साढ़े बारह हजार"),
    ("डेढ़ लाख pieces चाहिए", "डेढ़ लाख"), ("twenty thousand in all", "twenty thousand"), ("5 piece ही कर दो", "5 piece")])
def test_a_spoken_quantity_proves_the_notes(said, value):
    answer = json.dumps({"pieces": {"status": "told", "line": 1, "value": value}})
    assert parse(answer, _call("H: बताइए?", f"C: {said}"), CFG, kind=answer_kind).topics["pieces"].value == value


@pytest.mark.parametrize("said, value", [
    ("हर महीने 5000 pouches लगते हैं", "5000 pouches"), ("ढाई सौ gram का pouch", "ढाई सौ gram"), ("दस दिन में चाहिए", "दस")])
def test_other_numbers_are_no_quantity(said, value):
    answer = json.dumps({"pieces": {"status": "told", "line": 1, "value": value}})
    assert "pieces" not in parse(answer, _call("H: बताइए?", f"C: {said}"), CFG, kind=answer_kind).topics


def test_a_plain_yes_is_no_company_name():
    answer = json.dumps({"company": {"status": "told", "line": 1, "value": "हाँ"}})
    assert "company" not in parse(answer, _call("H: design ready है?", "C: हाँ"), CFG, kind=answer_kind).topics


@pytest.mark.parametrize("said", [
    "मैं Chaudhary Beej Bhandar Hisar से बोल रहा हूँ, pouch चाहिए", "Aamrai Foods, Ratnagiri से हूँ मैं", "Rathore नमकीन, Ratlam बोल रहा हूँ.",
    "I am Meera from Malnad Mornings", "हमारी company है Gupta Sattu Bhandar, Patna में", "मेरी company का नाम है Growwix AI"])
def test_a_customer_who_says_who_they_are_is_not_asked_for_the_name(said):
    p = call_plan(_call("H: आपका product क्या है?", "C: coffee", "H: जी।"), said, CFG)
    assert memory.introduces(said) and p.next == "design" and "company" not in p.later
    assert company_name_note(said, "", asked=True) == COMPANY_NAME_NOTE  # her reply must not say it back either


@pytest.mark.parametrize("said", [
    "हाँ हाँ मैं बोल रहा हूँ tomorrow", "हिंदी बोल रही हूँ", "मैं ये बोल रहा हूँ कि मैं contact कर सकता हूँ", "pouch की बात कर रहा हूँ मैं",
    "आपका call था कौन बोल रहे हैं?", "हाँ जी, बोलिये, सुन रहा हूँ.", "From your library.", "मैं सुबह से हूँ दुकान पे"])
def test_other_lines_introduce_nobody(said):
    assert not memory.introduces(said)


@pytest.mark.parametrize("said", [
    "हम chai patti बेचते हैं, Agrawal Tea House, Siliguri से।", "Yadav Home Care।", "हमारे Gupta Beej Bhandar में मिलता है",
    "मैं भावना गृह उद्योग से", "Shree Ganesh Traders, Surat"])
def test_a_business_named_in_passing_counts_for_the_rest_of_the_call(said):
    """The notes' AI missed "Agrawal Tea House" in one call, and she asked for the company name two replies later."""
    later = _call("H: आपका product क्या है?", f"C: {said}", "H: design ready है?", "C: अभी नहीं", "H: जी।")
    p = call_plan(later, "ठीक है", CFG)
    assert "company" in p.settled and "company" not in (p.next, *p.later)
    assert company_name_note(said, "", asked=True) == COMPANY_NAME_NOTE


@pytest.mark.parametrize("said", [
    "राम राम Rathore Namkeen, Ratlam बोल रहा हूँ। बताइए क्या बात है?", "Rathore नमकीन, Ratlam बोल रहा हूँ.",
    "Om Foods से बात कर रहा हूँ", "Aamrai Kokan Foods, Ratnagiri से हूँ मैं"])
def test_a_shop_that_picks_up_with_its_name_counts_for_the_rest_of_the_call(said):
    """(the notes' AI took "Namkeen" for the product only, and she asked for the company name twice)"""
    later = _call("H: दो minute बात हो सकती है?", f"C: {said}", "H: आपका product क्या है?", "C: सेव", "H: जी।")
    p = call_plan(later, "ठीक है", CFG)
    assert "company" in p.settled and "company" not in (p.next, *p.later)


@pytest.mark.parametrize("said", [
    "मैं Rohit Agarwal बोल रहा हूँ", "मैं Surat से बोल रहा हूँ", "मैं Gujarat के Surat से बोल रहा हूँ", "हाँ जी बोल रहा हूँ"])
def test_a_person_or_a_place_is_no_company(said):
    later = _call("H: दो minute बात हो सकती है?", f"C: {said}", "H: आपका product क्या है?", "C: सेव", "H: जी।")
    assert "company" in (call_plan(later, "ठीक है", CFG).next, *call_plan(later, "ठीक है", CFG).later)


def test_our_company_x_is_said():
    assert memory.introduces("हमारी company Qureshi Dry Fruits, Hyderabad है।")
    for said in ("हमारी company को pouch चाहिए", "हमारी company में दस लोग हैं", "हमारी company छोटी है"):
        assert not memory.introduces(said), said


@pytest.mark.parametrize("said, size", [
    ("बीस gram, पाँच रुपये वाला packet", True), ("पचास ग्राम", True), ("तीन gram का sachet", True), ("साढ़े सात सौ gram", True),
    ("बीस दिन", False), ("पाँच हज़ार pieces", False)])
def test_every_size_is_read(said, size):
    """Only एक / दो / सौ / ढाई were known: "बीस gram" proved nothing, and the size was asked again."""
    answer = json.dumps({"size": {"status": "told", "line": 1, "value": said}})
    assert ("size" in parse(answer, _call("H: बताइए?", f"C: {said}"), CFG, kind=answer_kind).topics) is size


def test_the_size_asked_in_other_words():
    for said in ("क्या pouch का size confirm है आपके पास?", "क्या pouch का size या capacity आप बता सकते हैं?"):
        assert topics_asked(said) == {"size"}, said
    assert not topics_asked("exact size हमारे expert बताएँगे।")


def test_an_answer_to_their_question_never_turns_into_the_next_question(monkeypatch):
    """They asked for the minimum; she wrote a settled question after it: it is left out, and no other takes its place."""
    async def scenario():
        llm = ScriptedLLM(["जी, coffee के लिए quad seal pouch अच्छा रहेगा।", "हमारा MOQ एक हज़ार pieces per design है। आपका product क्या है?"])
        s, t = await _session("+919480775002", llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        for i, said in enumerate(("coffee beans के लिए pouch चाहिए", "आपका minimum कितना है?"), 1):
            await FakeSTT.instances[-1].say(said)
            await _wait(lambda: len(llm.calls) >= i and s.state == "listening")
        run.cancel()
        return s, t

    s, t = asyncio.run(scenario())
    assert _agent_lines(t)[-1] == "हमारा MOQ एक हज़ार pieces per design है।"
    assert [e["kind"] for e in s.guard_events] == ["asked_again"]


def test_a_wrong_number_is_put_right_before_she_says_it(monkeypatch):
    async def scenario():
        llm = ScriptedLLM(["जी, पाँच हज़ार pieces, समझ गई।", "जी, आपके 500 pieces के लिए हमारी team आज call करेगी।"])
        s, t = await _session("+919480775001", llm, monkeypatch, qualification_questions=[])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        for i, said in enumerate(("मुझे पाँच हज़ार pieces चाहिए", "एक pouch में पाँच सौ ml आएगा"), 1):
            await FakeSTT.instances[-1].say(said)
            await _wait(lambda: len(llm.calls) >= i and s.state == "listening")
        run.cancel()
        return s, t

    s, t = asyncio.run(scenario())
    assert _agent_lines(t)[-1] == "जी, आपके पाँच हज़ार pieces के लिए हमारी team आज call करेगी।"
    assert [e["kind"] for e in s.guard_events] == ["wrong_number"]


@pytest.mark.parametrize("said", [
    "हमें Om Foods जैसा pouch चाहिए", "Om Foods से लेते हैं", "Shree Traders, Surat से ही लेते हैं", "dry fruits के लिए pouch",
    "Sample kit चाहिए", "हमारा उद्योग छोटा है", "Surat के Dineshbhai से आता है"])
def test_other_names_are_not_their_business(said):
    assert not memory.introduces(said)


@pytest.mark.parametrize("said, topic", [
    ("दोनों के CorelDRAW फाइल ready हैं, बताओ कौन सा नंबर दूं?", "design"), ("design final हो गया है कल ही", "design"),
    ("अभी design नहीं बना है", "design"), ("उसमें ढाई सौ gram आएगा", "size"), ("दस January तक चाहिए", "date"),
    ("दो designs हैं हमारे", "designs"), ("अभी Surat से लेते हैं packet", "packaging_now"), ("हम आचार बनाते हैं", "product"),
    ("chips के लिए कौन सा pouch अच्छा रहेगा?", "product"), ("plastic की डब्बी में भर के देते हैं", "packaging_now")])
def test_what_a_line_says_is_not_asked_in_the_same_reply(said, topic):
    """"आपने बताया कि design ready हैं। आपका design ready है?", one sentence after the other."""
    p = plan(CFG, [], said, EMPTY, kind=answer_kind)
    assert topic not in (p.next, *p.later)
    assert one_question(memory.TOPICS[topic].hindi, p, CFG, english=False, may_ask=True, spoken=[])[1]


def test_it_counts_until_the_notes_have_read_that_line():
    call = _call("H: बताइए?", "C: coffee beans के लिए pouch चाहिए", "H: जी।", "C: ठीक है", "H: जी।")
    assert "product" in plan(CFG, call, "MOQ क्या है?", EMPTY, kind=answer_kind).settled  # no notes at all
    read_it = Memory({}, 2)  # they have read both lines and found no product: their word counts
    assert "product" not in plan(CFG, call, "MOQ क्या है?", read_it, kind=answer_kind).settled
    unclear = _call("H: बताइए?", "C: Hello? Hello?", "H: जी।")
    assert "product" not in plan(CFG, unclear, "जी", EMPTY, kind=answer_kind).settled


@pytest.mark.parametrize("said, topic", [
    ("design भी आप बनाते हो क्या?", "design"), ("मेरे लिए pouch चाहिए", "product"), ("launch के लिए pouch चाहिए", "product"),
    ("कल call करना", "date"), ("rate क्या है?", "size"), ("हाँ जी बताइए", "design")])
def test_a_line_that_only_mentions_a_topic_leaves_it_open(said, topic):
    assert topic not in plan(CFG, [], said, EMPTY, kind=answer_kind).settled


def test_a_supplier_they_name_on_their_own_is_not_said_back():
    from app.services.prompts import SUPPLIER_NAME_NOTE, TOLD_YOU_NOTE
    said = "वो तो बताया न बेन, Maruti Polypack, Rajkot से ही अभी packaging ले रही हूँ।"
    assert supplier_name_note(said, "जी, समझ गई।") == SUPPLIER_NAME_NOTE == supplier_name_note(said, "जी।", asked=True)
    assert supplier_name_note("local market से लेते हैं", "जी।") is None and supplier_name_note("हम Siliguri से हैं", "जी।") is None
    assert "never a company, brand or supplier name" in " ".join(TOLD_YOU_NOTE.split())


def test_she_knows_the_everyday_words():
    """"pouch में चेन लगवा सकते हैं?" got "normal pouches can't have a chain"."""
    from app.services.prompts import static_system_prompt
    prompt = static_system_prompt(dict(DEFAULT_AGENT_SETTINGS), "outbound", None)
    assert '"चेन" or "chain" = a zipper' in prompt and '"टोंटी / ढक्कन / nozzle / cap वाला" = spout pouch' in prompt


def test_a_company_name_in_a_line_that_also_asks_is_not_said_back():
    asked = "क्या मैं आपकी कंपनी का नाम जान सकती हूँ?"
    assert company_name_note("Gupta Sattu Bhandar, ठीक है बेटा?", asked, asked=True) == COMPANY_NAME_NOTE
    assert company_name_note("आपकी company का नाम क्या है?", "जी, बताइए।", asked=True) is None         # ours, not theirs
    assert company_name_note("कहाँ पर है?", "हमारी company का नाम Pouch Wale है।", asked=True) is None  # she told ours


@pytest.mark.parametrize("said", [
    "हाँ, plain pouch पे sticker लगाते हैं, market से ले आते हैं, कोई company नहीं", "कोई एक company नहीं, Burrabazar से मंगवाते हैं", "लोकल",
    "किसी company से नहीं लेते", "No fixed supplier, we buy from different online sellers."])
def test_no_company_in_particular_is_an_answer(said):
    ask = "क्या आप अभी कोई packaging use कर रहे हैं?"
    assert supplier_name_note(said, ask) == NO_PACKAGING_NOTE
    assert supplier_name_note(said, "आप अभी किस company की packaging use कर रहे हैं?") == NO_PACKAGING_NOTE
    notes = Memory({"packaging_now": Known("told", "yes", 1)}, 1)
    p = plan(CFG, _call(f"H: {ask}", f"C: {said}", "H: जी।"), "ठीक है", notes, kind=answer_kind)
    assert "supplier" in p.settled and "supplier" not in (p.next, *p.later)


def test_whose_packaging_they_use_also_answers_whether_they_use_any():
    """("Maruti Polypack से लेते हैं", then "क्या आप अभी कोई packaging use कर रहे हैं?")"""
    p = plan(CFG, _call("H: जी।", "C: अभी Maruti Polypack से लेते हैं", "H: जी।"), "ठीक है",
             Memory({"supplier": Known("told", "told", 1)}, 1), kind=answer_kind)
    assert "packaging_now" in p.settled
    assert one_question("क्या आप अभी कोई packaging use कर रहे हैं?", p, CFG, english=False, may_ask=True, spoken=[])[1]


def test_a_statement_about_our_expert_is_no_question():
    """("और exact rate हमारे expert आपकी quantity देखकर ही बताएंगे।" was cut, and the reply ended in the middle.)"""
    for said in ("और exact rate हमारे expert आपकी quantity देखकर ही बताएंगे।", "हमारे expert pouch का size आपको बताएँगे।"):
        assert not topics_asked(said)
    assert topics_asked("आप अपने product के बारे में बताइए।") == {"product"}
    for asks in ("क्या अभी आप packaging के लिए कोई और company use कर रहे हैं?", "Are you using any other supplier now?"):
        assert topics_asked(asks) == {"packaging_now"}, asks


def test_at_most_two_times_or_three_when_she_could_not_hear():
    call = _call("H: अभी आपको कितने pieces चाहिए?", "C: हाँ", "H: आपको कितने pieces चाहिए?", "C: जी")
    p = call_plan(call, "हम्म", CFG)
    ask = dict(english=False, may_ask=True, spoken=[])
    assert p.capped == {"pieces": 2} and one_question("अच्छा जी, आपकी quantity कितनी होगी?", p, CFG, **ask)[1] == {"pieces"}
    again = "माफ़ कीजिए, आवाज़ साफ़ नहीं आई, quantity फिर से बताएँगे?"
    assert one_question(again, p, CFG, **ask) == (again, frozenset())
    third = call_plan([*call, *_call("C: हम्म", "H: आपकी quantity कितनी है?")], "हाँ", CFG)
    assert one_question(again, third, CFG, **ask)[1] == {"pieces"}
    product = _call("H: आपका product क्या है?", "C: हाँ", "H: किस product के लिए packaging चाहिए?", "C: जी")
    assert one_question("आपका product क्या है?", call_plan(product, "हाँ", CFG), CFG, **ask)[1] == frozenset()


def test_they_can_bring_a_topic_up_again():
    call = _call("H: कितने pieces चाहिए?", "C: 2000 pieces चाहिए", "H: size पता है?", "C: 250 gram का", "H: जी।")
    assert {"pieces", "size"} <= set(call_plan(call, "ठीक है", CFG).settled)
    assert "pieces" not in call_plan(call, "quantity बढ़ानी है", CFG).settled
    assert call_plan(call, "quantity बढ़ानी है", CFG).next == "product"  # she may ask about it; code doesn't bring it up
    # call 98: "product की shelf life भी बढ़ा सके" is about shelf life, not a new product
    dry = _call("H: आपका product क्या है?", "C: dry fruits", "H: जी।")
    p = call_plan(dry, "हमारे product की shelf life भी बढ़ा सके ऐसा कुछ", CFG)
    assert "product" in p.settled and p.next == "company"


def test_follow_up_questions_wait_for_their_answer():
    ready = Memory({"design": Known("told", "ready", 1), "packaging_now": Known("told", "no", 1)}, 1)
    p = plan(CFG, _call("C: हाँ"), "ठीक है", ready, kind=answer_kind)
    assert "design_when" in p.settled and "supplier" in p.settled
    not_ready = Memory({"design": Known("told", "not ready", 1), "packaging_now": Known("told", "yes", 1)}, 1)
    p = plan(CFG, _call("C: हाँ"), "ठीक है", not_ready, kind=answer_kind)
    assert "design_when" in (p.next, *p.later) and "supplier" in (p.next, *p.later)
    p = plan(CFG, [], "हाँ", EMPTY, kind=answer_kind)
    assert "design_when" not in (p.next, *p.later) and "supplier" not in (p.next, *p.later)


def test_two_questions_in_a_row_their_words_answer_the_second():
    call = _call("H: आपकी company का नाम जान सकती हूँ?", "H: अभी कितने pieces चाहिए?", "C: अभी कुछ decide नहीं।")
    assert exchanges(call)[0].asked == {"pieces"}
    call = _call("H: आपका product क्या है?", "C: हाँ", "C: coffee beans")
    assert [ex.asked for ex in exchanges(call)] == [{"product"}, {"product"}]


# ---------------------------------------------------------------- her notes for the turn
def test_the_note_says_what_is_settled_and_what_comes_next():
    assert memory_note(call_plan([], "हाँ", CFG), CFG, False) is None
    call = _call("H: आपका product क्या है?", "C: coffee beans", "H: आपकी company का नाम?", "C: Brew Brothers", "H: जी।")
    note = memory_note(call_plan(call, "2000 pieces चाहिए", CFG), CFG, False)
    assert 'their product: they said "coffee beans"' in note and "how many pieces they need now: 2,000" in note
    assert "their company or brand name" not in note and "Brew" not in note  # (she confirmed the name it stood for)
    assert "ask ONLY the first of these" in note and "क्या आपका design ready है?" in note
    assert "Is your design ready?" in memory_note(call_plan(call, "2000 pieces चाहिए", CFG), CFG, True)
    done = {**CFG, "qualification_questions": ["आपका product क्या है?"]}
    assert "ask none of them again" in memory_note(call_plan(call, "ठीक है", done), done, False)


# ---------------------------------------------------------------- the last check
def _plan(settled: dict[str, str], nxt: str | None = "date", capped: dict[str, int] | None = None) -> memory.Plan:
    return memory.Plan(settled, capped or {}, nxt, ())


def test_a_settled_question_becomes_the_next_one():
    p = _plan({"pieces": "2,000", "type": "quad seal"})
    ask = dict(english=False, may_ask=True, spoken=[])
    assert one_question("अच्छा जी, आपकी quantity कितनी होगी?", p, CFG, **ask) == (
        "अच्छा जी, Packaging कब तक चाहिए?", {"pieces"})
    assert one_question("3 side seal pouch के लिए आपकी quantity कितनी होगी?", p, CFG, **ask)[0] == "Packaging कब तक चाहिए?"
    assert one_question("How many pieces do you need?", p, CFG, english=True, may_ask=True, spoken=[])[0] == (
        "By when do you need the packaging?")
    for fine in ("Packaging कब तक चाहिए?", "तो 2000 pieces, सही है?", "जी, MOQ एक हज़ार pieces है।", "और कुछ जानना है आपको?",
                 "आपकी quantity कितनी है, और packaging कब तक चाहिए?"):  # (one of the two is still open)
        assert one_question(fine, p, CFG, **ask) == (fine, frozenset()), fine


def test_no_question_takes_its_place_when_none_should_be_asked():
    p = _plan({"pieces": "2,000"})
    q = "अच्छा जी, आपकी quantity कितनी होगी?"
    assert one_question(q, p, CFG, english=False, may_ask=False, spoken=[])[0] == "अच्छा जी।"  # they asked us something
    assert one_question(q, p, CFG, english=False, may_ask=True, spoken=["आपने quad seal कहा?"])[0] == "अच्छा जी।"
    assert one_question(q, _plan({"pieces": "2,000"}, None), CFG, english=False, may_ask=True, spoken=[])[0] == "अच्छा जी।"
    assert one_question("आपकी quantity कितनी होगी?", p, CFG, english=False, may_ask=False, spoken=[])[0] == ""
    follow = "सिर्फ dry fruits ही हैं या कुछ और भी?"
    assert one_question(follow, p, CFG, english=False, may_ask=True, spoken=["Packaging कब तक चाहिए?"], replaced=True)[0] == ""
    assert one_question(q, None, CFG, english=False, may_ask=True, spoken=[]) == (q, frozenset())


def test_she_never_asks_for_a_monthly_volume():
    ask = dict(english=False, may_ask=True, spoken=[])
    assert one_question("जी, हर महीने लगभग कितने pouches लगते हैं?", _plan({}), CFG, **ask)[0] == "जी, अभी आपको कितने pieces चाहिए?"
    assert one_question("लगभग कितनी quantity चाहिए, per order या per month?", _plan({"pieces": "2,000"}), CFG, **ask)[0] == (
        "Packaging कब तक चाहिए?")


# ---------------------------------------------------------------- on a live call
def test_call_99_she_does_not_ask_for_the_type_or_the_quantity_again(monkeypatch):
    async def scenario():
        llm = ScriptedLLM([
            "अच्छा जी, coffee beans के लिए quad seal bag best रहता है। अभी आपको कितने pieces चाहिए?",
            "जी, दो हज़ार pieces, समझ गई। अभी pouch type decide है या हमारी team suggest करे?",
            "ठीक है जी, आपकी quantity कितनी होगी?",
        ])
        s, t = await _session("+919480007101", llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        for i, said in enumerate(("Coffee beans के लिए pouch चाहिए।", "हाँ 2000 minimum चाहिए मुझे।", "मुझे cord seal pouch चाहिए।"), 1):
            await stt.say(said)
            await _wait(lambda: len(llm.calls) == i and s.state == "listening")
        await asyncio.sleep(0.1)
        run.cancel()
        return s, llm, _agent_lines(t)[1:]

    s, llm, said = asyncio.run(scenario())
    assert "कितने pieces" in said[0]                                        # asked once
    assert "type" not in said[1] and said[1].startswith("जी, दो हज़ार pieces, समझ गई।") and said[1].endswith("?")
    assert "quantity" not in said[2] and said[2].endswith("?") and said[2] != said[1]
    assert [e["kind"] for e in s.guard_events] == ["asked_again", "asked_again"]
    note = next(m["content"] for m in llm.calls[2] if m["content"].startswith("YOUR NOTES OF THIS CALL"))
    assert "the pouch type: quad seal" in note and "how many pieces they need now: 2,000" in note
    # what she really said is what the conversation remembers
    assert [m["content"] for m in s.history if m["role"] == "assistant"][1:] == said


def test_the_notes_are_kept_in_the_background_and_used_from_the_next_reply(monkeypatch):
    seen: list[int] = []

    async def read(history, cfg, *, kind):
        seen.append(len(history))
        await asyncio.sleep(0.05)
        return Memory({"size": Known("told", "250 gram", 1)}, sum(m["role"] == "user" for m in history))

    monkeypatch.setattr(memory, "read", read)

    async def scenario():
        llm = ScriptedLLM(["जी, ठीक है।", "जी, pouch का size पता है आपको?"])
        s, t = await _session("+919480007102", llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.say("एक packet में ढाई सौ ग्राम मसाला आएगा।")
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")
        await _wait(lambda: s._newer_notes is not None)
        assert s.notes == EMPTY  # not in the middle of anything
        await stt.say("Hello?")                         # nothing to note: no new reading
        await _wait(lambda: s.quick_replies == 1 and s.state == "listening")
        await stt.say("मसाले के लिए standup pouch चाहिए।")
        await _wait(lambda: len(llm.calls) == 2 and s.state == "listening")
        await asyncio.sleep(0.15)
        run.cancel()
        return s, llm, _agent_lines(t)

    s, llm, said = asyncio.run(scenario())
    assert len(seen) == 2 and s.notes.topics["size"].value == "250 gram"
    assert any("the pouch size: 250 gram" in m["content"] for m in llm.calls[1])
    assert "size" not in said[-1]


def test_new_notes_never_spoil_a_reply_that_was_started_early(monkeypatch):
    monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)

    async def scenario():
        llm = ScriptedLLM(["जी, quad seal pouch coffee के लिए ठीक रहेगा।"], delay=0.02)
        s, _ = await _session("+919480007103", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "coffee के लिए कौन सा pouch अच्छा है"})
        await stt.on_event("speech_end", {})
        assert s._prefetch is not None
        s._newer_notes = Memory({"size": Known("told", "250 gram", 1)}, 1)  # they arrive right now
        await stt.on_event("final", {"text": "coffee के लिए कौन सा pouch अच्छा है?"})
        await _wait(lambda: s.turns == 1 and s.state == "listening")
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert s.prefetch_used == 1 and len(llm.calls) == 1 and s._newer_notes is not None


def test_a_reply_that_would_be_empty_still_says_something(monkeypatch):
    async def scenario():
        llm = ScriptedLLM(["जी।", "आपकी quantity कितनी होगी?"])
        s, t = await _session("+919480007104", llm, monkeypatch, qualification_questions=["अभी आपको कितने pieces चाहिए?"])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        for i, said in enumerate(("2000 pieces चाहिए।", "design library अच्छी लगी।"), 1):
            await stt.say(said)
            await _wait(lambda: len(llm.calls) == i and s.state == "listening")
        await asyncio.sleep(0.1)
        run.cancel()
        return _agent_lines(t)

    assert asyncio.run(scenario())[-1] == "और कुछ जानना है आपको?"
    assert "quantity" not in " ".join(FakeTTSStream.sentences)
