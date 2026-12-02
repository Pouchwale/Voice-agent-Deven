"""How the team lead finds mistakes, given to the call-review agent (2026-12-01). Review #12 had covered calls 103 and 104
on its own. Of 8 points compared, it had caught 4, half caught 2 (a question they had put right, and an explanation our own
Knowledge base forbids) and missed 2: a question that looked like a statement, and what it had no evidence for (when her
small sounds came, which products have no details)."""
from __future__ import annotations

import copy

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services.knowledge import (BUSINESS_KEYS, KB_KEYS, KB_SECTIONS, heer_text, product_details,
                                    render_business_knowledge)
from app.services.prompts import static_system_prompt
from app.services.review import agent as review
from app.services.review import evidence as ev
from app.services.review.lessons import LESSONS, METHOD, lessons_text
from app.services.review.prompts import (CUSTOMER_TURN_CATEGORIES, ISSUE_CATEGORIES, KNOWLEDGE_CAP, TECHNICAL_CATEGORIES,
                                         call_review_messages)
from app.services.settings_rules import validate_patch

NAMES = "Product: Makhana\n\nProduct: Tea\n\nProduct: Nuts & dry fruits\n"
FILLED = ("Product: Makhana\nLight, so 500 g needs a much bigger pouch than 500 g of tea.\nShelf life: 6 months\n\n"
          "Product: Tea\n\nProduct: Coffee\nShelf life:\n-\n\nProduct: Rice\n- 1 kg and 5 kg packs\n")


# ---------------------------------------------------------------- the Product details section
def test_there_are_13_sections_and_the_new_one_is_hers():
    assert len(KB_SECTIONS) == 13 and KB_KEYS.index("kb_product_details") == KB_KEYS.index("kb_products") + 1
    assert "kb_product_details" in BUSINESS_KEYS and DEFAULT_AGENT_SETTINGS["kb_product_details"] == ""


def test_only_products_with_details_count():
    text, names = product_details(FILLED)
    assert names == ["Tea", "Coffee"]  # (an empty label or a dash is no detail)
    assert "Product: Makhana" in text and "Shelf life: 6 months" in text and "Product: Rice\n- 1 kg and 5 kg packs" in text
    assert "Tea" not in text.replace("500 g of tea", "") and "Coffee" not in text
    assert product_details(NAMES) == ("", ["Makhana", "Tea", "Nuts & dry fruits"])
    assert product_details("") == ("", []) and product_details("Everything is food-grade.") == ("Everything is food-grade.", [])
    assert product_details(NAMES.replace("\n", "\r\n"))[1] == ["Makhana", "Tea", "Nuts & dry fruits"]


@pytest.mark.parametrize("line, kept", [
    ("Product: Makhana, 100 g fills a pouch of 18 x 25 cm", True),         # the details on the name's own line
    ("Product: Makhana needs a much bigger pouch than tea", True),
    ("product : Makhana", False), ("### Product: Makhana", False), ("Product: Ready-to-eat & ready-to-cook meals", False),
])
def test_details_on_the_same_line(line, kept):
    text, names = product_details(line)
    assert (bool(text), bool(names)) == (kept, not kept)


def test_a_general_note_above_the_products_stays():
    text, names = product_details("These are typical values, the final size comes from our team.\n\n" + NAMES)
    assert text == "These are typical values, the final size comes from our team." and len(names) == 3


def test_heer_never_sees_a_bare_name_and_the_review_agent_does():
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    assert "Product details" not in static_system_prompt(cfg, "outbound", None)
    before = static_system_prompt(cfg, "outbound", None)
    cfg["kb_product_details"] = NAMES
    assert static_system_prompt(cfg, "outbound", None) == before and heer_text(cfg, "kb_product_details") == ""
    judge = render_business_knowledge(cfg, for_agent=False)
    assert "No details yet (she was told nothing about these): Makhana, Tea, Nuts & dry fruits" in judge
    assert "kb_product_details" not in review.editable_fields(cfg)  # nothing to reword yet

    cfg["kb_product_details"] = FILLED
    hers = static_system_prompt(cfg, "outbound", None)
    assert "## Product details (use only those of the customer's own product, never another product's)" in hers
    assert "much bigger pouch than 500 g of tea" in hers and "Product: Tea" not in hers and "No details yet" not in hers
    judge = render_business_knowledge(cfg, for_agent=False)
    assert "much bigger pouch" in judge and "No details yet (she was told nothing about these): Tea, Coffee" in judge
    assert review.editable_fields(cfg)["kb_product_details"] == FILLED


def test_the_exact_address_is_still_only_for_the_review_agent():
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    cfg["kb_company"] += "\nExact address: 302 GIDC Phase 2, Mehsana."
    assert "302 GIDC" not in render_business_knowledge(cfg) and "302 GIDC" in render_business_knowledge(cfg, for_agent=False)


