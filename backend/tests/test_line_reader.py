"""She takes in everything a message says before she answers it (the user, 2026-12-01): "i have run a spices brand called
Chiltur and in that i have chilli and turmeric items" names the brand, the product and two items, so probably two pouches.
Tara asked for the company name next."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from app.services import call_memory, line_reader
from app.services.call_memory import EMPTY, Known, Memory, introduces, merge, new_in, plan, shown_now
from app.services.line_reader import MAX_PRODUCTS, build_request, parse, products_said, worth_reading
from app.services.prompts import (ANSWER_THEN_WAIT_NOTE, HAND_OVER_NOTE, MOOD_NOTES, NO_CALLS_NOTE, TOLD_YOU_NOTE,
                                  UNDERSTOOD_FIRST, understood_note)
from app.services.refused import goods_listed, says_more_products
from app.services.session import CallSession, all_of_it, answer_kind, call_plan, their_products

from .fakes import FakeSTT, ScriptedLLM
from .test_call_memory import CFG
from .test_endings import _c, _h, _notes, _Said
from .test_humanize_live import REAL_PREFETCH, _agent_lines, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)

PRODUCT = _h("जी, thank you! आप किस product के लिए packaging ढूँढ रहे हैं?")
CHILTUR = "i have run a spices brand called Chiltur and in that i have chilli and turmeric items to pack"
CHILTUR_HI = "मैं Chiltur नाम का spices brand चलाता हूँ और उसमें मेरे पास मिर्ची और हल्दी दो items हैं pack करने के लिए"
SEEDS = ("नमस्ते, मैं Mahesh Chaudhary बोल रहा हूं Chaudhary Beej Bhandar Hisar से भिंडी और लोबिया के बीज के लिए ढाई सौ ग्राम का pouch "
         "चाहिए चालीस हज़ार, बताओ rate क्या है?")


# ---------------------------------------------------------------- what is worth reading first
@pytest.mark.parametrize("said, kind, product_open, worth", [
    (CHILTUR, "full", True, True), (CHILTUR, "full", False, True), (SEEDS, "full", False, True),
    ("मिर्ची और हल्दी", "full", True, True), ("chilli, turmeric", "full", True, True), ("नमकीन & wafers", "full", True, True),
    ("मिर्ची और हल्दी", "full", False, False),      # their product is known
    ("पाँच हज़ार pieces चाहिए", "full", True, False),  # short and no list
    ("हाँ", "yes", True, False), (CHILTUR, "asks", True, False), (CHILTUR, "", True, False),
    ("मुझे बस इतना पता करना था कि आप लोग", "full", False, True), ("एक दो तीन चार पाँच छह सात", "full", False, False)])
def test_which_messages_are_read_first(said, kind, product_open, worth):
    assert worth_reading(said, kind=kind, product_open=product_open) is worth


def test_the_request_is_small_and_strict():
    h = [x for n in range(6) for x in (_h(f"सवाल {n}?"), _c(f"जवाब {n}"))]
    req = build_request(h, CHILTUR, CFG)
    schema = req["response_format"]["json_schema"]
    assert schema["strict"] and req["temperature"] == 0 and req["max_tokens"] <= 300
    topics = schema["schema"]["properties"]["facts"]["items"]["properties"]["topic"]["enum"]
    assert {"product", "company", "designs", "pieces", "size", "type", "date"} <= set(topics)
    system, user = (m["content"] for m in req["messages"])
    assert "Never guess" in system and "never a date or a size" in system and "- designs:" in system
    assert user.endswith(f"Customer (the NEWEST message): {CHILTUR}")
    assert "सवाल 3?" in user and "सवाल 2?" not in user  # the last six messages only


# ---------------------------------------------------------------- what its answer proves
def _answer(facts: dict[str, str] | None = None, products: list | None = None) -> str:
    return json.dumps({"facts": [{"topic": k, "value": v} for k, v in (facts or {}).items()], "products": products or []})


def _parse(said: str, facts: dict[str, str] | None = None, products: list | None = None, before=(PRODUCT,)) -> Memory:
    got = parse(_answer(facts, products), list(before), said, CFG, kind=answer_kind)
    assert got is not None
    return got


def test_the_users_example():
    got = _parse(CHILTUR, {"product": "chilli and turmeric", "company": "Chiltur"}, ["chilli", "turmeric"])
    assert got.topics["product"] == Known("told", "chilli and turmeric", 1)
    assert got.topics["company"].status == "told" and got.items == ("chilli", "turmeric") and got.items_line == 1


def test_only_what_the_message_itself_says():
    got = _parse("मिर्ची और हल्दी के लिए चाहिए, पाँच हज़ार pieces", {
        "product": "मिर्ची और हल्दी", "pieces": "पाँच हज़ार", "size": "सौ ग्राम", "company": "Chiltur", "date": "दिवाली", "type": "standup"},
        ["मिर्ची", "हल्दी", "धनिया"], before=[PRODUCT, _c("हम Chiltur से हैं"), _h("दिवाली तक standup pouch सौ ग्राम में?")])
    assert set(got.topics) == {"product", "pieces"} and got.items == ("मिर्ची", "हल्दी")
    assert got.topics["pieces"].line == 2 and got.items_line == 2


def test_a_drug_is_never_their_product():
    got = _parse("गांजा और चाय के लिए pouch चाहिए हमें", {"product": "गांजा और चाय"}, ["गांजा", "चाय"])
    assert "product" not in got.topics and got.items == ("चाय",)


def test_which_products_are_kept():
    said = "chilli powder, chillies और turmeric powder के 5000 pouch, और biscuit भी"
    assert _parse(said, {}, ["chilli", "chilli powder", "turmeric", "biscuits", "5000", "", None, "coriander"]).items == \
        ("chilli", "turmeric", "biscuits")
    many = "jeera dhania haldi mirchi ajwain methi saunf सब बनाते हैं"
    assert len(many.split()) > MAX_PRODUCTS and _parse(many, {}, "jeera dhania haldi mirchi ajwain methi saunf".split()).items == ()
    assert _parse(CHILTUR, {}, "chilli").items == ()  # no list at all


@pytest.mark.parametrize("content", ["", "no json", "[]", "{}", '{"facts": 3}', '{"products": ["chilli"]}', None])
def test_an_answer_that_cant_be_used(content):
    assert parse(content, [PRODUCT], CHILTUR, CFG, kind=answer_kind) is None


def test_odd_entries_are_skipped():
    content = json.dumps({"facts": ["x", {"topic": "weather", "value": "hot"}, {"topic": "product"},
                                    {"topic": "product", "value": "chilli"}, {"topic": "product", "value": "turmeric"}]})
    got = parse(content, [PRODUCT], CHILTUR, CFG, kind=answer_kind)
    assert got.topics["product"].value == "chilli" and got.items == ()


# ---------------------------------------------------------------- the request itself
def _client(monkeypatch, act):
    sent = []

    async def create(**kwargs):
        sent.append(kwargs)
        return await act()

    monkeypatch.setattr("app.services.llm.client",
                        lambda: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    return sent


def _reply(content: str):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def test_one_request_and_its_failures(monkeypatch, real_message_read):
    async def good():
        return _reply(_answer({"product": "chilli and turmeric"}, ["chilli", "turmeric"]))

    async def down():
        raise RuntimeError("no internet")

    async def odd():
        return _reply("sorry")

    async def slow():
        await asyncio.sleep(5)

    sent = _client(monkeypatch, good)
    got = asyncio.run(real_message_read([PRODUCT], CHILTUR, CFG, kind=answer_kind))
    assert got.items == ("chilli", "turmeric") and len(sent) == 1
    for act in (down, odd):
        _client(monkeypatch, act)
        assert asyncio.run(real_message_read([PRODUCT], CHILTUR, CFG, kind=answer_kind)) is None
    monkeypatch.setattr(line_reader, "TIMEOUT_SEC", 0.05)
    _client(monkeypatch, slow)
    started = time.perf_counter()
    assert asyncio.run(real_message_read([PRODUCT], CHILTUR, CFG, kind=answer_kind)) is None
    assert time.perf_counter() - started < 2  # the customer doesn't wait for it


# ---------------------------------------------------------------- without the AI: the word patterns
@pytest.mark.parametrize("said, goods", [
    (CHILTUR, ("chilli", "turmeric")), (CHILTUR_HI, ("मिर्ची", "हल्दी")), ("मिर्ची, हल्दी।", ("मिर्ची", "हल्दी")),
    ("मिर्ची powder, हल्दी और धनिया के लिए", ("मिर्ची", "हल्दी", "धनिया")),
    ("हम लोग नमकीन बनाते हैं, मखाना बनाते हैं, dry fruits बनाते हैं।", ("नमकीन", "मखाना", "dry fruits")),
    ("मिर्ची, हल्दी और धनिया के लिए चाहिए। चाय और कॉफी बाद में", ("मिर्ची", "हल्दी", "धनिया")),  # (the longest list)
    # what their business sells, when they name nothing else; else the products they name
    ("मेरा मिर्ची और हल्दी का business है", ("मिर्ची", "हल्दी")), ("we run a tea and coffee brand", ("tea", "coffee")),
    ("मखाने और काजू में चाहिए", ("मखाने", "काजू")), ("मसालों में मिर्ची और हल्दी है", ("मिर्ची", "हल्दी")),
    ("masala, snacks और namkeen का business है, उसमें मिर्ची और हल्दी pack करनी है", ("मिर्ची", "हल्दी")),
    # one product, its ingredients, the kind of business, a list that goes on
    ("मिर्ची का brand है", ()), ("रागी और गुड़ की cookies बनाते हैं", ()), ("salt and pepper chips", ()),
    ("रागी और गुड़ की cookies का business है", ()), ("masala, snacks और tea का business है, chips के pouch चाहिए", ()),
    ("नमकीन, wafers वगैरह बनाते हैं", ()), ("dry fruits, milk powder etc.", ()), ("कई सारे masala और namkeen हैं", ()),
    ("मिर्ची चाहिए। फिर बाद में हल्दी देखेंगे", ())])
def test_a_plain_list_of_products(said, goods):
    assert goods_listed(said) == goods == products_said(said)


def test_too_many_to_be_sure():
    many = "chips, namkeen, tea, coffee, ghee, honey, salt"
    assert len(goods_listed(many)) == 7 > MAX_PRODUCTS and products_said(many) == ()


@pytest.mark.parametrize("said", [
    "बहुत सारे products हैं मैडम।", "कई products हैं", "और भी products हैं हमारे", "we have many more products", "कई तरह के flavours हैं",
    "और भी बहुत सारी variety है".replace("variety", "varieties"), "there are several flavours"])
def test_they_have_many_more(said):
    assert says_more_products(said)
    assert their_products(["नमकीन, मखाना और चाय बनाते हैं"]) == ("नमकीन", "मखाना", "चाय")
    assert their_products(["नमकीन, मखाना और चाय बनाते हैं", said]) == ()
    assert their_products([said, "नमकीन और चाय के लिए चाहिए"]) == ("नमकीन", "चाय")  # these, of all of them
    notes = Memory({}, 1, items=("a", "b"), items_line=1)
    assert their_products(["x"], notes) == ("a", "b") and their_products(["x", said], notes) == ()
    assert their_products([said, "x"], notes._replace(items_line=2)) == ("a", "b")


def test_a_question_about_what_we_make_names_none_of_theirs():
    assert their_products(["आप chips और namkeen के pouch बनाते हो?"]) == () and not says_more_products("एक product है")
    assert their_products([]) == () and their_products(["ठीक है"]) == ()


@pytest.mark.parametrize("said", [
    CHILTUR, CHILTUR_HI, "मसालों का brand है, brand का नाम Chiltur रखा है", "Chiltur करके हमारा मसालों का brand है",
    "we have a brand named Chiltur"])
def test_a_brand_they_name_is_never_asked_for(said):
    assert introduces(said)
    assert "company" in call_plan([PRODUCT], said, CFG).settled


# ---------------------------------------------------------------- what it settles
def test_the_users_example_without_the_ai():
    got = call_plan([PRODUCT], CHILTUR, CFG)
    assert {"product", "company", "designs"} <= set(got.settled)
    assert got.settled["product"] == 'they said "chilli, turmeric"' or "chilli" in got.settled["product"]
    assert got.settled["designs"].startswith("2, one for each product (chilli, turmeric)")
    assert got.next not in ("product", "company", "designs") and not {"product", "company", "designs"} & set(got.later)


def test_the_number_they_say_themselves_wins():
    before = [PRODUCT, _c(CHILTUR), _h("जी, दोनों के लिए अलग pouch। आपका design ready है?")]
    said = call_plan(before, "चार designs चाहिए, दोनों के दो-दो sizes हैं", CFG).settled["designs"]
    assert not said.startswith("2, one for each")
    asked = [PRODUCT, _c("नमकीन के लिए"), _h("आपको कितने अलग-अलग designs या flavours चाहिए?")]
    assert "one for each" not in call_plan(asked, "तीन flavours हैं", CFG).settled.get("designs", "")


def test_it_changes_no_rule_about_quantity():
    """Five hundred pieces for two products is five hundred, as they said it: the two designs are only understood."""
    from .test_order_and_corrections import MOQ_TEXT
    from app.services.order_size import order_so_far, per_design
    cfg = {**CFG, "kb_moq_orders": MOQ_TEXT}
    h = [PRODUCT, _c("मिर्ची और हल्दी के लिए चाहिए")]
    order = order_so_far(h, "पाँच सौ pieces चाहिए", skip=lambda s: False)
    assert tuple(order.pieces) == (500, 500) and per_design(order.source, order.pieces)[1] in (None, 1)
    assert call_plan(h, "पाँच सौ pieces चाहिए", cfg).settled["designs"].startswith("2, one for each")


def test_the_quantity_after_what_they_need():
    for said in (SEEDS, "250 gram का pouch चाहिए चालीस हज़ार", "standup pouch चाहिए मुझे 5000"):
        assert "pieces" in call_plan([PRODUCT], said, CFG).settled, said
    for said in ("250 gram का pouch चाहिए", "pouch चाहिए 2 तरह के", "500 gram का pouch", "pouch चाहिए, पिछली बार 40000 लिए थे वहाँ से",
                 "हमारी company 2000 में शुरू हुई थी", "pouch चाहिए, मेरे पाँच हज़ार customers हैं", "उनका minimum दस हज़ार है"):
        assert "pieces" not in call_plan([PRODUCT], said, CFG).settled, said


def test_the_seed_dealer_is_not_asked_for_what_he_said():
    settled = call_plan([_h("नमस्ते जी, बताइए?")], SEEDS, CFG)
    assert {"company", "pieces", "size"} <= set(settled.settled)
    assert settled.next not in ("company", "pieces", "size", "product")


def test_several_products_stay_when_they_go_on_about_one():
    two = Memory({"product": Known("told", "chilli and turmeric", 1)}, 1, items=("chilli", "turmeric"), items_line=1)
    one = Memory({}, 2, items=("turmeric",), items_line=2)
    assert merge(two, one).items == ("chilli", "turmeric") and merge(one, two).items == ("turmeric",)
    three = Memory({}, 3, items=("chilli", "turmeric", "jeera"), items_line=3)
    assert merge(two, three).items == three.items and merge(two, three).items_line == 3
    assert merge(three, Memory({}, 4)).items == three.items
    assert merge(Memory({}, 1, items=("tea",), items_line=1), one).items == ("turmeric",)


def test_a_topic_told_again_is_not_new():
    """The reading before her reply finds it in this line too; the notes keep the newest line, and since when it is known."""
    first = Memory({"size": Known("told", "ढाई सौ ग्राम", 1)}, 1)
    again = Memory({"size": Known("told", "250 gram", 3), "type": Known("told", "center seal", 3)}, 0)
    notes = merge(first, again)
    assert notes.topics["size"][:3] == ("told", "250 gram", 3) and notes.topics["size"].since == 1
    assert new_in("वही", ["a", "b"], notes, ()) == {"type"}
    assert merge(notes, Memory({"size": Known("told", "x", 5)}, 0)).topics["size"].since == 1
    unsure = merge(Memory({"size": Known("unsure", "", 1)}, 1), again)
    assert new_in("वही", ["a", "b"], unsure, ()) == {"size", "type"}


def test_what_is_new_in_a_line():
    said = "center seal pouch चाहिए, पाँच हज़ार pieces"
    assert new_in(said, [], EMPTY, ()) == {"type", "pieces"}
    assert new_in(said, ["मुझे center seal pouch चाहिए"], EMPTY, ()) == {"pieces"}
    assert new_in(said, [said], EMPTY, ()) == frozenset()
    assert new_in("मिर्ची और हल्दी", [], EMPTY, ("मिर्ची", "हल्दी")) == {"product"}
    # one thing each: what they use now and who makes it; whether the design is ready and when
    assert new_in("Design अभी ready नहीं है, designer को दिया हुआ है, दस दिन और लगेंगे.", [], EMPTY, ()) == {"design"}


# ---------------------------------------------------------------- what she is told about it
def test_the_note_names_the_products_and_never_the_company():
    note = all_of_it(CHILTUR, [PRODUCT], EMPTY, CFG, False)
    assert note and "They named 2 products (chilli, turmeric)" in note and "दोनों के लिए" in note and "Chiltur" not in note
    assert "never their company or brand name" in note and "so they can correct you" in note
    english = all_of_it(CHILTUR, [PRODUCT], EMPTY, CFG, True)
    assert "so a different pouch for each" in english and "for both" in english and "दोनों" not in english
    three = understood_note([], ("a", "b", "c"), False)
    assert "3 different designs" in three and "सभी के लिए" in three and "for all of them" in understood_note([], ("a", "b", "c"), True)
    one = understood_note(["the pouch size: 250 gram"], (), False)
    assert "(the pouch size: 250 gram)" in one and "products" not in one.split("Never ask")[0]


def test_when_there_is_no_such_note():
    for said in ("हाँ", "पाँच हज़ार pieces चाहिए", "ठीक है", "Hello?", "आप chips और namkeen के pouch बनाते हो?"):
        assert all_of_it(said, [PRODUCT], EMPTY, CFG, False) is None, said
    earlier = [PRODUCT, _c("मिर्ची और हल्दी के लिए"), _h("जी, दोनों के लिए।")]
    assert all_of_it("हल्दी और मिर्ची", earlier, EMPTY, CFG, False) is None  # the same products again
    assert all_of_it("मिर्ची, हल्दी और धनिया", earlier, EMPTY, CFG, False)


def test_the_notes_facts_of_this_line():
    notes = Memory({"size": Known("told", "सौ ग्राम", 1), "company": Known("told", "told", 1), "type": Known("told", "standup", 2)}, 2)
    assert shown_now(1, notes, CFG) == [f"{call_memory.TOPICS['size'].label}: सौ ग्राम"]
    note = all_of_it("वो वाला और ये वाला भी चाहिए हमें तो", [PRODUCT], Memory({
        "size": Known("told", "सौ ग्राम", 1), "type": Known("told", "standup", 1)}, 0), CFG, False)
    assert "सौ ग्राम" in note and "standup" in note


def test_where_the_note_goes():
    plain = _notes(CFG, [PRODUCT], CHILTUR)
    assert any("They named 2 products" in n for n in plain) and not any(UNDERSTOOD_FIRST in n for n in plain)
    asks = _notes(CFG, [PRODUCT], f"{CHILTUR}, what is your minimum order?")
    assert asks[-1].endswith(UNDERSTOOD_FIRST) and ANSWER_THEN_WAIT_NOTE in asks[-1]
    price = _notes(CFG, [PRODUCT], SEEDS)
    assert any(n.startswith(HAND_OVER_NOTE) and n.endswith(UNDERSTOOD_FIRST) for n in price)


@pytest.mark.parametrize("said, mood, no_calls", [
    (CHILTUR, None, NO_CALLS_NOTE), (CHILTUR, MOOD_NOTES["irritated"], None), (f"कितनी बार बताऊँ, {CHILTUR}", None, None),
    ("गांजा और चाय के लिए center seal pouch चाहिए, पाँच हज़ार pieces", None, None)])
def test_not_for_these(said, mood, no_calls):
    """They don't want calls, are annoyed, have told us already, or want packaging for a drug."""
    from .test_refused import BOUNDARIES
    notes = CallSession._turn_notes(_Said({**CFG, "kb_boundaries": BOUNDARIES}, [PRODUCT]), said, mood, no_calls, None)
    assert not any("They told you several things" in n or UNDERSTOOD_FIRST in n for n in notes)
    assert (TOLD_YOU_NOTE in notes) == said.startswith("कितनी बार")
    usual = CallSession._turn_notes(_Said(CFG, [PRODUCT]), CHILTUR, MOOD_NOTES["busy"], None, None)
    assert any("They told you several things" in n for n in usual)


