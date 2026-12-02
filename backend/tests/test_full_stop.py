"""The Hindi full stop "।" is no letter.

2026-12-01: "।" lies inside the range ऀ-ॿ, and rules took it for part of the word before it. One real customer line in four
ends with it. "मोमबत्ती।" was no proof for the note "मोमबत्ती", so it was dropped and she could ask again; "नहीं।" wasn't
"they don't know"; "हिंदी में।" was no request for Hindi; and the price guard let "एक pouch पाँच रुपये।" through.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.services.call_memory import plainly_tells
from app.services.hearing import put_right
from app.services.line_reader import parse
from app.services.numbers import speak_numbers_hindi
from app.services.pressing import may_ask
from app.services.prompts import language_request, spoke_hindi
from app.services.reply_guard import guard_sentence
from app.services.review.evidence import quote_in_turn
from app.services.session import answer_kind, kit_place
from app.services.shipping_price import fix_shipping_amount

from .test_call_memory import CFG, _call, _notes

APP = Path(__file__).resolve().parents[1] / "app"


def test_no_rule_uses_a_range_with_the_full_stop_in_it():
    """Use ऀ-ॣ (it ends before "।"), with \\w when Hindi digits count too."""
    found = [f"{path.relative_to(APP)}:{n}" for path in APP.rglob("*.py")
             for n, line in enumerate(path.read_text("utf-8").splitlines(), 1)
             if re.search(r"ऀ-(?:ॿ|॥)|u0900-\\u09(?:7[fF]|65)", line.split("#")[0])]
    assert not found, found


@pytest.mark.parametrize("question, key, value", [
    ("आपका product क्या है?", "product", "मोमबत्ती"), ("आपका product क्या है?", "product", "भुजिया"),
    ("अभी packaging किससे लेते हैं?", "supplier", "महावीर"), ("आपकी company का नाम क्या है?", "company", "अन्नपूर्णा"),
    ("अभी आप किस तरह की packaging use करते हैं?", "packaging_now", "सादी पन्नी")])
@pytest.mark.parametrize("end", ["", "।", " ।", "!", "।।"])
def test_a_short_answer_proves_its_note(question, key, value, end):
    notes = _notes(_call(f"H: {question}", f"C: {value}{end}"), **{key: ("told", 1, value)})
    assert key in notes.topics
    content = json.dumps({"facts": [{"topic": key, "value": value}], "products": []}, ensure_ascii=False)
    assert key in parse(content, _call(f"H: {question}"), f"{value}{end}", CFG, kind=answer_kind).topics


@pytest.mark.parametrize("said", ["नहीं।", "जी नहीं।", "नहीं", "No।"])
def test_a_plain_no_says_they_do_not_know(said):
    notes = _notes(_call("H: क्या आपको pouch का size पता है?", f"C: {said}"), size=("unsure", 1, ""))
    assert notes.topics["size"].status == "unsure"


@pytest.mark.parametrize("said, language", [("हिंदी में।", "hindi"), ("English में।", "english"), ("हिंदी में", "hindi")])
def test_a_language_is_asked_for(said, language):
    assert language_request(said) == language and answer_kind(said) == ""


@pytest.mark.parametrize("said, kind", [
    ("एक pouch पाँच रुपये।", "money"), ("rate होगा दस रुपए।", "money"), ("बस दो रुपये।", "money"), ("5 रुपये।", "money"),
    ("एक pouch पचास पैसे।", "money"), ("total दो लाख रुपये।", "money"), ("दस percent ऑफ।", "discount"),
    ("sample kit के एक सौ निन्यानवे रुपये।", None), ("बस ₹199 shipping charge लगता है।", None)])
def test_a_price_or_discount_is_caught_with_and_without_it(said, kind):
    assert guard_sentence(said, kit_amount=199)[1] == kind == guard_sentence(said.rstrip("।"), kit_amount=199)[1]


def test_the_kit_s_charge_is_put_right():
    for said in ("sample kit का shipping charge एक सौ उनसठ रुपये।", "sample kit का shipping charge एक सौ उनसठ रुपये"):
        assert "उनसठ" not in fix_shipping_amount(said, 199), said


@pytest.mark.parametrize("text, spoken", [
    ("हमारा MOQ है 1000.", "हमारा MOQ है एक हज़ार."), ("हमारा MOQ है 1000।", "हमारा MOQ है एक हज़ार।"), ("address 302.", "address तीन सौ दो."),
    ("size 2.5 kg है.", "size ढाई kg है."), ("version 2.0.", "version 2.0."), ("2.5.1", "2.5.1"), ("A1.", "A1.")])
def test_a_number_before_an_english_full_stop_is_spoken_in_words(text, spoken):
    assert speak_numbers_hindi(text) == spoken


def test_letters_with_two_spellings_that_look_the_same():
    """"यूज़" with ज़ as one character (speech recognition writes both): no rule knew it."""
    one = "अभी तो कुछ ऐसे packaging यू\u095b नहीं करते हम"
    two = "अभी तो कुछ ऐसे packaging यू\u091c\u093c नहीं करते हम"
    assert one != two and put_right(one) == two == put_right(two)
    assert plainly_tells(one) == plainly_tells(two) == {"packaging_now"}
    assert quote_in_turn(one, two) and quote_in_turn(two, one)


def test_the_rest():
    assert not spoke_hindi("Okay. Thank you। Please call me। Bye।")  # three English words with it are no Hindi sentence
    assert quote_in_turn("pouch मिल जाएगा आप बताइए", "जी, pouch मिल जाएगा। आप बताइए।")
    assert kit_place("sample kit कितने दिन में आएगी दिल्ली।") == kit_place("sample kit कितने दिन में आएगी दिल्ली") != None  # noqa: E711
    for said in ("delivery Siliguri में होती है ना", "delivery Siliguri में होती है ना।"):
        assert may_ask(said) == may_ask("delivery Siliguri में होती है ना"), said
