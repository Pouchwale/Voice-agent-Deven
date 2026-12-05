"""SUPER S1-2 (5 Dec 2026): the lead engine, one priority and one next best action per call, decided by code.

Before: the next action was a free sentence by the after-call AI, and hot / warm / cold its guess. The engine applies the
business's own numbers (the knowledge base's MOQ and the pouch types with their own minimum) to what the call proved
(the sales profile). Every reason names the customer lines it rests on. Measurement only.
"""
from __future__ import annotations

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import lead_engine, sales_profile

from .test_line_dispositions import fakes  # noqa: F401  (an autouse fixture: the call's phone, AI and voice are fakes)

MOQ_TEXT = ("MOQ: 1,000 pieces per design.\n- 500 to 999 pieces of a design: we can do it.\n"
            "Types with their own minimum: sachet, spout pouch\n- 1,000 pieces or fewer: our expert decides.")
CFG = {**DEFAULT_AGENT_SETTINGS, "kb_moq_orders": MOQ_TEXT}


def _profile(lines: list[str], facts: list[dict] | None = None, ledger: list[dict] | None = None, **over):
    state = {"messages": [{"id": i, "text": t, "reading": {}} for i, t in enumerate(lines, 1)],
             "facts": facts or [], "ledger": ledger or [], "flags": {}, "why": {}}
    state.update(over)
    return sales_profile.build(state)


PRODUCT = {"topic": "product", "value": "chips", "status": "told", "line": 1, "source": "call_notes"}
PRICE_Q = {"id": 3, "text": "rate कितना होगा?", "topic": "rate", "kind": "expert", "status": "answered"}


def test_a_real_requirement_with_intent_goes_to_a_bde_now():
    p = _profile(["chips के लिए pouch", "मुझे 2000 pieces चाहिए", "rate कितना होगा?"], [PRODUCT], [PRICE_Q])
    d = lead_engine.decide(p, CFG)
    assert (d.status, d.priority, d.quantity_check) == ("qualified", "bde_now", "meets_moq")
    assert d.action.startswith("BDE to call with a quote for 2,000 pieces") and "chips" in d.action
    rules = {r.rule: r.lines for r in d.reasons}
    assert rules["meets_moq"] == (2,) and rules["intent"] == (3,)


def test_the_moq_comes_from_the_knowledge_base_not_the_code():
    p = _profile(["chips के लिए pouch", "मुझे 2000 pieces चाहिए", "rate कितना होगा?"], [PRODUCT], [PRICE_Q])
    higher = {**CFG, "kb_moq_orders": MOQ_TEXT.replace("1,000 pieces per", "5,000 pieces per").replace(
        "500 to 999", "2,500 to 4,999")}
    d = lead_engine.decide(p, higher)
    assert (d.quantity_check, d.priority) == ("below_minimum", "nurture")
    none = {**CFG, "kb_moq_orders": "We are flexible."}
    assert lead_engine.decide(p, none).quantity_check == "no_rule"


def test_under_the_moq_but_accepted_and_below_the_minimum():
    p = _profile(["chips", "700 pieces चाहिए", "rate?"], [PRODUCT], [PRICE_Q])
    assert lead_engine.decide(p, CFG).quantity_check == "accepted_below_moq"
    p = _profile(["chips", "200 pieces चाहिए", "sample kit भेज दो"], [PRODUCT])
    d = lead_engine.decide(p, CFG)
    assert (d.status, d.priority) == ("below_minimum", "nurture") and "sample kit" in d.action


def test_a_type_with_its_own_minimum_goes_to_the_expert():
    facts = [PRODUCT, {"topic": "type", "value": "spout", "status": "settled", "line": None, "source": "plan"}]
    p = _profile(["sauce", "spout pouch में 800 pieces चाहिए"], facts)
    d = lead_engine.decide(p, CFG)
    assert (d.quantity_check, d.priority) == ("special_type", "follow_up") and "expert" in d.action


def test_do_not_call_overrides_everything():
    p = _profile(["2000 pieces चाहिए", "मुझे call मत करना"], [PRODUCT], [PRICE_Q], flags={"no_calls": True},
                 why={"no_calls": {"line": 2}})
    d = lead_engine.decide(p, CFG)
    assert (d.priority, d.reasons[0].lines) == ("do_not_call", (2,))


def test_not_interested_closes_unless_they_show_intent():
    p = _profile(["अभी नहीं चाहिए"])
    p = sales_profile.build({"messages": [{"id": 1, "text": "अभी नहीं चाहिए", "reading": {"wants": "no"}}]})
    d = lead_engine.decide(p, CFG)
    assert (d.status, d.priority, d.reasons[-1].lines) == ("not_interested", "close", (1,))
    p = sales_profile.build({"messages": [{"id": 1, "text": "अभी नहीं चाहिए", "reading": {"wants": "no"}},
                                          {"id": 2, "text": "2000 pieces का rate?", "reading": {}}],
                             "facts": [PRODUCT], "ledger": [{**PRICE_Q, "id": 2}]})
    assert lead_engine.decide(p, CFG).priority == "bde_now"


