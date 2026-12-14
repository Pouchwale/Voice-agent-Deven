"""Phase 3 (14 Dec 2026): the AI message reading covers every meaning the understanding is judged on (ending, call back
and when, busy now, urgency, buying interest, what a time is for), each yes proved by the customer's own words, and a
SHADOW policy (message_reading.arbiter) records what weighing both the rules and the reading would do. Nothing here acts
during a call."""
from __future__ import annotations

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import message_reading as mr

CFG = dict(DEFAULT_AGENT_SETTINGS)


def _answer(**over) -> dict:
    data = {"intents": ["tell"], "questions": [], "facts": [], "corrects": None, "wants": "talk", "wants_words": "",
            "cant_hear": False, "cant_hear_words": "", "objections": [], "budget_words": "", "role": "unknown",
            "role_words": "", "callback_when": "", "time_for": "none",
            **{k: False for k in mr._FLAGS}, **{f"{k}_words": "" for k in mr._FLAGS}}
    data.update(over)
    return data


def _hist(her: str) -> list[dict]:
    return [{"role": "assistant", "content": her}]


def test_the_request_asks_for_every_new_meaning_in_strict_json():
    req = mr.build_request(_hist("आपका product क्या है?"), "chips", CFG)
    schema = req["response_format"]["json_schema"]["schema"]
    for k in (*mr._FLAGS, *(f"{k}_words" for k in mr._FLAGS), "callback_when", "time_for"):
        assert k in schema["properties"] and k in schema["required"]
    assert set(schema["required"]) == set(schema["properties"])  # strict mode: every property is required
    prompt = req["messages"][0]["content"]
    assert "आज call मत कीजिए, कल सुबह कीजिए" in prompt and "नमकीन और मसाले" in prompt and "Season में बहुत busy" in prompt


def test_a_call_back_today_or_tomorrow_is_read_with_its_time():
    text = "आज call मत कीजिए, कल सुबह कीजिए"
    r = mr.check(_answer(wants="later", wants_words="आज call मत कीजिए", callback=True, callback_words="कल सुबह कीजिए",
                         callback_when="कल सुबह", time_for="call"), _hist("क्या अभी बात कर सकते हैं?"), text, CFG)
    assert r.callback and r.callback_when == "कल सुबह" and r.wants == "later"
    d = r.to_dict()
    assert mr.decision(d, "callback") and not mr.decision(d, "no_calls")


def test_every_yes_needs_the_customers_own_words():
    text = "हाँ, नमकीन और मसाले दोनों मैं रखता हूँ"
    r = mr.check(_answer(ending=True, ending_words="phone रखता हूँ", interest=True, interest_words="दोनों मैं रखता हूँ"),
                 _hist("आप कौन से products रखते हैं?"), text, CFG)
    assert not r.ending and "ending without their words" in r.dropped  # "phone रखता हूँ" was never said
    assert r.interest  # (its words are in the message; whether it IS interest is for the labels to judge)


def test_a_time_for_the_design_is_not_a_call_time():
    r = mr.check(_answer(intents=["answer"], time_for="design"), _hist("आपका design कब तक ready हो जाएगा?"),
                 "कल शाम 5 बजे तक", CFG)
    assert r.time_for == "design" and not mr.decision(r.to_dict(), "time_for_call")


def test_the_rules_side_reports_the_same_meanings():
    rules = mr.rules_view(_hist("आपका design कब तक ready हो जाएगा?"), "कल शाम 5 बजे तक")
    assert rules["time_for_call"] is False and rules["interest"] is None
    busy = mr.rules_view(_hist("क्या अभी बात कर सकते हैं?"), "अभी busy हूँ, कल call करना")
    assert busy["busy_now"] and not busy["no_calls"]
    season = mr.rules_view(_hist("आपको कब तक चाहिए?"), "Season में बहुत busy रहते हैं, इसलिए जल्दी चाहिए")
    assert season["urgent"] and not season["busy_now"]


@pytest.mark.parametrize("rules, reading, want", [
    # Do-Not-Call only when both say so
    ({"no_calls": True}, {"wants": "later", "callback": True}, {"no_calls": False, "callback": True}),
    ({"no_calls": True}, {"wants": "no_calls"}, {"no_calls": True}),
    ({"no_calls": False}, {"wants": "no_calls"}, {"no_calls": False}),
    # a goodbye only when both say so
    ({"ending": True}, {"ending": False}, {"ending": False}),
    ({"ending": True}, {"ending": True}, {"ending": True}),
    # busy only when the reading also sees busy or a call back
    ({"busy_now": True}, {"busy_now": False, "urgent": True}, {"busy_now": False}),
    ({"busy_now": True}, {"busy_now": True}, {"busy_now": True}),
    # an expert-call time only when the reading says the time is for a call
    ({"time_for_call": True}, {"time_for": "design"}, {"time_for_call": False}),
])
def test_the_shadow_policy(rules, reading, want):
    got = mr.arbiter(rules, {"intents": ["tell"], **reading})
    for k, v in want.items():
        assert got[k] is v, k


def test_without_a_reading_the_rules_decide_as_today():
    rules = {"no_calls": True, "ending": False, "busy_now": True, "callback": False, "time_for_call": False}
    assert mr.arbiter(rules, None) == rules


def test_the_comparison_names_each_new_disagreement():
    r = mr.check(_answer(urgent=True, urgent_words="जल्दी चाहिए"), _hist("आपको कब तक चाहिए?"),
                 "Season में बहुत busy रहते हैं, इसलिए जल्दी चाहिए", CFG)
    rules = {"busy_now": True, "urgent": False, "interest": None}
    differs = mr.compare(r, rules)
    assert differs["busy_now"] == {"reading": False, "rules": True} and differs["urgent"]["reading"] is True
    assert "interest" not in differs  # no rule decides it: nothing to compare


def test_the_newest_line_is_read_against_everything_the_call_settled():
    req = mr.build_request(_hist("और कितने pieces चाहिए?"), "नहीं, makhana नहीं, chips के लिए", CFG,
                           known=["product: makhana", "pieces: 5000"])
    asked = req["messages"][1]["content"]
    assert "Already settled in this call" in asked and "- product: makhana" in asked and "- pieces: 5000" in asked
    assert "in the light of the whole conversation" in req["messages"][0]["content"]
    plain = mr.build_request(_hist("और कितने pieces चाहिए?"), "5000", CFG)["messages"][1]["content"]
    assert "Already settled" not in plain  # nothing settled yet: nothing added
