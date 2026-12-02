"""The faults found after the 2026-11-30 go-live, and call 99 of that morning.

What must hold:
- A number is an order size only when the words say so: "एक pouch का rate", "दो pouch types", "हर महीने 300 pouches" and
  pack sizes are not (the old reader answered them with our minimum); bare answers ("छह सौ"), words between the number
  and the unit, and spoken ranges ("दो तीन सौ") are read.
- Sachet, spout, special shape and center seal pouches have their own minimum: 1,000 or fewer is never accepted. The type
  is remembered from earlier in the call, and a type they turn down doesn't count.
- Under 1,000 pieces the sample kit is offered once; also as optional help when they don't know the type or design.
- She never asks again how many pieces, and never hangs up because someone says "कितनी बार बताऊँ".
- A kit word doesn't keep a question about the order's price or GST from our expert; GST in general is answered.
- No exact colour match and no reason for our minimum ever reach her voice.
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services.endings import asked_no_calls, maybe_no, wants_later, wants_to_stop
from app.services.knowledge import moq_rule, special_types
from app.services.numbers import spoken_numbers
from app.services.order_size import Pieces, designs_said, order_so_far, pieces_said, types_named
from app.services.prompts import (COLOUR_NOTE, DELETE_REQUEST_NOTE, GST_NOTE, HAND_OVER_NOTE, KIT_HELP_ANSWER_NOTE, KIT_HELP_NOTE,
                                  MOOD_NOTES, TOLD_YOU_NOTE, detect_mood, says_already_told, static_system_prompt)
from app.services.reply_guard import SAFE_LINES, guard_sentence
from app.services.session import (CallSession, asks_colour_match, asks_gst, asks_to_delete, asks_why_minimum, call_ending,
                                  call_plan, kit_was_offered, needs_expert, order_note, unsure_of_the_type)

MOQ_TEXT = (
    "MOQ: 1,000 pieces per design (every design or flavour counts on its own).\n"
    "- 500 to 999 pieces of a design: we can do it.\n- Fewer than 500 pieces of a design: we can't do it.\n"
    "Types with their own minimum: sachet, spout pouch, special shape pouch, center seal pouch. We make all of these.\n"
    "- 1,000 pieces or fewer is not possible for these types, even if the customer asks.\n"
    "GST: on a pouch order, GST is added at the end of the bill. On the sample kit there is only the shipping charge.")
HOW_MANY = "जी, समझ गई। अभी आपको कितने pieces चाहिए?"
OUR_MINIMUM = "हमारा MOQ एक हज़ार pieces per design है।"


@pytest.fixture()
def cfg() -> dict:
    return {**copy.deepcopy(DEFAULT_AGENT_SETTINGS), "kb_moq_orders": MOQ_TEXT,
            "kb_products": "Colours: up to 8. Matching a brand's colour: say only \"as close as possible\"."}


class _Stub:
    """Just what _turn_notes needs of a session."""

    def __init__(self, cfg: dict, history: list[dict] | None = None):
        self.cfg, self.history, self._cut_answer = cfg, history or [], None

    _last_agent_text = CallSession._last_agent_text


def talk(*lines: str) -> list[dict]:
    """A conversation: Heer's line, the customer's line, Heer's line, ..."""
    return [{"role": "assistant" if i % 2 == 0 else "user", "content": t} for i, t in enumerate(lines)]


def notes(cfg: dict, text: str, history: list[dict] | None = None, mood: str | None = None) -> list[str]:
    return CallSession._turn_notes(_Stub(cfg, history), text, mood, None, None)


# ---------------------------------------------------------------- reading a quantity
@pytest.mark.parametrize("words, numbers", [
    ("दो तीन सौ", [200, 300]), ("पाँच सौ छह सौ", [500, 600]), ("डेढ़ दो हज़ार", [1500, 2000]), ("500 600", [500, 600]),
    ("हज़ार पंद्रह सौ", [1000, 1500]), ("साढ़े तीन चार सौ", [350, 400]), ("एक हज़ार पाँच सौ", [1500]), ("पच्चीस सौ", [2500]),
    ("एक पाँच सौ", [500]), ("एक 20000", [20000]), ("एक दो सौ", [100, 200]), ("two hundred thousand", [200000]), ("twenty five hundred", [2500]), ("2 हज़ार 500", [2500]), ("pouch", None),
])
def test_spoken_ranges_are_two_numbers_never_their_sum(words, numbers):
    assert spoken_numbers(words.split()) == numbers