# ---------------------------------------------------------------- whole calls
def _call(monkeypatch, phone: str, replies: list[str], lines: list[str], *, read=None, prefetch: bool = False,
          partials: list[list[str]] | None = None):
    """(the session, the AI's requests for replies, her lines, the messages that were read first, and how often the notes
    were read in the background). read: what reading a message returns."""
    seen: list[str] = []
    notes_read: list[int] = []

    async def reading(history, text, cfg, *, kind):
        seen.append(text)
        return await read(history, text) if read else None

    async def background(history, cfg, *, kind):
        notes_read.append(len(history))
        return None

    monkeypatch.setattr(line_reader, "read", reading)
    monkeypatch.setattr(call_memory, "read", background)
    if prefetch:
        monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)

    async def scenario():
        llm = ScriptedLLM(replies)
        s, t = await _session(phone, llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        for n, said in enumerate(lines, 2):
            await stt.say(said)
            await _wait(lambda: s.ending or (len(_agent_lines(t)) >= n and s.state == "listening"))
        await asyncio.sleep(0.1)
        run.cancel()
        return s, llm, t

    s, llm, t = asyncio.run(scenario())
    return s, llm.calls, _agent_lines(t)[1:], seen, notes_read


async def _chiltur(history, text):
    return parse(_answer({"product": "chilli and turmeric", "company": "Chiltur"}, ["chilli", "turmeric"]), history, text, CFG,
                 kind=answer_kind)


def test_a_whole_call(monkeypatch):
    s, calls, said, seen, notes_read = _call(monkeypatch, "+919481104001", [
        "अच्छा जी, यानी दोनों के लिए अलग-अलग pouch। क्या मैं आपकी कंपनी का नाम जान सकती हूँ?", "जी, समझ गई।", "जी।"],
        [CHILTUR, "design अभी ready नहीं है", "हाँ"], read=_chiltur)
    assert seen == [CHILTUR]                      # the short answers are never read first
    note = next(m["content"] for m in calls[0] if "They told you several things" in str(m["content"]))
    assert "They named 2 products (chilli, turmeric)" in note
    assert s.notes.items == ("chilli", "turmeric") and s.notes.topics["company"].status == "told"
    # the company name isn't asked for: her next open question comes instead
    assert "नाम" not in said[0] and said[0].startswith("अच्छा जी, यानी दोनों के लिए अलग-अलग pouch।")
    assert said[0].endswith("?") and [e["kind"] for e in s.guard_events] == ["asked_again"]
    assert notes_read and notes_read[0] >= 4      # no background reading after the message that was read first


def test_never_two_background_readings_skipped_in_a_row(monkeypatch):
    long = "हमारा काम ये है कि हम लोग बहुत समय से ये सब करते हैं भाई"
    s, calls, said, seen, notes_read = _call(monkeypatch, "+919481104002", ["जी।"] * 3, [CHILTUR, long, f"{long} ना"],
                                             read=lambda h, t: asyncio.sleep(0, result=Memory({}, 0)))
    assert len(seen) == 3 and len(notes_read) == 1


def test_no_answer_in_time_the_patterns_decide(monkeypatch):
    s, calls, said, seen, notes_read = _call(monkeypatch, "+919481104003", ["जी।"], [CHILTUR])
    assert seen == [CHILTUR] and notes_read  # (then the notes are read in the background as before)
    assert any("They named 2 products (chilli, turmeric)" in str(m["content"]) for m in calls[0])


def test_the_reading_starts_when_they_stop_talking(monkeypatch):
    """The partial and the final words are the same: one reading, and no early reply next to it."""
    started = []
    real = CallSession._start_reading
    monkeypatch.setattr(CallSession, "_start_reading", lambda self, text: started.append(text) or real(self, text))
    s, calls, said, seen, notes_read = _call(monkeypatch, "+919481104004", ["जी।"], [CHILTUR], read=_chiltur, prefetch=True)
    assert started and set(started) == {CHILTUR} and seen == [CHILTUR]
    assert len(calls) == 1 and s._reading is None and s.notes.items == ("chilli", "turmeric")


def test_other_words_in_the_end_are_read_again(monkeypatch):
    async def scenario():
        seen, gone = [], []

        async def reading(history, text, cfg, *, kind):
            seen.append(text)
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                gone.append(text)
                raise
            return Memory({}, 0, items=(text,), items_line=1)

        monkeypatch.setattr(line_reader, "read", reading)
        llm = ScriptedLLM(["जी।"])
        s, t = await _session("+919481104005", llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        s.history.append(PRODUCT)
        s._start_reading(CHILTUR)
        await asyncio.sleep(0)
        s._start_reading(CHILTUR)                    # the same words: still the same reading (one request)
        await asyncio.sleep(0)
        assert seen == [CHILTUR] and not gone
        longer = CHILTUR + " and coriander too"
        got = await s._read_message(longer, 1)        # the final words are others: a new reading
        assert got.items == (longer,) and seen == [CHILTUR, longer] and gone == [CHILTUR] and s._reading is None
        s._start_reading(CHILTUR)
        await asyncio.sleep(0)
        assert (await s._read_message(CHILTUR, 1)).items == (CHILTUR,) and len(seen) == 3
        s._start_reading(CHILTUR)
        await asyncio.sleep(0)
        s._drop_prefetch("barge-in")                  # they went on talking: nobody waits for it
        await asyncio.sleep(0)
        assert gone[-1] == CHILTUR and len(gone) == 2 and s._reading is None
        s._start_reading(CHILTUR)
        await asyncio.sleep(0)
        assert await s._read_message("हाँ", 1) is None and s._reading is None  # nothing in it to read
        await asyncio.sleep(0)
        assert len(gone) == 3

    asyncio.run(scenario())


def test_not_read_first(monkeypatch):
    """Nothing left to ask, a product we refuse, or no AI key: her reply doesn't wait."""
    from app.services import session as session_mod

    async def scenario():
        s, t = await _session("+919481104006", ScriptedLLM([]), monkeypatch, qualification_questions=CFG["qualification_questions"])
        s.history.append(PRODUCT)
        assert s._worth_reading(CHILTUR, 1)
        assert not s._worth_reading("हाँ जी", 1)
        done = {key: Known("told", "x", 1) for key in call_memory.TOPICS}
        s.notes = Memory(done, 1)
        if call_plan(s.history, CHILTUR, s.cfg, s.notes).next is None:
            assert not s._worth_reading(CHILTUR, 1)
        s.notes = EMPTY
        monkeypatch.setattr(session_mod.settings, "openai_api_key", "")
        assert not s._worth_reading(CHILTUR, 1)

    asyncio.run(scenario())


def test_the_plan_takes_the_products_from_the_caller():
    got = plan(CFG, [PRODUCT], "जी", EMPTY, kind=answer_kind, items=("a", "b", "c"))
    assert got.settled["designs"].startswith("3, one for each product (a, b, c)") and "a, b, c" in got.settled["product"]
    assert "designs" not in plan(CFG, [PRODUCT], "जी", EMPTY, kind=answer_kind, items=("a",)).settled
