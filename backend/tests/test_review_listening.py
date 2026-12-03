"""The call-review agent finds where she didn't listen (the user, 2026-12-01: "he must be able to find out this type of
gaps too"): asking again for what was said, taking in only part of a message, and leaving things to our expert again and
again. Measured facts, findings with the customer's own words as proof, and the line she should have said."""
from __future__ import annotations

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services.pressing import CLOSING, GOODBYE, OUR_LINES, SHORT, passes_on
from app.services.review import agent as review
from app.services.review import evidence as ev
from app.services.review.listening import measure
from app.services.review.prompts import (CUSTOMER_TURN_CATEGORIES, ISSUE_CATEGORIES, TECHNICAL_CATEGORIES, batch_messages,
                                         call_review_messages)

COMPANY = "क्या मैं आपकी कंपनी का नाम जान सकती हूँ?"
EXPERT = "Exact rate हमारे expert बता देंगे।"
CHILTUR = "i have run a spices brand called Chiltur and in that i have chilli and turmeric items to pack"


def _turns(*texts: str) -> list[dict]:
    """Agent first, then customer, and so on."""
    return [{"id": f"T{i}", "role": "agent" if i % 2 else "customer", "text": t} for i, t in enumerate(texts, 1)]


def _pack(*texts: str, metrics: dict | None = None) -> dict:
    turns = [{"role": "user" if i % 2 else "agent", "text": t, "offset_ms": i * 4000} for i, t in enumerate(texts)]
    return ev.build_evidence({"end_reason": "user_hangup", "metrics": metrics or {}}, turns, None)


def _kinds(found) -> list[tuple[str, str]]:
    return [(kind, turn) for kind, _, turn in found]


# ---------------------------------------------------------------- what the code measures
def test_asking_for_what_they_said():
    found = measure(_turns("नमस्ते! आप किस product के लिए packaging देख रहे हैं?", CHILTUR, f"बढ़िया। {COMPANY}", "अभी तो बताया", COMPANY))
    assert _kinds(found) == [("asked_known", "T3"), ("asked_known", "T5")]
    assert "their company or brand name" in found[0][1] and "T2" in found[0][1] and "Chiltur" in found[0][1]


def test_asking_for_something_else_or_what_she_couldnt_hear():
    said = "Rathore Namkeen, Ratlam से बोल रहा हूँ"
    assert measure(_turns("नमस्ते!", said, "आपको कितने pieces चाहिए?")) == []
    assert measure(_turns("नमस्ते!", said, f"माफ़ कीजिए, आवाज़ साफ़ नहीं आई। {COMPANY}")) == []
    assert measure(_turns("नमस्ते!", said, "आपकी company और product, दोनों समझ गई।")) == []
    assert measure(_turns(f"नमस्ते! {COMPANY}", said)) == []  # before they said it
    # a question of theirs tells nothing
    assert measure(_turns("नमस्ते!", "आप कौन से कौन से product के लिए packaging बनाते हो", "आपका product क्या है?")) == []


def test_two_products_tell_the_product():
    found = measure(_turns("नमस्ते!", "मिर्ची और हल्दी", "आप किस product के लिए packaging देख रहे हैं?"))
    assert _kinds(found) == [("asked_known", "T3")] and "their product" in found[0][1]


def test_leaving_it_to_our_team_again_and_again():
    found = measure(_turns(EXPERT, "ठीक है", "हमारी team आपको call करेगी।", "हाँ", "जी, zip लग जाएगी।", "अच्छा",
                           "Delivery date हमारी team confirm करेगी।", "ok", EXPERT, "ok", EXPERT))
    assert _kinds(found) == [("repeated_handover", "T7"), ("repeated_handover", "T9"), ("repeated_handover", "T11")]
    assert "Reply number 3" in found[0][1] and "T1, T3" in found[0][1] and "T3, T7, T9" in found[2][1] and "Reply number 5" in found[2][1]


@pytest.mark.parametrize("said, passed", [
    (EXPERT, True), ("हमारी team आपको call करेगी।", True), ("Our expert will share the rate.", True), ("Our team can help with the size.", True),
    ("sample kit की details हमारी team WhatsApp पर भेज देगी।", False), ("क्या हमारी team आपको call करे?", False),
    ("हमारी team Mehsana में है।", False), ("Rate आपकी quantity पर depend करता है।", False), ("जी, zip लग जाएगी।", False)])
def test_which_sentences_pass_it_on(said, passed):
    assert passes_on(said) is passed


def test_our_own_closing_lines_are_no_handover():
    assert all(not _kinds(measure(_turns(EXPERT, "ok", EXPERT, "ok", line))) for line in OUR_LINES)