@pytest.mark.parametrize("last, text, pieces", [
    # the live faults and call 99
    ("", "एक pouch का rate कितना पड़ेगा?", None), ("", "एक piece का price क्या है?", None),
    ("", "मुझे दो pouch types चाहिए", None), (HOW_MANY, "हर महीने 300 pouches", None),
    (HOW_MANY, "दो सौ", (200, 200)), (HOW_MANY, "छह सौ", (600, 600)), ("", "600 spout pouches चाहिए", (600, 600)),
    (HOW_MANY, "हाँ 2000 minimum चाहिए मुझे।", (2000, 2000)),
    (HOW_MANY, "Ma'am कितनी बार बताऊँ मुझे 2000 piece की quantity चाहिए।", (2000, 2000)),
    # what a number near "pouch" usually is instead
    ("", "500 gram pouch चाहिए", None), ("", "3 side seal pouch चाहिए", None), ("", "₹10 वाला packet बनाना है", None),
    ("", "एक box में 100 pieces आते हैं?", None), ("", "हम अभी 500 pieces लेते हैं दूसरी company से", None),
    ("", "मेरे पास 500 packets पड़े हैं", None), ("", "10 sample pieces भेज दो", None), ("", "मुझे 1 pouch बनवाना था।", None),
    ("", "1000 से कम चाहिए", None), (HOW_MANY, "per month 3000.", None), (HOW_MANY, "पाँच", None),
    (HOW_MANY, "1 kg", None), (HOW_MANY, "मुझे 9898180614 पर call करो", None),
    ("क्या आप sample kit लेंगे? बस shipping charge है।", "199 आपको दूं तो?", None),  # call 97
    ("आपको कितने अलग-अलग designs या flavours चाहिए?", "600", None), ("Packaging कब तक चाहिए?", "25", None),
    ("क्या आपको pouch का size पता है?", "250 चाहिए", None),
    (OUR_MINIMUM, "ये 1000 pieces एक design का है या सब design मिलाके?", None),
    ("", "दुकान पर सुबह से शाम तक 500 packet तो निकल ही जाते हैं", None), ("", "200 distributor हैं हमारे", None),
    ("पिछली बार आपने कितने pouch बनवाए थे?", "चार हज़ार", None), ("", "आपका rate सौ pouch के हिसाब से चलता है?", None),
    (OUR_MINIMUM, "दिल्ली वाला तो 200 piece का भी काम ले लेता है", None), ("", "मैं 500 pieces लेता हूँ हर बार", None),
    (OUR_MINIMUM, "बाकी लोग तो 500 pieces में भी बना देते हैं", None), (OUR_MINIMUM, "मुझे 600 नहीं बनवाने", None),
    ("Our minimum order is 1,000 pieces per design.", "Why is it a thousand pieces?", None),
    # real answers and orders
    ("", "5 piece ही करो कोई दिक्कत नहीं।", (5, 5)), (OUR_MINIMUM, "एक हज़ार तो ज़्यादा है, दो सौ कर दो", (200, 200)),
    (OUR_MINIMUM, "1000 की जगह 500 हो सकता है क्या", (500, 500)), (OUR_MINIMUM, "पाँच सौ नहीं हो सकता?", (500, 500)),
    (OUR_MINIMUM, "ठीक है फिर एक हज़ार ही कर देते हैं", (1000, 1000)), (HOW_MANY, "200 या 300 round चाहिए होगी", (200, 300)),
    (HOW_MANY, "10 ते 15 हज़ार चाहिए", (10000, 15000)), ("", "चार पाँच सौ pieces हो जाएँगे?", (400, 500)),
    ("", "100 gram के 600 pouches चाहिए", (600, 600)), ("", "दो हफ़्ते में 600 pieces चाहिए", (600, 600)),
    ("", "1 kg आटे का pouch चाहिए, quantity रहेगी 8000", (8000, 8000)), ("", "I need only two hundred pieces", (200, 200)),
    ("", "I'd like eight hundred and fifty zipper pouches.", (850, 850)), ("", "Can we get 600 pieces?", (600, 600)),
    ("", "normal standup pouch में 700 pieces बनवा लेती हूँ", (700, 700)),
    ("", "ढाई से तीन लाख के बीच pouch चाहिए होंगे", (250000, 300000)), ("", "आधा लाख pouch चाहिए हमको", (50000, 50000)),
    ("", "spout के 2500 pieces का सोचा था पर अब रहने दो, flat bottom में 1500 बना दो", (1500, 1500)),
    ("How many sachets are you planning to order?", "Fifty thousand to start with.", (50000, 50000)),
    ("How many designs of pouches do you need?", "60", None), ("", "मुझे 7000 अच्छी quality वाले matt finish pouch चाहिए", (7000, 7000)),
    ("", "center seal pouch बनवाना है, पैंतीस हज़ार pieces", (35000, 35000)),
    (HOW_MANY, "हर महीने तो पता नहीं है पर अभी तो bulk में पाँच हज़ार चाहिए", (5000, 5000)),
])
def test_only_a_real_order_size_is_read(last, text, pieces):
    assert pieces_said(text, last) == (Pieces(*pieces) if pieces else None)


@pytest.mark.parametrize("text, types", [
    ("मुझे center seal pouch नहीं चाहिए, मुझे coffee beans के लिए pouch चाहिए थे।", set()),  # call 99
    ("मुझे center seal pouch चाहिए मुझे 3 side seal pouch नहीं चाहिए।", {"center seal"}),
    ("center seal नहीं standup चाहिए", {"standup"}), ("center seal की जगह zipper वाला", {"zipper"}),
    ("spout pouch क्या होता है?", set()), ("center seal और spout में क्या फर्क है", set()), ("spot UV चाहिए", set()),
    ("bottle shape का pouch चाहिए", {"special shape"}), ("किस shape का pouch?", set()), ("सेंटर सील में 800", {"center seal"}),
    ("I don't want a spout pouch, I need a stand-up pouch", {"standup"}), ("standup pouch with zipper", {"standup"}),
    ("पहले center seal use करते थे, अब standup में जाना है", {"standup"}), ("sachet में नहीं बनवाना है हमको", set()),
    ("center seal में नहीं बन सकता क्या?", {"center seal"}),
    ("sachet वाला plan cancel, अब 3-side seal कर दो", {"3-side seal"}), ("market में सब लोग juice spout में बेच रहे हैं", set()),
    ("our quad seal bags keep bursting so we want to switch to center seal", {"center seal"}),
    ("आप लोग center seal किसको बोलते हो", set()), ("heart shape में pouch बनाना है", {"special shape"}),
])
def test_the_pouch_type_they_want(text, types):
    assert set(types_named(text)) == types


