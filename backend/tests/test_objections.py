"""SUPER S1-4 (5 Dec 2026): pushback, budget and the customer's role, read by roadmap C's message reading and checked by
code; the team's own answer to the pushback from the KB's "Objection answers", behind OBJECTION_POLICY (off).

Before: the objection tags existed only in the after-call analysis, and the team's objection answers sat in her prompt as
a whole section for her to match by herself. The AI is a fake here: nothing reaches a provider.
"""
from __future__ import annotations

from app.config import get_settings
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import message_reading as mr, objections, sales_profile

from .test_line_dispositions import fakes  # noqa: F401  (an autouse fixture: fake speech, voice and AI)
from .test_message_reading import TELLS, _session_with_reading

CFG = dict(DEFAULT_AGENT_SETTINGS)
TEXT = "आपका rate बहुत ज़्यादा है, हम अभी Sharma Packers से लेते हैं, वैसे decision मेरे partner का है"
HIST = [{"role": "assistant", "content": "आपका product क्या है?"}]


def _reading(**over) -> dict:
    return {**TELLS, "objections": [], "budget_words": "", "role": "unknown", "role_words": "", **over}


def test_code_keeps_only_pushback_budget_and_role_the_message_proves():
    got = mr.check(_reading(
        objections=[{"kind": "price", "quote": "आपका rate बहुत ज़्यादा है"},
                    {"kind": "existing_supplier", "quote": "हम अभी Sharma Packers से लेते हैं"},
                    {"kind": "quality", "quote": "print अच्छी नहीं होती"},      # not in the message
                    {"kind": "price", "quote": "rate बहुत ज़्यादा"},             # the same kind twice
                    {"kind": "smell", "quote": "rate"}],                          # not a kind
        budget_words="बजट दस हज़ार है", role="advises", role_words="decision मेरे partner का है"), HIST, TEXT, CFG)
    assert [(o.kind, o.quote) for o in got.objections] == [
        ("price", "आपका rate बहुत ज़्यादा है"), ("existing_supplier", "हम अभी Sharma Packers से लेते हैं")]
    assert got.budget_words == "" and "budget without their words" in got.dropped  # nothing about money was said
    assert (got.role, got.role_words) == ("advises", "decision मेरे partner का है")
    unproved = mr.check(_reading(role="decides", role_words="मैं ही owner हूँ"), HIST, TEXT, CFG)
    assert (unproved.role, unproved.role_words) == ("unknown", "")


def test_the_request_asks_for_them_in_a_strict_schema():
    req = mr.build_request(HIST, TEXT, CFG)
    schema = req["response_format"]["json_schema"]["schema"]
    assert {"objections", "budget_words", "role", "role_words"} <= set(schema["required"])
    assert schema["properties"]["objections"]["items"]["properties"]["kind"]["enum"] == list(mr.OBJECTION_KINDS)
    assert "A plain question" in req["messages"][0]["content"]  # ("rate कितना है?" is no pushback)


def test_the_teams_own_line_answers_each_kind():
    assert objections.answer_for("price", CFG)[0].startswith("Price too high")
    assert objections.answer_for("existing_supplier", CFG)[0].startswith("Already have a supplier")
    assert objections.answer_for("moq", CFG) and objections.answer_for("need_details", CFG)
    assert "trust" in objections.missing(CFG)  # the section has no line for it: reported, never invented
    note = objections.note(["price", "trust"], CFG)
    assert "about the price: Price too high" in note and "trust us" not in note  # (no line for trust: left out)
    assert objections.note(["trust"], CFG) is None and objections.note([], CFG) is None
    assert objections.note(["price"], {**CFG, "objection_handling": ""}) is None  # the team emptied the section


def test_the_profile_takes_them_from_the_reading():
    reading = mr.check(_reading(objections=[{"kind": "price", "quote": "आपका rate बहुत ज़्यादा है"}],
                                role="advises", role_words="decision मेरे partner का है"), HIST, TEXT, CFG).to_dict()
    p = sales_profile.build({"messages": [{"id": 3, "text": TEXT, "reading": {"message": {"reading": reading}}}]})
    assert [(o.kind, o.line, o.source) for o in p.objections] == [("price", 3, "reading")]
    role = p.get("decision_role")
    assert (role.value, role.line, role.quote) == ("someone else decides", 3, "decision मेरे partner का है")
    assert "budget" in p.missing


def test_her_reply_gets_the_teams_answer_only_with_the_switch(monkeypatch):
    raised = _reading(objections=[{"kind": "price", "quote": "आपका rate बहुत ज़्यादा है"}])
    _, off = _session_with_reading(monkeypatch, TEXT, raised, {})
    assert not any("pushing back" in n for n in off)  # off (the default): nothing she says changes
    monkeypatch.setattr(get_settings(), "objection_policy", True)
    s, on = _session_with_reading(monkeypatch, TEXT, raised, {})
    pushback = [n for n in on if "pushing back" in n]
    assert len(pushback) == 1 and "Price too high" in pushback[0]
    _, none = _session_with_reading(monkeypatch, TEXT, _reading(), {})
    assert not any("pushing back" in n for n in none)  # no pushback in the reading: no note


def test_a_call_records_what_it_heard_and_whether_the_team_answers_it():
    readings = {2: {"text": "x", "reading": {"objections": [{"kind": "price", "quote": "महंगा"},
                                                            {"kind": "trust", "quote": "भरोसा नहीं"}]}},
                5: {"text": "y", "reading": None}}
    assert objections.heard(readings, CFG) == [
        {"line": 2, "kind": "price", "quote": "महंगा", "team_answer": True},
        {"line": 2, "kind": "trust", "quote": "भरोसा नहीं", "team_answer": False}]