def test_the_boundaries_always_reach_the_review_agent():
    """10,475 of the old 12,000 characters were full: long product details would have cut off her boundaries."""
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    cfg["kb_product_details"] = "Product: Makhana\n" + "x" * 11900
    cfg["kb_boundaries"] = "Never pack ganja."
    assert len(render_business_knowledge(cfg, for_agent=False)) < KNOWLEDGE_CAP
    assert "Never pack ganja." in review.agent_brief(cfg)


def test_the_section_is_saved_like_every_other():
    assert validate_patch({"kb_product_details": NAMES})["kb_product_details"].startswith("Product: Makhana")


# ---------------------------------------------------------------- the lessons
def test_every_lesson_is_reported_in_a_way_our_code_checks():
    assert len({lesson.title for lesson in LESSONS}) == len(LESSONS) == 9
    for lesson in LESSONS:
        assert set(lesson.categories) <= set(ISSUE_CATEGORIES) - set(TECHNICAL_CATEGORIES) - {"other"}, lesson.title
        assert lesson.severity in (1, 2) and len(lesson.look_for) < 450  # (3 = it lost the customer: decided per call)


def test_the_judge_gets_them_and_the_way_the_team_lead_listens():
    system = call_review_messages("RUBRIC", "PouchWale", "TOLD", {"turns": []})[0]["content"]
    assert METHOD in system and lessons_text() in system and "every finding still needs its proof" in system
    assert system.index("# How our team lead finds mistakes") < system.index("# What a good listener takes in")
    for lesson in LESSONS:
        assert lesson.title in system
    assert "never judge its tone or emotion" in system  # (nothing it gets can show that)
    assert "gave a general answer to a question about details" in system and "the team's facts forbid explaining" in system
    assert len(lessons_text()) < 5500  # sent with every reviewed call


def test_the_teams_own_rubric_stays_as_it_is():
    assert "How our team lead" not in DEFAULT_AGENT_SETTINGS["review_rubric"]


CALL_103 = [("agent", "हम custom printed pouches बनाते हैं। आपकी company का नाम क्या है?"),
            ("user", "अच्छा अब पन्नी बनाते हैं।"),
            ("agent", "जी, समझ गई। क्या मैं आपकी company का नाम जान सकती हूँ?")]


def _pack(metrics: dict | None = None, turns=CALL_103) -> dict:
    rows = [{"role": r, "text": t, "offset_ms": i * 5000} for i, (r, t) in enumerate(turns)]
    return ev.build_evidence({"end_reason": "user_hangup", "metrics": metrics or {}}, rows, None)


def test_a_question_that_looks_like_a_statement_can_be_reported():
    """The finding review #12 missed: with the customer's line as its proof it stands, without it it doesn't."""
    issue = {"category": "ignored_question", "turn": "T3", "quote": "जी, समझ गई", "earlier": "T2",
             "earlier_quote": "पन्नी बनाते हैं", "severity": 2, "better": "जी नहीं, हम printed pouches बनाते हैं।",
             "why": "The customer asked whether we make it. Answer the point before the next question."}
    got = review.validate_call_review({"issues": [issue]}, _pack(), "TOLD")["issues"]
    assert len(got) == 1 and got[0]["earlier_text"] == "पन्नी बनाते हैं" and got[0]["severity"] == 2
    assert "ignored_question" in CUSTOMER_TURN_CATEGORIES
    assert review.validate_call_review({"issues": [{**issue, "earlier": None}]}, _pack(), "TOLD")["issues"] == []


# ---------------------------------------------------------------- when her small sounds came
def test_her_small_sounds_are_in_the_evidence():
    sounds = [{"at_ms": 3000, "kind": "while they talk", "word": "हम्म"},
              {"at_ms": 8000, "kind": "while she thinks", "word": "जी"},
              {"at_ms": 10000, "kind": "pause", "word": "", "pause_ms": 1900},
              {"at_ms": 30000, "kind": "before her answer", "word": "अच्छा"}]
    pack = _pack({"sounds": sounds})
    assert [(s["when"], s["word"], s["at"]) for s in pack["sounds"]] == [
        ("while they talk", "हम्म", "0:03"), ("while she thinks", "जी", "0:08"), ("before her answer", "अच्छा", "0:30")]
    facts = [f for f in pack["facts"] if f["type"] == "pause_after_filler"]
    assert len(facts) == 1 and facts[0]["turn"] == "T3" and '"जी"' in facts[0]["text"] and "1.9 s" in facts[0]["text"]


def test_a_short_pause_is_fine_and_older_calls_are_the_same():
    short = _pack({"sounds": [{"at_ms": 8000, "kind": "while she thinks", "word": "हम्म"},
                              {"at_ms": 9000, "kind": "pause", "word": "", "pause_ms": 900}]})
    assert not [f for f in short["facts"] if f["type"] == "pause_after_filler"]
    old = _pack({})
    assert "sounds" not in old and old == _pack({"sounds": []}) == _pack({"sounds": ["?", None]})