def test_the_special_types_come_from_the_knowledge_base(cfg):
    assert special_types(cfg) == (frozenset({"sachet", "spout", "special shape", "center seal"}), 1000)
    assert moq_rule(cfg) == (500, 1000)
    changed = {**cfg, "kb_moq_orders": MOQ_TEXT.replace("sachet, spout pouch,", "quad seal bag,").replace("1,000 pieces or", "2,000 pieces or")}
    assert special_types(changed) == (frozenset({"quad seal", "special shape", "center seal"}), 2000)
    assert special_types({**cfg, "kb_moq_orders": "MOQ: 1,000 pieces per design."}) is None


# ---------------------------------------------------------------- what she is told about it
@pytest.mark.parametrize("text, expect", [
    ("हमें तो बस दो सौ pieces चाहिए एक design के, हो जाएगा?", "can NOT do it"), ("एक design के 499 pieces चाहिए", "can NOT do it"),
    ("एक design के 500 pieces चाहिए", "CAN do it"), ("एक design के 999 pieces चाहिए", "CAN do it"),
    ("चार पाँच सौ pieces हो जाएँगे?", "exact number"), ("हमें total 1000 pieces चाहिए, चार flavours", "divided by 4 designs"),
    ("हमें 1000 pieces चाहिए, चार flavours", "for each design or in total"), ("हर design के 600 pouches, दो designs", "CAN do it"),
    ("2 designs चाहिए, 600 pieces each", "CAN do it"), ("एक design के 1000 pieces चाहिए", "already told you"),
    ("एक design के बारह सौ pieces चाहिए", "already told you"), ("एक pouch का rate कितना पड़ेगा?", None),
    ("मुझे दो pouch types चाहिए", None), ("हर महीने 300 pouches लगते हैं", "It is NOT an order"),
    ("We use about 800 pouches every month", "It is NOT an order"), ("अगले महीने तक 600 pieces चाहिए", "CAN do it"),
])
def test_each_side_of_the_normal_minimum(cfg, text, expect):
    note = order_note([], text, cfg)
    assert (note is None) if expect is None else (expect in note)


def test_the_sample_kit_is_offered_under_the_minimum_and_only_once(cfg):
    for text in ("दो सौ pieces चाहिए", "600 pieces चाहिए"):
        assert "अगर आप चाहें तो sample kit" in order_note([], text, cfg)
        offered = talk("अगर आप चाहें तो sample kit order कर सकते हैं।", "ठीक है", HOW_MANY)
        assert kit_was_offered(offered) and "अगर आप चाहें तो" not in order_note(offered, text, cfg)
        assert "sample kit" not in order_note([], text, cfg, kit=False)
    stopped = CallSession._turn_notes(_Stub(cfg), "600 pieces चाहिए", None, "no more calls", None)
    assert not any("sample kit order" in n for n in stopped)
    low = order_note([], "दो सौ pieces चाहिए", cfg)
    assert "no reason" in low and "Never mention 500" in low


@pytest.mark.parametrize("kind", ["center seal", "spout", "sachet", "special shape"])
def test_a_special_type_never_takes_a_thousand_or_fewer(cfg, kind):
    for n in (300, 600, 1000):
        note = order_note([], f"{kind} pouch के {n} pieces चाहिए", cfg)
        assert "NOT possible" in note and kind in note and "CAN do it" not in note
        assert "हमारी team आपको contact करेगी" in note
    above = order_note([], f"{kind} pouch के 3000 pieces चाहिए", cfg)
    assert "our team will confirm it" in above and "NOT possible" not in above
    assert "1,000 pieces isn't possible" in order_note([], f"{kind} pouch का minimum कितना है?", cfg)


def test_the_type_and_the_quantity_are_remembered_over_the_call(cfg):
    type_first = talk("नमस्ते", "मुझे center seal pouch चाहिए", HOW_MANY)
    assert "NOT possible" in order_note(type_first, "छह सौ", cfg)
    quantity_first = talk(HOW_MANY, "700 pieces", "जी, इतनी quantity भी हो जाएगी। कौन सा pouch चाहिए?")
    note = order_note(quantity_first, "center seal pouch चाहिए", cfg)
    assert "NOT possible" in note and "even if you said earlier" in note
    changed_mind = talk("नमस्ते", "center seal pouch के 600 pieces चाहिए", "center seal में इतनी quantity नहीं हो पाएगी।")
    assert "CAN do it" in order_note(changed_mind, "तो standup pouch दे दो", cfg)
    suggested = talk("Juice के लिए spout pouch best रहेगा। कितने pieces चाहिए?")
    assert "NOT possible" in order_note(suggested, "आठ सौ", cfg)
    turned_down = talk("नमस्ते", "center seal pouch नहीं चाहिए", HOW_MANY)
    assert "CAN do it" in order_note(turned_down, "छह सौ", cfg)
    undecided = order_note([], "standup या center seal के 600 pieces चाहिए", cfg)
    assert undecided is None or "CAN do it" not in undecided


@pytest.mark.parametrize("said, last, pieces", [
    # a number word we don't know in front of "हजार": never 1,000 (a Marathi "fifteen thousand" got "एक हज़ार noted")
    ("पंधरा हजार pouch चाहिए", "अभी आपको कितने pieces चाहिए?", None), ("पच्चिस हजार pieces", "कितने pieces चाहिए?", None),
    ("मुझे हजार pieces चाहिए", "", 1000), ("करीब हज़ार", "कितने pieces चाहिए?", 1000), ("a thousand pieces", "How many pieces?", 1000),
    ("पच्चीस हज़ार", "कितने pieces चाहिए?", 25000), ("साढ़े बारह हजार", "कितने pieces चाहिए?", 12500),
    # the size of a pack, also when her question says "quantity" ("पाँच सौ" for 500 ml got "इतनी quantity नहीं हो पाएगी")
    ("पाँच सौ", "क्या आपको pouch का size पता है या कितनी quantity उसमें जाती है?", None), ("पाँच सौ", "कितने pieces चाहिए?", 500),
    ("5000", "250 gram वाले pouch के कितने pieces चाहिए?", 5000)])