def test_a_call_back_and_open_expert_questions_are_follow_ups():
    p = sales_profile.build({"messages": [{"id": 1, "text": "शाम को call कीजिए", "reading": {"wants": "later"}}]})
    d = lead_engine.decide(p, CFG)
    assert (d.priority, d.action) == ("follow_up", "Call back at the time they asked.")
    p = _profile(["delivery कब तक होगी?"], ledger=[{"id": 1, "text": "delivery कब तक होगी?", "topic": "date",
                                                       "kind": "expert", "status": "pending"}])
    d = lead_engine.decide(p, CFG)
    assert d.priority == "follow_up" and d.action == "Our expert to call about their requirement: answer their open questions."


def test_a_requirement_with_no_timing_is_a_follow_up_and_nothing_learnt_closes():
    pieces = {"topic": "pieces", "value": "2,000", "status": "settled", "line": None, "source": "plan"}
    d = lead_engine.decide(_profile(["chips", "2000 pieces"], [PRODUCT, pieces]), CFG)
    assert (d.priority, d.status) == ("follow_up", "open") and "when they need it" in d.action
    d = lead_engine.decide(_profile(["chips"], [PRODUCT]), CFG)  # a product, nothing more
    assert d.priority == "follow_up" and d.action == "Call again about packaging for chips: ask how many pieces and when they need it."
    d = lead_engine.decide(_profile(["हेलो?"]), CFG)
    assert (d.status, d.priority) == ("unknown", "close")


def test_the_plans_own_quantity_is_used_when_no_line_says_it_alone():
    """ "2000 pieces" answering her question is read by the plan (with her question), not by the line alone."""
    facts = [PRODUCT, {"topic": "pieces", "value": "2,000", "status": "settled", "line": None, "source": "plan"}]
    p = _profile(["chips", "2000 pieces", "rate?"], facts, [PRICE_Q])
    assert (p.get("quantity").low, p.get("quantity").high) == (2000, 2000)
    assert lead_engine.decide(p, CFG).priority == "bde_now"
    facts[1]["value"] = "2,000 to 3,000"
    assert (_profile(["chips"], facts).get("quantity").high) == 3000
    facts[1]["value"] = 'they said "डाल के आऊंगा ना तो भी बच जाएगा।"'  # (call 97: her question answered, no number)
    p = _profile(["chips", "डाल के आऊंगा ना तो भी बच जाएगा।"], facts)
    assert p.get("quantity").status == "unsure" and not p.known("quantity") and "quantity" in p.missing


def test_a_call_stores_the_engines_decision(monkeypatch):
    from .test_call_state import _joined_and_discarded
    from .test_line_dispositions import _metrics

    s = _joined_and_discarded("+919811300042", monkeypatch)
    got = _metrics(s.uuid)["lead_engine"]
    assert got["priority"] in lead_engine.PRIORITIES and got["action"] and got["label"] == lead_engine.LABELS[got["priority"]]


def test_a_product_never_named_still_goes_to_a_bde_who_asks_for_it():
    p = _profile(["मुझे 2000 pieces चाहिए", "rate कितना होगा?"], ledger=[{**PRICE_Q, "id": 2}])
    d = lead_engine.decide(p, CFG)
    assert d.priority == "bde_now" and d.action == "BDE to call with a quote for 2,000 pieces: ask what product it is for."
    whole = {"topic": "product", "value": "हाँ आ रही है।", "status": "told", "line": 1, "source": "plan"}
    p = _profile(["हाँ आ रही है।", "मुझे 2000 pieces चाहिए", "rate कितना होगा?"], [whole], [PRICE_Q])
    assert "आ रही" not in lead_engine.decide(p, CFG).action  # a whole answer is never shown as the product's name


def test_the_minimum_is_exact_at_its_edges():
    at = lambda n: lead_engine.decide(_profile(["chips", f"मुझे {n} pieces चाहिए"], [PRODUCT]), CFG).quantity_check
    assert (at(499), at(500), at(999), at(1000)) == ("below_minimum", "accepted_below_moq", "accepted_below_moq",
                                                     "meets_moq")


def test_what_is_still_to_learn_skips_what_they_told():
    date = {"topic": "date", "value": "next week", "status": "told", "line": 1, "source": "call_notes"}
    d = lead_engine.decide(_profile(["chips, next week चाहिए"], [PRODUCT, date]), CFG)
    assert d.action == "Call again about packaging for chips: ask how many pieces."


def test_the_decision_is_pure_and_serialisable():
    p = _profile(["chips के लिए pouch", "मुझे 2000 pieces चाहिए", "rate कितना होगा?"], [PRODUCT], [PRICE_Q])
    a, b = lead_engine.decide(p, CFG), lead_engine.decide(p, CFG)
    assert a == b and a.to_dict()["label"] == "BDE call now"
    assert set(lead_engine.LABELS) == set(lead_engine.PRIORITIES)