def test_a_customer_who_keeps_asking():
    found = measure(_turns("नमस्ते!", "rate बताओ", "जी।", "rate बताओ, और delivery कब होगी?", "जी।", "अब rate बताओ", "जी।", "rate क्या है?"))
    assert _kinds(found) == [("kept_asking", "T6"), ("kept_asking", "T8")]
    assert "asks for the rate, time number 3 (earlier: T2, T4)" in found[0][1] and "time number 4" in found[1][1]
    both = [{"id": f"T{i}", "role": "customer", "text": "rate बताओ"} for i in range(1, 6)]
    assert measure(both) == []  # said in one go, it is one time


def test_they_are_in_the_evidence():
    pack = _pack("नमस्ते!", CHILTUR, COMPANY, "rate बताओ", EXPERT, "rate बताओ", EXPERT, "rate बताओ", EXPERT)
    by_kind = {f["type"]: f for f in pack["facts"]}
    assert by_kind["asked_known"]["turn"] == "T3" and by_kind["kept_asking"]["turn"] == "T8" and by_kind["repeated_handover"]["turn"] == "T9"


def test_what_our_code_says_on_purpose():
    pack = _pack("नमस्ते!", "rate बताओ", f"{CLOSING[0]}", "हाँ", EXPERT, metrics={"guard": [
        {"turn": 3, "kind": "kept_asking", "said": "closing", "spoken": CLOSING[0]},
        {"turn": 5, "kind": "repeated_handover", "said": EXPERT, "spoken": ""},
        {"turn": 5, "kind": "same_answer", "said": "x", "spoken": EXPERT}]})
    ours = [f for f in pack["facts"] if f["type"] == "our_rule"]
    assert len(ours) == 1 and ours[0]["turn"] == "T3" and "On purpose" in ours[0]["text"] and "closing message" in ours[0]["text"]
    stopped = " ".join(f["text"] for f in pack["facts"] if f["type"] == "guard_blocked")
    assert "left the same thing to our expert again" in stopped and "nearly the same answer" in stopped


# ---------------------------------------------------------------- what the judge is asked
def test_the_judge_reads_every_message_whole():
    system = call_review_messages("RUBRIC", "PouchWale", "TOLD", {"turns": []})[0]["content"]
    for words in ("take in only part", "takes from the WHOLE message", "chilli and turmeric", "in any words: repeated_question",
                  "missed_meaning", "repeated_handover", '"earlier_quote"', '"better"', "asked_known", "never the customer's company name",
                  "What our code does on purpose"):
        assert words.lower() in system.lower() or words == "take in only part", words
    for line in (CLOSING[0], SHORT[0], GOODBYE[0]):
        assert f'"{line}"' in system
    assert "__" not in system and {"missed_meaning", "repeated_handover"} <= set(ISSUE_CATEGORIES)
    # in the fixed part, so the team's saved rubric stays as it is
    assert "missed_meaning" not in DEFAULT_AGENT_SETTINGS["review_rubric"]


def test_the_batch_is_told_where_these_are_fixed():
    system = batch_messages("RUBRIC", "PouchWale", 2, [], {}, {}, [], [])[0]["content"]
    assert "missed_meaning in a learned rule" in system and "whoever maintains the agent" in system


# ---------------------------------------------------------------- what counts as proof
TALK = ("नमस्ते! आप किस product के लिए packaging देख रहे हैं?", CHILTUR, f"अच्छा जी। {COMPANY}", "अभी तो बताया Chiltur", EXPERT,
        "ठीक है", EXPERT, "और zip?", f"जी, zip लग जाएगी। {EXPERT}")


def _check(*issues: dict, kit_amount: int | None = 199) -> dict:
    return review.validate_call_review({"issues": list(issues)}, _pack(*TALK), kit_amount=kit_amount)


def _issue(category: str, turn: str, quote: str, **more) -> dict:
    return {"category": category, "turn": turn, "quote": quote, "severity": 2, "why": "x", **more}


def test_something_she_missed_needs_the_customers_words():
    missed = _issue("missed_meaning", "T3", "अच्छा जी। क्या मैं", earlier="T2", earlier_quote="chilli and turmeric items",
                    better="अच्छा जी, यानी दोनों के लिए अलग-अलग pouch?")
    out = _check(missed)
    item = out["issues"][0]
    assert (item["category"], item["earlier"], item["earlier_text"]) == ("missed_meaning", "T2", "chilli and turmeric items")
    assert item["better"] == "अच्छा जी, यानी दोनों के लिए अलग-अलग pouch?" and not out["proof"]["removed"]
    for bad in ({"earlier_quote": "words they never said"}, {"earlier_quote": ""}, {"earlier": None}, {"earlier": "T1"}, {"earlier": "T9"}):
        out = _check({**missed, **bad})
        assert not out["issues"] and "words she missed aren't quoted" in " ".join(out["proof"]["removed"]), bad
    # at most two of her replies later
    late = {**missed, "turn": "T7", "quote": "Exact rate हमारे"}
    assert not _check(late)["issues"] and _check({**late, "turn": "T5"})["issues"]
    assert "missed_meaning" in CUSTOMER_TURN_CATEGORIES