def test_numbers_that_look_like_a_quantity(said, last, pieces):
    from app.services.order_size import pieces_said
    got = pieces_said(said, last)
    assert (got.low if got else None) == pieces


@pytest.mark.parametrize("said, pieces, source, theirs, right", [
    # a customer of 5,000 pieces and 500 ml heard "आपके 500 pieces के लिए ..."
    ("जी, आपके 500 pieces के लिए team call करेगी।", 5000, "पाँच हज़ार", ["पाँच हज़ार", "पाँच सौ"], "जी, आपके पाँच हज़ार pieces के लिए team call करेगी।"),
    ("आपके पाँच हज़ार pieces noted.", 5000, "पाँच हज़ार", ["पाँच हज़ार"], None),
    ("आपके पंद्रह हज़ार pieces noted.", 5000, "हर flavour के पाँच हज़ार", ["तीन flavours हैं"], None),  # 3 × 5,000
    ("आपके बीस हज़ार pieces noted.", 5000, "पाँच हज़ार चाहिए", ["चार flavours हैं"], None),           # 4 × 5,000
    ("आपके छह हज़ार pieces noted.", 12000, "बारह हज़ार, दोनों मिलाके", [], None),                      # 12,000 for two
    ("हमारा MOQ एक हज़ार pieces per design है।", 5000, "पाँच हज़ार", [], None), ("क्या आपको 2000 pieces चाहिए?", 5000, "x", [], None),
    # a size nobody said; our own facts name no weight
    ("तीन सौ ग्राम size के लिए हमारे expert बताएँगे।", None, "", ["दो सौ ग्राम तो हमारा size है"], "दो सौ ग्राम size के लिए हमारे expert बताएँगे।"),
    ("पाँच सौ ग्राम के लिए सही रहेगा।", None, "", ["आधा किलो का pack"], None), ("250 gram noted.", None, "", ["200 gram", "नहीं, 250 gram"], None),
    ("100 gram और 200 gram दोनों बनते हैं।", None, "", ["250 gram"], None), ("एक किलो का pouch सही रहेगा।", None, "", [], None),
    ("500 ml का spout pouch", None, "", ["200 gram"], None)])
def test_their_numbers_are_said_back_right(said, pieces, source, theirs, right):
    from app.services.order_size import Pieces, right_numbers
    got = right_numbers(said, Pieces(pieces, pieces) if pieces else None, source, theirs)
    assert got == (right or said)


def test_an_english_reply_gets_the_number_in_digits():
    from app.services.order_size import Pieces, right_numbers
    assert right_numbers("For your 500 pieces, our team will call.", Pieces(5000, 5000), "five thousand", [], True) == (
        "For your 5,000 pieces, our team will call.")


def test_a_quantity_already_given_is_never_asked_again(cfg):
    """Call 99: 2,000 was said, she repeated 2,500 and then asked for the quantity nine more times."""
    history = talk(HOW_MANY, "हाँ 2000 minimum चाहिए मुझे।", "आपका design ready है?")
    note = order_note(history, "नहीं अभी ready नहीं है", cfg)
    assert "दो हज़ार" in note and "Never ask them how many pieces again" in note
    assert "minimum चाहिए" not in note  # never their words: they differ between the live and the final text
    newer = [*history, {"role": "user", "content": "नहीं, मुझे 3000 pieces चाहिए"}, {"role": "assistant", "content": "जी"}]
    assert "3,000" in order_note(newer, "ठीक है", cfg)
    assert order_so_far(history, "हाँ").pieces == Pieces(2000, 2000)


def test_a_special_type_stays_special_for_the_rest_of_the_call(cfg):
    history = talk(HOW_MANY, "spout pouch के 800 pieces", "इस type में इतनी quantity नहीं हो पाएगी। आपका product क्या है?")
    note = order_note(history, "juice", cfg)
    assert "never say that their quantity is possible" in note and "THIS reply must say" in note
    told = [*history, {"role": "user", "content": "juice"}, {"role": "assistant", "content": "हमारी team आपको contact करेगी। कब तक चाहिए?"}]
    assert "don't say it again" in order_note(told, "अगले महीने", cfg) and "THIS reply must say" not in order_note(told, "अगले महीने", cfg)
    first = order_note([], "spout pouch के 800 pieces चाहिए", cfg)
    assert "ask for ONE of them" in first and "already has all three" in first


def test_every_irritated_note_tells_the_two_kinds_apart():
    note = " ".join(MOOD_NOTES["irritated"].split())
    assert "Annoyed because you asked again" in note and "don't end the call" in note


def test_the_kit_is_never_offered_twice_even_where_the_text_says_to(cfg):
    """She offered it again at 400 pieces to someone who had already said no (2 of 2)."""
    refused = talk("नमस्ते", "हाँ", "अगर आप चाहें तो sample kit order कर सकते हैं।", "नहीं, kit नहीं चाहिए", HOW_MANY)
    assert "do NOT offer it again" in order_note(refused, "400 pieces बना दीजिए", cfg)
    assert "do NOT offer it again" not in order_note(talk(HOW_MANY), "400 pieces बना दीजिए", cfg)


def test_under_the_minimum_no_call_or_quote_is_promised(cfg):
    for text in ("600 pieces चाहिए", "200 pieces चाहिए"):
        assert "don't offer or promise a call" in order_note([], text, cfg)
    refused = talk("आप चाहें तो sample kit ले सकते हैं।", "नहीं, kit रहने दीजिए", HOW_MANY)
    assert "ask ONE question you haven't asked yet, and nothing else" in order_note(refused, "800 pieces चाहिए", cfg)


