"""NEXT_QUESTION_V1 (the brief's area 4, "dynamic next-best-question"; the user's go, 6 Dec: built switched off).

Before (and with the switch off): she asks the team's qualification questions in the team's order, skipping what is
already settled. On: the questions that decide the lead come first (product, the company name, quantity, timeline: the
user's order, 7 Dec: "Company name before quantity and timeline"), the rest keep the team's order; and once their whole
order is below the smallest order we make she asks no more detail questions, but still the company name ("still ask
company name").
"""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import call_memory
from app.services.session_plan import below_smallest_order, call_plan

MOQ_TEXT = ("MOQ: 1,000 pieces per design.\n- 500 to 999 pieces of a design: we can do it.\n"
            "Types with their own minimum: sachet, spout pouch\n- 1,000 pieces or fewer: our expert decides.")
CFG = {**DEFAULT_AGENT_SETTINGS, "kb_moq_orders": MOQ_TEXT}
HELLO = [{"role": "assistant", "content": "नमस्ते, मैं Heer बोल रही हूँ। आप किस product के लिए packaging ढूंढ रहे हैं?"}]


def _plan(text: str, on: bool, monkeypatch, cfg=CFG) -> call_memory.Plan:
    monkeypatch.setattr(get_settings(), "next_question_v1", on)
    return call_plan(HELLO, text, cfg)


def _order(plan: call_memory.Plan) -> list[str]:
    return [k for k in (plan.next, *plan.later) if k]


def test_off_by_default_the_team_order_is_kept(monkeypatch):
    assert get_settings().next_question_v1 is False
    plan = call_plan(HELLO, "chips के लिए pouch चाहिए", CFG)
    assert plan.next == "company"  # the team's second question (product is settled)
    team = [k for _, keys in call_memory.questions_for(CFG) for k in keys]
    got = _order(plan)
    assert got == [k for k in team if k in got]  # the team's order, nothing moved


def test_on_the_deciding_questions_come_first_and_the_rest_keep_the_team_order(monkeypatch):
    plan = _plan("chips के लिए pouch चाहिए", True, monkeypatch)
    got = _order(plan)
    assert got[:3] == ["company", "pieces", "date"]  # product is settled: the company name, quantity, the timeline
    off = _order(_plan("chips के लिए pouch चाहिए", False, monkeypatch))
    assert sorted(got) == sorted(off)  # the same questions, only reordered
    rest = [k for k in off if k not in ("company", "pieces", "date")]
    assert got[3:] == rest


def test_the_company_name_comes_before_quantity_and_timeline():
    """The user's decision, 7 Dec 2026."""
    order = call_memory.DECIDING_FIRST
    assert order.index("company") < order.index("pieces") < order.index("date")
    assert "company" not in call_memory.DETAIL_TOPICS  # ... and it is still asked below our smallest order


def test_on_a_settled_deciding_topic_is_not_asked_again(monkeypatch):
    got = _order(_plan("chips के लिए 2000 pieces चाहिए", True, monkeypatch))
    assert "pieces" not in got and got[:2] == ["company", "date"]


def test_on_below_our_smallest_order_no_detail_questions(monkeypatch):
    on = _order(_plan("chips के लिए 200 pieces चाहिए", True, monkeypatch))
    assert not set(on) & call_memory.DETAIL_TOPICS, on
    assert "company" in on  # the name is still worth having (nurture)
    off = _order(_plan("chips के लिए 200 pieces चाहिए", False, monkeypatch))
    assert set(off) & call_memory.DETAIL_TOPICS  # off: as before


@pytest.mark.parametrize("pieces,types,unclear,cfg,want", [
    ((200, 200), frozenset(), False, CFG, True),
    ((200, 600), frozenset(), False, CFG, False),           # the top of their range is one we make
    ((500, 500), frozenset(), False, CFG, False),           # exactly the smallest we make
    ((200, 200), frozenset(), True, CFG, False),            # the number is in doubt
    ((200, 200), frozenset({"sachet"}), False, CFG, False),  # a type with its own minimum: our expert decides
    ((200, 200), frozenset(), False, DEFAULT_AGENT_SETTINGS, False),  # no MOQ stated the usual way
    (None, frozenset(), False, CFG, False),                 # no quantity yet
])
def test_below_the_smallest_order_only_when_it_is_certain(pieces, types, unclear, cfg, want):
    assert below_smallest_order(pieces, types, unclear, cfg) is want


def test_the_plan_itself_reorders_and_skips_only_when_asked():
    base = call_memory.plan(CFG, HELLO, "हाँ जी", call_memory.EMPTY, kind=lambda t: "yes")
    same = call_memory.plan(CFG, HELLO, "हाँ जी", call_memory.EMPTY, kind=lambda t: "yes", first=(), skip=frozenset())
    assert base == same
    moved = call_memory.plan(CFG, HELLO, "हाँ जी", call_memory.EMPTY, kind=lambda t: "yes", first=("date",))
    assert moved.next == "date" and sorted(_order(moved)) == sorted(_order(base))