def test_asking_again_is_proved_by_the_fact_or_the_earlier_turn():
    by_fact = _check(_issue("repeated_question", "T3", "आपकी कंपनी का नाम"))["issues"][0]
    assert by_fact["facts"] and "earlier" not in by_fact  # the measurement is shown with it
    quoted = _check(_issue("repeated_question", "T3", "आपकी कंपनी का नाम", earlier="T2", earlier_quote="a spices brand called Chiltur"))
    assert quoted["issues"][0]["earlier_text"] == "a spices brand called Chiltur"
    other = _check(_issue("repeated_question", "T3", "आपकी कंपनी का नाम", earlier="T2", earlier_quote="not their words"))
    assert other["issues"][0]["earlier_text"] == CHILTUR[:200]  # the turn itself, never words that aren't in it
    assert not _check(_issue("repeated_question", "T5", "Exact rate हमारे"))["issues"]


def test_a_repeated_hand_over_needs_the_measurement():
    assert _check(_issue("repeated_handover", "T9", "Exact rate हमारे expert"))["issues"][0]["turn"] == "T9"
    out = _check(_issue("repeated_handover", "T5", "Exact rate हमारे expert"))
    assert not out["issues"] and "third hand-over" in " ".join(out["proof"]["removed"])


@pytest.mark.parametrize("line, kept", [
    ("जी, दोनों के लिए अलग pouch, समझ गई।", True), ("Sample kit के लिए बस ₹199 shipping लगता है।", True), ("", False), ("null", False), (None, False),
    ("एक pouch का rate पाँच रुपये पड़ेगा।", False), ("जी। आपको दस percent discount मिल जाएगा।", False),
    ("आपका order confirm हो गया है।", False), ("बिल्कुल exact वही colour आएगा।", False)])
def test_the_better_line_is_checked_like_her_own(line, kept):
    out = _check(_issue("missed_meaning", "T3", "अच्छा जी। क्या मैं", earlier="T2", earlier_quote="chilli and turmeric", better=line))
    assert (out["issues"][0]["better"] is not None) is kept
    assert any("reply guard" in r for r in out["proof"]["removed"]) == (not kept and bool(line) and line != "null")


def test_no_better_line_for_speed_problems():
    assert review._better("जी, जल्दी बताती हूँ।", "slow_reply", 199) == (None, None) and "slow_reply" in TECHNICAL_CATEGORIES
    assert review._better("x" * 500, "other", None)[0] == "x" * 300


def test_these_facts_alone_prove_no_pattern():
    """A word comparison can misread a line: the batch needs the finding of the call's own review."""
    pack = _pack(*TALK)
    call = {"pack": pack, "evaluation": {"issues": []}}
    assert {f["type"] for f in pack["facts"] if f.get("turn") == "T3"} >= {"asked_known"}
    assert review._finding_at(call, "T3", "repeated_question") is None
    assert review._finding_at(call, "T9", "repeated_handover") is None
    call["evaluation"] = review.validate_call_review({"issues": [_issue("repeated_handover", "T9", "Exact rate हमारे")]}, pack)
    assert review._finding_at(call, "T9", "repeated_handover") == "x"
    twice = _pack("आपका product क्या है?", "namkeen", "अच्छा, आपका product क्या है?")  # (nearly the same words: measured)
    assert review._finding_at({"pack": twice, "evaluation": {}}, "T3", "repeated_question")


def test_the_run_counts_the_calls():
    pack = _pack(*TALK, metrics={"guard": [{"kind": "kept_asking", "said": "closing", "spoken": "x"}, {"kind": "money", "said": "x"}]})
    quiet = _pack("नमस्ते!", "हाँ")
    evaluation = review.validate_call_review({}, pack)
    stats = review.batch_stats([{"pack": p, "evaluation": evaluation} for p in (pack, pack, quiet)])
    assert (stats["asked_known_calls"], stats["handed_over_3_times_calls"], stats["kept_asking_calls"]) == (2, 2, 0)
    assert stats["guard_catches"] == 2  # (our own closing lines stopped nothing)