def test_an_english_turn_gets_no_hindi_numbers_and_ends_with_the_language(cfg):
    from app.services.prompts import ENGLISH_LAST_NOTE, ENGLISH_TURN_NOTE
    history = talk("How many pieces do you need?", "Five thousand pieces.", "Great. Is your design ready?")
    got = CallSession._turn_notes(_Stub(cfg, history), "Yes. What will it cost?", None, None, ENGLISH_TURN_NOTE)
    assert got[-1].startswith(ENGLISH_LAST_NOTE) and got[-1].endswith("must NOT contain a question mark.")
    assert any("5,000" in n and "Hindi:" not in n for n in got)
    plain = CallSession._turn_notes(_Stub(cfg, history), "Yes, it is ready.", None, None, ENGLISH_TURN_NOTE)
    assert plain[-1] == ENGLISH_LAST_NOTE and ENGLISH_TURN_NOTE in plain  # (the language has the last word)
    short = CallSession._turn_notes(_Stub(cfg, history), "Yes", None, None, ENGLISH_TURN_NOTE)
    assert short[-1] == ENGLISH_TURN_NOTE  # nothing after the language note: it already has the last word
    for text in ("I need 600 pieces", "I need a spout pouch, 600 pieces", "I need 900 pieces, two designs"):
        assert "Hindi: " not in order_note([], text, cfg, english=True)
    assert ENGLISH_LAST_NOTE not in notes(cfg, "हाँ ready है", history)


def test_a_monthly_volume_is_never_compared_with_our_rules(cfg):
    """She called "हर महीने 300" "fewer than 500 pieces", a number she must never say, and offered the kit for it."""
    note = order_note(talk(HOW_MANY), "हर महीने 300 pouches लगते हैं", cfg)
    assert "ask how many pieces they need now" in note and "500" not in note and "Never ask about their monthly use" in note
    known = order_note(talk(HOW_MANY, "2000 pieces", "कौन सा pouch चाहिए?"), "महीने में 300 बिकते हैं", cfg)
    assert "go on with your next question" in known and "2,000" in known


def test_gst_papers_get_a_note_of_their_own(cfg):
    from app.services.prompts import GST_EXPERT_NOTE
    for text in ("sample देखकर order करूँ तो GST bill मिलेगा?", "GST invoice मिलेगा?",
                 "What is the GST percentage on the order?", "input credit मिलेगा GST का?"):
        assert notes(cfg, text)[-1] == GST_EXPERT_NOTE
    assert notes(cfg, "क्या bill में GST add होगा?")[-1] == GST_NOTE
    assert notes(cfg, "5000 pieces का price GST invoice के साथ कितना होगा?")[-1] == HAND_OVER_NOTE


def test_the_minimum_of_a_special_type_never_sounds_like_a_thousand_is_enough(cfg):
    note = order_note([], "spout pouch का minimum कितना है?", cfg)
    assert "इस type में एक हज़ार pieces नहीं हो पाएँगे" in note and "1,000 pieces isn't possible" in note


def test_no_quantity_rule_for_a_product_we_refuse(cfg):
    assert order_note([], "gutka के लिए 600 pouches चाहिए", cfg) is None
    assert order_note(talk("आपका product क्या है?", "pan masala", HOW_MANY), "600 pieces चाहिए", cfg) is None


def test_our_minimum_is_said_without_a_reason(cfg):
    note = order_note([], "जी minimum quantity क्या रहेगी?", cfg)
    assert "ONE short sentence" in note and "No reason" in note
    assert asks_why_minimum("MOQ इतना ज़्यादा क्यों है?") and asks_why_minimum("Why is the minimum 1,000?")
    assert needs_expert("आपका minimum एक हज़ार क्यों है?") and not asks_why_minimum("Why do you use standup?")
    assert notes(cfg, "आपका minimum एक हज़ार क्यों है?")[-1] == HAND_OVER_NOTE


# ---------------------------------------------------------------- "I already told you" is not a goodbye
@pytest.mark.parametrize("text, told", [
    ("Ma'am कितनी बार बताऊँ मुझे 2000 piece की quantity चाहिए।", True), ("तो वही तो हमने discuss किया अभी।", True),
    ("अभी तो बताया आपको", True), ("मैंने पहले ही बता दिया था", True), ("I already told you, 2000 pieces", True),
    ("How many times should I tell you?", True), ("बोला ना दो हज़ार", True),
    ("आपने पहले बताया था कि MOQ एक हज़ार है", False), ("बार बार call मत करो", False), ("पहले rate बता दो", False),
    ("didn't I just tell you this?", True), ("you keep asking me the same thing", True),
    ("ये तो आप पूछ चुके हो, जवाब भी दे दिया था मैंने", True), ("we just went over this", True),
    ("अरे मैडम शुरू में ही तो बोला था, एक ही चीज़ दोबारा क्यों पूछ रही हो", True),
    ("how many times will you people call me in a day", False), ("मेरे designer ने मुझे पहले ही बता दिया था", False),
    ("मैंने अपने partner को बता दिया है", False), ("I have already told my brother about it", False),
    ("You told me the minimum is 1000", False), ("कितनी बार call करोगे आप लोग", False),
])
def test_already_told_is_recognised(text, told):
    assert says_already_told(text) is told


