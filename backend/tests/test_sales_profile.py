"""SUPER S1-1 (5 Dec 2026): the sales profile, one typed record per call of what the sales team needs, every value with
the customer's own line.

Before: the sales picture existed only as the after-call AI's opinion (qualification answers, a free-text next action),
tied to no line, so a wrong guess looked the same as a fact. The profile is built by code from the call's saved state:
numbers by order_size, never by an AI; a name never kept; a topic settled only because she asked twice is not an answer;
a line the customer corrected no longer counts. Measurement only: it changes nothing the call does.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

from app.services import call_memory, call_state, sales_profile

from .test_call_state import _joined_and_discarded, _saved
from .test_line_dispositions import _metrics, fakes  # noqa: F401  (fakes: an autouse fixture)


def _state(**over):
    base = {
        "messages": [
            {"id": 1, "text": "हाँ जी बोलिए", "reading": {}},
            {"id": 2, "text": "chips के लिए pouch चाहिए", "reading": {}},
            {"id": 3, "text": "मुझे 500 pieces चाहिए", "reading": {}},
            {"id": 4, "text": "नहीं नहीं, 2000 pieces चाहिए", "reading": {}},
            {"id": 5, "text": "हर महीने 3000 pouch लगते हैं", "reading": {}},
            {"id": 6, "text": "rate कितना होगा?", "reading": {}},
        ],
        "facts": [
            {"topic": "product", "value": "chips", "status": "told", "line": 2, "source": "call_notes"},
            {"topic": "supplier", "value": "Sharma Packers", "status": "told", "line": 2, "source": "call_notes"},
            {"topic": "size", "value": "", "status": "settled", "line": None, "source": "plan"},
            {"topic": "date", "value": "they said \"दस दिन में चाहिए\"", "status": "settled", "line": None,
             "source": "plan"},
            {"topic": "company", "value": "told", "status": "told", "line": 1, "source": "call_notes"},
            {"topic": "design_when", "value": "next week", "status": "earlier_dated", "line": 4,
             "source": "earlier_call:abc"},
        ],
        "plan_capped": ["size"],
        "flags": {"no_calls": False},
        "why": {},
        "ledger": [{"id": 6, "text": "rate कितना होगा?", "topic": "rate", "kind": "expert", "status": "pending"}],
    }
    base["messages"].append({"id": 7, "text": "दस दिन में चाहिए", "reading": {}})
    base.update(over)
    return base


def test_every_value_names_the_customer_line_it_came_from():
    p = sales_profile.build(_state())
    product, quantity, need_by = p.get("product"), p.get("quantity"), p.get("need_by")
    assert (product.value, product.line, product.quote, product.source) == (
        "chips", 2, "chips के लिए pouch चाहिए", "call_notes")
    # numbers are read by code, the newest line wins (a correction replaces the old number)
    assert (quantity.value, quantity.low, quantity.high, quantity.line, quantity.source) == (
        "2,000", 2000, 2000, 4, "order_size")
    # the plan shows their answer word for word: that is their line
    assert (need_by.value, need_by.line, need_by.status) == ("दस दिन में चाहिए", 7, "told")
    assert ("has a date", 7) in [(x.kind, x.line) for x in p.signals]
    assert (p.get("regular_volume").line, p.get("regular_volume").status) == (5, "told")


def test_a_name_is_never_kept_and_an_unanswered_topic_is_not_an_answer():
    p = sales_profile.build(_state())
    assert p.get("supplier").value == "named one (name not kept)"
    assert "Sharma" not in str(p.to_dict())
    assert p.get("size") is None and "size" in p.missing  # settled only because she asked it twice
    assert p.get("design_when") is None  # an earlier call's date may be stale: she asks again
    assert "company" not in {s.field for s in p.slots}  # a name says nothing about the sale


def test_buying_signals_and_open_questions_come_from_the_ledger():
    p = sales_profile.build(_state())
    kinds = [(s.kind, s.line) for s in p.signals]
    assert ("asked the price", 6) in kinds and ("gave a quantity", 4) in kinds and ("buys regularly", 5) in kinds
    assert p.open_questions == ({"line": 6, "text": "rate कितना होगा?", "topic": "rate", "kind": "expert"},)


def test_what_a_line_wants_gives_the_objection_and_the_call_back():
    st = _state()
    st["messages"][0]["reading"] = {"wants": "later"}
    st["messages"][1]["reading"] = {"message": {"reading": {"wants": "no", "intents": ["tell"]}}}  # roadmap C first
    st["messages"][1]["reading"]["wants"] = "talk"
    p = sales_profile.build(st)
    assert [(o.kind, o.line, o.source) for o in p.objections] == [
        ("call_later", 1, "line_reader"), ("not_interested", 2, "reading")]
    assert (p.get("callback").line, p.get("callback").status) == (1, "told")


def test_do_not_call_names_the_line_that_set_it():
    p = sales_profile.build(_state(flags={"no_calls": True}, why={"no_calls": {"line": 3, "source": "words", "turn": 2}}))
    assert p.do_not_call and [(o.kind, o.line, o.quote) for o in p.objections] == [
        ("do_not_call", 3, "मुझे 500 pieces चाहिए")]


def test_a_corrected_line_no_longer_counts():
    st = _state()
    st["messages"][6]["reading"] = {"message": {"reading": {"corrects": 2, "intents": ["correction"]}}}
    p = sales_profile.build(st)
    assert p.get("product").status == "corrected" and not p.known("product") and "product" in p.missing


def test_the_sample_kit_counts_only_when_they_bring_it_up_without_turning_it_down():
    st = _state()
    st["messages"].append({"id": 8, "text": "sample kit भेज दीजिए", "reading": {}})
    assert sales_profile.build(st).get("sample").line == 8
    st["messages"][-1]["reading"] = {"wants": "no"}
    assert sales_profile.build(st).get("sample") is None


def test_odd_data_never_raises():
    for bad in ({}, {"messages": None, "facts": [None, 3, {"topic": None}], "ledger": ["x"], "flags": "?"},
                {"messages": [{"id": None, "text": None}], "why": {"no_calls": 5}, "flags": {"no_calls": True}}):
        p = sales_profile.build(bad)
        assert isinstance(p.missing, tuple)
    assert sales_profile.summary_of({}) == {"filled": 0, "of": len(sales_profile.FIELDS), "objections": [],
                                            "signals": 0, "open_questions": 0}


def test_the_state_carries_the_profile_and_the_line_readers_wants():
    notes = call_memory.Memory({"product": call_memory.Known("told", "chips", 1)}, 1)
    s = SimpleNamespace(
        lines=[{"n": 1, "at_ms": 100, "what": "answered", "text": "chips के लिए, बाद में call कीजिए"}],
        speech_trace=[{"lines": [1]}], notes=notes,
        _plan=call_memory.Plan({"product": "chips", "pieces": ""}, {"pieces": 2}, None, ()),
        history=[], meant={("chips के लिए, बाद में call कीजिए", "आपका product?"): "later"}, ask_reads={},
        end_reads={}, no_calls=False, deletion_request=False, language_pref=None, mood=None, turns=1, cut_answer=None)
    before = copy.deepcopy(vars(s))
    st = call_state.project(s)
    assert vars(s) == before
    assert st.messages[0].reading == {"wants": "later"}  # keyed (line, her line before it): it used to be lost
    assert st.plan_capped == ("pieces",)
    fields = {x["field"]: x for x in st.sales["slots"]}
    assert fields["product"]["line"] == 1 and fields["callback"]["line"] == 1 and "quantity" not in fields
    assert [o["kind"] for o in st.sales["objections"]] == ["call_later"]


def test_a_call_saves_its_profile_and_its_counts(monkeypatch):
    s = _joined_and_discarded("+919811300041", monkeypatch)
    state, _ = _saved(s.uuid)
    fields = {x["field"]: x for x in state["sales"]["slots"]}
    assert (fields["quantity"]["value"], fields["quantity"]["line"]) == ("500", 2)
    assert fields["pouch_type"]["value"] and "zip" in fields["pouch_type"]["value"]
    summary = _metrics(s.uuid)["sales"]
    assert summary["filled"] >= 2 and summary["of"] == len(sales_profile.FIELDS) and "gave a quantity" not in summary