@pytest.mark.parametrize("text", [
    "मैंने आपको call पे ही बोला था कि मुझे stand up out चाहिए।",  # (real call 82: she had asked for the type again)
    "मैंने quantity तो बता दी, चालीस हज़ार दोनों मिलाके।", "size तो मैंने बताया पहले ही, एक सौ gram", "अरे, वो तो बताया न बेन",
    "मैंने आपको सब details दे दीं, अब rate बताओ", "मैंने design, size, quantity सब बता दिया।", "सब तो बता दिया", "सब कुछ बता दिया मैंने",
    "सारी details दे दी हैं मैंने", "बता तो दिया", "मैंने सब बता दिया पहले ही", "मैंने कहा था 250 gram", "फिर वही सवाल", "already told you",
    "I told you everything already", "I gave you all the details", "didn't you just ask me that?", "you have already asked me this",
    "ये तो आपने अभी पूछा था", "अभी तो पूछा आपने", "ये सवाल आपने पूछ लिया है"])
def test_everyday_ways_to_say_they_told_her(text):
    assert says_already_told(text)


@pytest.mark.parametrize("text", [
    "अभी exact numbers नहीं बताया था, वैसे आपने pieces पूछा था, तो बीस हज़ार चाहिए",  # (hadn't told; answers her question)
    "देखिए, पहले मैंने biscuit के packet जैसा pouch बोला था",  # (he wants another one now)
    "बताया।", "धन्यवाद, अच्छा बताया", "बट मैंने कहां बोला कि मैंने stand up pouch चाहिए।", "मैंने कब बोला था?", "मैंने नहीं बोला था",
    "सब बता दीजिए", "पहले बता दीजिए rate क्या है", "उन्होंने सब बता दिया", "आपकी team ने सब बता दिया", "उसने बोला था ना", "मैंने बोला नाम Raj है",
    "आपने सब बता दिया, thank you", "मैंने पहले भी पूछा था, rate क्या है?", "मैंने आप लोगों से पहले भी पूछा था, आप rate बताइए",
    "आपसे पहले भी पूछा था, rate क्या है?", "आपने size पूछा था ना, 250 gram है",
    "मैंने order दिया था वहाँ, designer ने बताया था", "you already told me the minimum", "मैंने जो आपको requirement बताई उसके हिसाब से"])
def test_these_are_no_complaint_about_being_asked_again(text):
    assert not says_already_told(text)


@pytest.mark.parametrize("text, mood", [
    ("मैंने बोला ना मुझे नहीं चाहिए", None), ("बोला ना नहीं चाहिए", None), ("पहले ही बता दिया कि interest नहीं है", None),
    ("I already told you I'm not interested", None), ("अभी तो बताया कि मैं busy हूँ", "busy"),
    ("मैंने बोला था ना बाद में call करना", "busy"), ("अभी बोला ना शाम को call करो", None), ("I already told you not to call me", "irritated"),
    ("पहले ही कहा था call मत करना", "irritated")])
def test_i_told_you_i_do_not_want_it_is_no_reason_to_go_on(cfg, text, mood):
    """She was told to say sorry, ask another question and never end the call."""
    assert not says_already_told(text) and (detect_mood(text) == mood or mood is None)
    got = notes(cfg, text, talk(HOW_MANY))
    assert TOLD_YOU_NOTE not in got
    end = call_ending(talk(HOW_MANY), text, call_plan(talk(HOW_MANY), text, cfg))
    assert end.ok or end.unsure, end  # (unsure: the AI reads "मुझे नहीं चाहिए" before she answers)
    if end.unsure:
        assert maybe_no(text) and call_ending(talk(HOW_MANY), text, call_plan(talk(HOW_MANY), text, cfg), True).ok


@pytest.mark.parametrize("line", json.loads((Path(__file__).parent / "told_lines.json").read_text("utf-8")),
                         ids=lambda line: f"{line['group']}: {line['text'][:40]}")
def test_lines_written_by_someone_who_never_saw_the_rules(line):
    """told: they told her already. refuses, later, nocalls: what they told her is that they want to stop, so she must not go
    on with her questions (the AI reads the unclear refusals). other: no complaint."""
    group, text = line["group"], line["text"]
    assert says_already_told(text) is (group == "told")
    if group in ("refuses", "later", "nocalls"):
        assert wants_to_stop(text) or wants_later(text) or maybe_no(text) or asks_to_delete(text)


@pytest.mark.parametrize("text", ["मैं पूजा में हूँ", "अभी शादी में बैठा हूँ", "मैं अस्पताल में हूँ", "एक घंटे बाद करो", "बीस मिनट बाद करिएगा",
                                  "होली के बाद phone करना", "This isn't a good time", "try me again tomorrow"])
def test_they_can_not_talk_now(text):
    assert wants_later(text)


def test_a_repeated_deletion_request_gets_no_sorry_and_no_question(cfg):
    text = "मैंने पहले ही बोला था, मेरा number हटा दो"
    got = notes(cfg, text, talk(HOW_MANY))
    assert says_already_told(text) and DELETE_REQUEST_NOTE in got and TOLD_YOU_NOTE not in got


@pytest.mark.parametrize("text", ["हम सब लेंगे", "order नहीं आया अभी तक, कब आएगा?", "rate चाहिए नहीं तो रहने देना पड़ेगा", "design change नहीं करना",
                                  "शादी में देते हैं ये packets", "पूजा में use होता है", "sample देखने के बाद बात करते हैं"])
def test_these_are_no_reason_to_stop(text):
    assert not (wants_to_stop(text) or wants_later(text)) and not asked_no_calls(text)


@pytest.mark.parametrize("text", ["मैंने बोला ना zip नहीं चाहिए", "अभी तो बताया design नहीं है", "पहले ही बता दिया sample kit नहीं चाहिए",
                                  "अभी बोला ना मुझे कल तक चाहिए", "I already told you, we need it by tomorrow"])
def test_a_detail_they_turn_down_again_is_still_a_complaint(cfg, text):
    assert says_already_told(text) and TOLD_YOU_NOTE in notes(cfg, text, talk(HOW_MANY))


def test_already_told_never_ends_the_call(cfg):
    line = "Ma'am कितनी बार बताऊँ मुझे 2000 piece की quantity चाहिए।"
    assert detect_mood(line) is None and detect_mood("बार बार call मत करो") == "irritated"
    got = notes(cfg, line, talk(HOW_MANY), mood=MOOD_NOTES["irritated"])
    # "कितनी बार" asks nothing: with the answer-then-wait note last she explained pouches instead of going on
    assert MOOD_NOTES["irritated"] not in got and got[-1] == TOLD_YOU_NOTE
    assert "never end the call" in " ".join(TOLD_YOU_NOTE.split())


# ---------------------------------------------------------------- the sample kit as help
@pytest.mark.parametrize("last, text, unsure", [
    ("", "मुझे समझ नहीं आ रहा कौन सा pouch लूँ", True), ("", "pouch type का कुछ idea नहीं है", True),
    ("क्या pouch type already decided है, या हमारी team suggest करे?", "पता नहीं", True),
    ("", "I'm not sure which pouch I need", True), ("", "मुझे कोई अंदाज़ा नहीं है कि कौन सा type लेना चाहिए", True),
    ("", "no clue which one I need, it all sounds the same to me", True), ("", "design का कुछ सोचा नहीं है", True),
    ("क्या आपको pouch का size पता है?", "नहीं पता", False), (HOW_MANY, "अभी कुछ decide नहीं किया है।", False),
    ("आपका design कब तक ready हो जाएगा?", "पता नहीं", False), ("", "quantity decide नहीं की", False),
])
def test_unsure_of_the_type(last, text, unsure):
    assert unsure_of_the_type(text, last) is unsure


def test_the_kit_helps_someone_who_does_not_know_the_type_at_any_quantity(cfg):
    asked_type = talk(HOW_MANY, "5000 pieces चाहिए", "क्या pouch type decided है, या हमारी team suggest करे?")
    assert notes(cfg, "पता नहीं", asked_type)[-1] == KIT_HELP_NOTE
    assert notes(cfg, "कौन सा pouch लूँ, समझ नहीं आ रहा, आप बताइए")[-1] == KIT_HELP_ANSWER_NOTE
    offered = [*asked_type, {"role": "user", "content": "हाँ"}, {"role": "assistant", "content": "sample kit order कर सकते हैं। कौन सा type चाहिए?"}]
    assert KIT_HELP_NOTE not in notes(cfg, "पता नहीं", offered)


# ---------------------------------------------------------------- the expert, GST, colour
@pytest.mark.parametrize("text, expert", [
    # a kit word no longer keeps these from the expert
    ("sample के बाद 5000 pieces का rate क्या होगा?", True), ("sample देखकर order करूँ तो GST bill मिलेगा?", True),
    ("kit के साथ pouch का rate भी बता दो", True), ("sample के बाद order का payment कैसे होगा?", True),
    ("sample kit में size कौन सा आएगा?", True),
    # the kit itself is hers
    ("sample kit का price क्या है?", False), ("sample kit कितने का है?", False), ("sample kit का payment कैसे करूँ?", False),
    ("sample kit order करना है तो payment कैसे होगा?", False), ("sample भेज दो", False), ("shipping ₹199 ही है ना?", False),
    # a better rate for more pieces
    ("5000 pieces लेंगे तो rate कम होगा?", True), ("ज़्यादा quantity में सस्ता पड़ेगा?", True), ("Is it cheaper for 10,000?", True),
    # GST: the general fact is hers, its rate and invoices are the expert's
    ("GST अलग से लगेगा क्या?", False), ("sample kit पर GST लगेगा?", False), ("क्या bill में GST add होगा?", False),
    ("GST कितना लगेगा?", True), ("GST invoice मिलेगा?", True), ("GST का bill मिलेगा ना?", True), ("input tax credit मिलेगा GST का?", True),
    ("rate में GST included है?", True),
    ("कितना खर्चा आएगा pouch बनवाने में", True), ("एक महीने में कितने pouch बना लेती है आपकी factory", True),
    ("कोई बड़ा brand है क्या जो आपसे pouch बनवाता है", True), ("plate वगैरह का कोई अलग खर्चा तो नहीं है", False),
    # no one-time charges: she says so herself
    ("development cost लगेगी क्या?", False), ("cylinder का charge लगता है?", False),
    ("development cost और pouch का rate बताइए", True), ("delivery कितने दिन में होगी?", False),
])
def test_what_goes_to_the_expert(text, expert):
    assert needs_expert(text) is expert


@pytest.mark.parametrize("text, asks", [
    ("हाँ design ready है। अगर आज order दूँ तो 25 दिन में मिल जाएगा क्या?", True), ("Can I get them in ten days?", True),
    ("एक लाख pieces दो दिन में दे सकते हो?", True), ("अगले हफ़्ते तक मिल जाएगा?", True),
    ("sample kit 2 दिन में मिलेगा?", False), ("order कितने दिन में मिलेगा?", False), ("आप 2 दिन में call करोगे?", False),
    ("मुझे 500 pieces चाहिए", False), ("हमारा design 5 दिन में ready हो जाएगा", False),
])
def test_whether_their_days_are_enough_is_never_promised(cfg, text, asks):
    """She said yes to "25 days", when 25 is only the making, before transport."""
    from app.services.prompts import DEADLINE_NOTE, UNDERSTOOD_FIRST
    from app.services.session import asks_if_by_then
    assert asks_if_by_then(text) is asks
    if asks:
        # (a line that also tells something else: first she shows that she took that in)
        last = notes({**cfg, "kb_delivery": "usually about 25 days, plus transport"}, text)[-1]
        assert last in (DEADLINE_NOTE, DEADLINE_NOTE + UNDERSTOOD_FIRST)


def test_gst_and_colour_get_their_own_notes(cfg):
    assert asks_gst("GST अलग से लगेगा क्या?") and not asks_gst("GST कितना percent है?")
    assert notes(cfg, "GST अलग से लगेगा क्या?")[-1] == GST_NOTE
    assert notes({**cfg, "kb_moq_orders": "MOQ: 1,000 pieces per design."}, "GST अलग से लगेगा क्या?")[-1] == HAND_OVER_NOTE
    for text in ("क्या मेरे brand का colour exact match हो जाएगा?", "Can you match our Pantone shade?", "रंग वैसा ही आएगा क्या?"):
        assert asks_colour_match(text) and notes(cfg, text)[-1] == COLOUR_NOTE
    assert not asks_colour_match("कितने colour में print होता है?")


@pytest.mark.parametrize("said, kind", [
    ("हाँ, आपका brand colour बिल्कुल same आएगा।", "colour"), ("We can match your colour exactly.", "colour"),
    ("आपके logo का रंग हूबहू match हो जाएगा।", "colour"), ("We guarantee a perfect colour match.", "colour"),
    ("हम आपके brand का colour as close as possible match करते हैं।", None),
    ("Colour exact तो नहीं, लेकिन काफ़ी करीब match होता है।", None), ("Exact colour match की बात हमारे expert करेंगे।", None),
    ("हम आठ colours तक print करते हैं।", None), ("क्या आपको exact colour चाहिए?", None),
])
def test_the_guard_stops_an_exact_colour_promise(said, kind):
    safe, caught = guard_sentence(said, kit_amount=199, english=said.isascii())
    assert caught == kind and (safe == said if kind is None else safe in SAFE_LINES["colour"])


@pytest.mark.parametrize("said, spoken", [
    ("हमारा MOQ एक हज़ार pieces per design है, क्योंकि इतने pieces में ही packaging अच्छे से बनती है और print quality भी "
     "maintained रहती है।", "हमारा MOQ एक हज़ार pieces per design है।"),  # call 99, word for word
    ("Our minimum is one thousand pieces per design, because it keeps the quality consistent.",
     "Our minimum is one thousand pieces per design."),
    ("हमारा MOQ एक हज़ार pieces per design है, ताकि rate कम रहे।", "हमारा MOQ एक हज़ार pieces per design है।"),
])
def test_the_guard_cuts_a_reason_for_our_minimum(said, spoken):
    assert guard_sentence(said, kit_amount=199) == (spoken, "moq_reason")


def test_only_packaging_advice_gets_a_reason():
    """With "a real reason" for everything she invented reasons for our own facts in 15 of 35 replies."""
    from app.services.prompts import ANSWER_THEN_WAIT_NOTE, ENGLISH_ANSWER_WAIT, ENGLISH_TURN_NOTE
    note = " ".join(ANSWER_THEN_WAIT_NOTE.split())
    assert "Packaging advice (which pouch, material or finish suits them) gets a real reason" in note
    assert "A question about OUR company" in note and "gets ONLY the fact they asked for" in note
    english = CallSession._turn_notes(_Stub(dict(DEFAULT_AGENT_SETTINGS)), "Do you export to other countries?", None, None,
                                      ENGLISH_TURN_NOTE)
    assert english[-1].endswith(ENGLISH_ANSWER_WAIT)


def test_the_guard_leaves_other_reasons_and_the_plain_minimum_alone():
    for said in ("Spout pouch में एक हज़ार pieces या उससे कम possible नहीं, क्योंकि इसका minimum product और size के हिसाब से होता है।",
                 "हमारा MOQ एक हज़ार pieces per design है।", "Coffee के लिए quad seal bag best है, क्योंकि freshness बनी रहती है।",
                 "Our minimum is one thousand pieces per design."):
        assert guard_sentence(said, kit_amount=199) == (said, None)


def test_which_technology_gets_the_hybrid_led_answer_only(cfg):
    from app.services.session import asks_print_tech
    assert asks_print_tech("कौन सी technology use करते हैं?")  # call 99: she added a benefit to it


# ---------------------------------------------------------------- nothing asks for the monthly quantity any more
def test_the_monthly_quantity_is_not_asked(cfg):
    questions = DEFAULT_AGENT_SETTINGS["qualification_questions"]
    assert len(questions) == 9 and "(timeline / urgency)" in questions[-1]
    assert not any("महीने" in q or "month" in q for q in questions)
    assert "per month" not in DEFAULT_AGENT_SETTINGS["objection_handling"]
    prompt = static_system_prompt(cfg, "outbound", None)
    assert "Never ask how many they need per month" in prompt and "हर महीने?" not in prompt


def test_the_patch_changes_only_what_the_team_decided():
    path = Path(__file__).resolve().parents[1] / "tools" / "make_kb_fixes_2026_11_30.py"
    spec = importlib.util.spec_from_file_location("kb_fixes", path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    live = {key: "\n".join(old for old, _ in pairs) for key, pairs in tool.CHANGES.items()}
    live |= {"call_purpose": f"Flow. {tool.FLOW_OLD}", "inbound_purpose": f"In. {tool.FLOW_OLD}",
             "qualification_questions": ["Product?", tool.MONTHLY, "When?"]}
    patch = tool.build(live)
    assert set(patch) == {*tool.CHANGES, "call_purpose", "inbound_purpose", "qualification_questions"}
    assert patch["qualification_questions"] == ["Product?", "When?"]
    assert special_types(patch) == (frozenset({"sachet", "spout", "special shape", "center seal"}), 1000)
    assert not any("month." in str(v) for v in patch.values())
    with pytest.raises(SystemExit):  # wording that changed since is never overwritten
        tool.build({**live, "kb_products": "something newer"})
