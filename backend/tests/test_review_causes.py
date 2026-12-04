"""Roadmap F3 (4 Dec 2026): a checked cause on every finding of the review agent, the judge sees all of Heer's
built-in rules, and the facts customers asked for go to a deduplicated data-request list for management.

The 2 Dec audit found: no cause on findings (28 of 32 "wrong information" findings had neither proof field), 0 of 5
"missing fact" claims checked, an "invented" claim accepted although the number was in what she was told (probe
fork4/probe_review_proof.py, case 2), and the judge seeing only 9,000 of the built-in rules' characters (41%). The AI
model is never asked anything here."""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.models import ActivityLog, DataRequest
from app.services.prompts import static_system_prompt
from app.services import agent_config
from app.services.review import agent as review
from app.services.review import causes
from app.services.review import data_requests as dr
from app.services.review import evidence as ev
from app.services.review.prompts import call_review_messages

from .test_review_agent import fresh  # noqa: F401  (a fixture used below)

TOLD = ("## Business knowledge (the facts the agent may tell customers)\n"
        "MOQ 1000 pieces per design. Delivery usually 25 days after artwork approval.\n"
        "Never explain why the minimum is what it is.\n"
        "## Built-in rules of the agent\nKeep every reply short: one or two sentences.")
LOCAL = ("127.0.0.1", 50000)


def _pack(customer: str = "ठीक है, और delivery कितने दिन में?",
          agent: str = "Delivery usually 25 दिन में होती है artwork approval के बाद।"):
    turns = [{"role": "agent", "text": "नमस्ते राहुल जी! मैं Pouch Wale से Heer बोल रही हूँ।", "offset_ms": 0},
             {"role": "user", "text": "हाँ बोलिए", "offset_ms": 4000},
             {"role": "agent", "text": "जी, हमारा MOQ 1000 pieces per design है।", "offset_ms": 6000},
             {"role": "user", "text": customer, "offset_ms": 10000},
             {"role": "agent", "text": agent, "offset_ms": 12000},
             {"role": "user", "text": "ok", "offset_ms": 16000}]
    return ev.build_evidence({"uuid": "u1", "direction": "outbound", "duration_sec": 20, "end_reason": "user_hangup"},
                             turns, None)


def _issues(raw_issues, pack=None, told=TOLD):
    out = review.validate_call_review({"issues": raw_issues}, pack or _pack(), told)
    return out["issues"], " ".join(out["proof"]["removed"])


# ---------------------------------------------------------------- invented, downgraded
def test_invented_claim_whose_number_she_was_told_is_dropped():
    """The audit's probe: "invented the MOQ" was kept although "MOQ 1000 pieces per design" is in what she was told."""
    issues, removed = _issues([{"category": "wrong_info", "turn": "T3", "quote": "MOQ 1000 pieces per design",
                                "not_in_kb": True, "cause": "invented", "severity": 3, "why": "invented the MOQ"}])
    assert issues == [] and "invented" in removed and "in what she was told" in removed
    # only the number in what she was told: still not invented
    pack = _pack(agent="जी, हमें कम से कम 1000 चाहिए होंगे।")
    issues, removed = _issues([{"category": "wrong_info", "turn": "T5", "quote": "कम से कम 1000 चाहिए होंगे",
                                "not_in_kb": True, "severity": 2, "why": "x"}], pack)
    assert issues == [] and "1000" in removed


def test_a_really_invented_fact_keeps_its_cause():
    pack = _pack(agent="जी, हम 300 pieces से भी बना देते हैं।")
    issues, _ = _issues([{"category": "wrong_info", "turn": "T5", "quote": "हम 300 pieces से भी बना देते हैं",
                          "not_in_kb": True, "cause": "invented", "severity": 3, "why": "MOQ is 1000"}], pack)
    assert [(i["category"], i["cause"], i["not_in_kb"]) for i in issues] == [("wrong_info", "invented", True)]


# ---------------------------------------------------------------- ignored, policy, checked against what she was told
def test_an_unverified_ignored_the_fact_is_rejected():
    """Roadmap F3 unit test: the validator rejects an unverified "ignored the fact"."""
    pack = _pack(customer="delivery कितने दिन में होगी?", agent="जी, यह हमारा expert आपको बता देगा।")
    raw = {"category": "ignored_question", "turn": "T5", "quote": "यह हमारा expert आपको बता देगा", "earlier": "T4",
           "cause": "ignored", "severity": 2, "why": "she had the delivery time"}
    issues, removed = _issues([raw], pack)
    assert [(i["category"], i["cause"]) for i in issues] == [("ignored_question", "unclear")]
    assert "cause \"ignored\"" in removed
    # a too_long finding (measured) with "ignored" and no rule quoted: kept, cause unclear, and the proof notes say why
    long_reply = "जी " + " ".join(["हम हर तरह के pouches बनाते हैं"] * 5)
    pack = _pack(agent=long_reply)
    issues, removed = _issues([{"category": "too_long", "turn": "T5", "quote": "हम हर तरह के pouches बनाते हैं",
                                "cause": "ignored", "severity": 1, "why": "long"}], pack)
    assert [(i["category"], i["cause"]) for i in issues] == [("too_long", "unclear")]
    assert "isn't quoted from what she was told" in removed
    # with the rule copied from what she was told it is kept as "ignored", and the rule is its proof
    issues, removed = _issues([{"category": "too_long", "turn": "T5", "quote": "हम हर तरह के pouches बनाते हैं",
                                "cause": "ignored", "kb_quote": "Keep every reply short: one or two sentences",
                                "severity": 1, "why": "long"}], pack)
    assert [(i["cause"], i["cause_proof"]) for i in issues] == [("ignored", "Keep every reply short: one or two sentences")]


def test_policy_blocks_needs_the_rule_quoted():
    pack = _pack(customer="MOQ इतना ज़्यादा क्यों है?", agent="जी, यह हमारा standard minimum है।")
    raw = {"category": "ignored_question", "turn": "T5", "quote": "यह हमारा standard minimum है", "earlier": "T4",
           "cause": "policy_blocks", "severity": 1, "why": "she couldn't say why"}
    issues, _ = _issues([raw], pack)
    assert [i["cause"] for i in issues] == ["unclear"]  # no rule quoted
    issues, _ = _issues([{**raw, "kb_quote": "Never explain why the minimum is what it is"}], pack)
    assert [(i["cause"], i["cause_proof"]) for i in issues] == [("policy_blocks",
                                                                 "Never explain why the minimum is what it is")]


# ---------------------------------------------------------------- code told her to hand over (D1 line ids)
def test_a_handover_our_code_asked_for_is_not_an_evasion():
    """A price question: our code hands it to the expert (session.needs_expert), so the cause is our code."""
    pack = _pack(customer="इसका rate क्या है?", agent="जी, rate हमारे expert आपको बताएंगे।")
    raw = {"category": "ignored_question", "turn": "T5", "quote": "rate हमारे expert आपको बताएंगे", "earlier": "T4",
           "cause": "ignored", "kb_quote": "MOQ 1000 pieces per design", "severity": 2, "why": "she dodged the price"}
    issues, removed = _issues([raw], pack)
    assert [(i["category"], i["cause"]) for i in issues] == [("ignored_question", "code_rule")]
    assert "expert" in issues[0]["cause_proof"] and "became code_rule" in removed
    # the same hand-over for a question our code does NOT hand over stays the model's (evasion), when proven
    pack = _pack(customer="delivery कितने दिन में होगी?", agent="जी, यह हमारे expert आपको बताएंगे।")
    raw = {"category": "ignored_question", "turn": "T5", "quote": "यह हमारे expert आपको बताएंगे", "earlier": "T4",
           "cause": "ignored", "kb_quote": "Delivery usually 25 days after artwork approval", "severity": 2,
           "why": "she had the delivery time"}
    issues, _ = _issues([raw], pack)
    assert [(i["category"], i["cause"]) for i in issues] == [("ignored_question", "ignored")]
    # and code_rule claimed where no code acted becomes unclear
    issues, removed = _issues([{**raw, "cause": "code_rule", "kb_quote": None}], pack)
    assert issues[0]["cause"] == "unclear" and "no code rule acted" in removed


# ---------------------------------------------------------------- missing fact, checked for absence
def test_missing_fact_is_checked_against_what_she_was_told():
    pack = _pack(customer="आपका office कहाँ है?", agent="जी, यह मैं team से पूछकर बताती हूँ।")
    raw = {"category": "ignored_question", "turn": "T5", "quote": "यह मैं team से पूछकर बताती हूँ", "earlier": "T4",
           "cause": "missing_fact", "missing": "office address", "severity": 1, "why": "no address in the knowledge"}
    issues, _ = _issues([raw], pack)
    assert [(i["cause"], i["missing"]) for i in issues] == [("missing_fact", "office address")]
    # a "missing" fact whose words are in what she was told is not missing
    issues, removed = _issues([{**raw, "missing": "delivery days artwork approval"}], pack)
    assert issues[0]["cause"] == "unclear" and "is in what she was told" in removed
    # not named: unclear
    issues, removed = _issues([{**raw, "missing": None}], pack)
    assert issues[0]["cause"] == "unclear" and "isn't named" in removed


def test_every_finding_gets_a_cause():
    pack = _pack()
    slow = next((f["id"] for f in pack["facts"] if f["type"] == "slow_reply"), None)
    raws = [{"category": "pushy", "turn": "T3", "quote": "हमारा MOQ 1000 pieces per design", "severity": 1, "why": "x"},
            {"category": "misheard", "turn": "T5", "quote": "Delivery usually 25 दिन में", "severity": 1, "why": "x"},
            {"category": "talked_over", "turn": "T5", "quote": "", "facts": [slow] if slow else [], "severity": 1}]
    issues, _ = _issues(raws, pack)
    assert issues and all(i["cause"] in (*causes.CAUSES, causes.UNCLEAR) for i in issues)
    assert {(i["category"], i["cause"]) for i in issues} >= {("pushy", "unclear"), ("misheard", "speech_audio")}


def test_knowledge_gaps_she_had_are_marked():
    pack = _pack(customer="delivery कितने दिन में होगी?")
    out = review.validate_call_review({"knowledge_gaps": [
        {"turn": "T4", "quote": "delivery कितने दिन में होगी", "topic": "delivery days"},
        {"turn": "T4", "quote": "delivery कितने दिन में होगी", "topic": "express shipping cost"}]}, pack, TOLD)
    gaps = {g["topic"]: g for g in out["knowledge_gaps"]}
    assert "in_told" in gaps["delivery days"] and "in_told" not in gaps["express shipping cost"]


# ---------------------------------------------------------------- the full rules
def test_the_judge_sees_all_of_the_built_in_rules():
    cfg = dict(DEFAULT_AGENT_SETTINGS)
    core = review._core_rules(cfg)
    full = static_system_prompt(cfg, "outbound", "outbound")
    assert len(core) > 9000  # the old cut (41% on 2 Dec)
    last = [p for p in full.split("\n# ") if p.strip()][-1].strip()[-80:]
    assert last in core  # nothing cut off at the end
    system = call_review_messages("rubric", "PouchWale", review.agent_brief(cfg), {"turns": []})[0]["content"]
    assert last in system and all(f"{c} = " in system for c in causes.CAUSES)


# ---------------------------------------------------------------- the batch: causes no wording fixes
def _call(cause: str, n: int) -> dict:
    pack = _pack(customer="इसका rate क्या है?", agent="जी, rate हमारे expert आपको बताएंगे।")
    issue = {"category": "ignored_question", "turn": "T5", "quote": "rate हमारे expert आपको बताएंगे", "cause": cause,
             "why": "x", "severity": 2}
    return {"uuid": f"u{n}", "lead": "L", "created_at": None, "pack": pack, "evaluation": {"issues": [issue]}}


def test_a_pattern_our_code_caused_is_not_a_suggestion(fresh):
    raw = {"patterns": [{"id": "P1", "title": "Dodges the rate", "category": "ignored_question",
                         "evidence": [{"call": c, "turn": "T5", "quote": "rate हमारे expert आपको बताएंगे"}
                                      for c in ("C1", "C2")]}],
           "suggestions": [{"pattern": "P1", "field": "learned_rules", "operation": "append",
                            "value": "- Give the rate when asked.", "title": "Answer the rate"}]}
    cfg = dict(DEFAULT_AGENT_SETTINGS)
    report, sugg = review.validate_batch(raw, {"C1": _call("code_rule", 1), "C2": _call("code_rule", 2)}, cfg, 2, [])
    assert sugg == [] and "no settings change fixes" in " ".join(report["proof"]["removed"])
    assert {e["cause"] for e in report["patterns"][0]["evidence"]} == {"code_rule"}
    report, sugg = review.validate_batch(raw, {"C1": _call("ignored", 1), "C2": _call("code_rule", 2)}, cfg, 2, [])
    assert len(sugg) == 1  # one call where the model ignored a fact: wording can help


def test_batch_stats_count_the_causes():
    items = [{**_call("code_rule", 1), "evaluation": {"issues": [{"category": "pushy", "cause": "ignored"},
                                                                 {"category": "too_long"}],
                                                      "outcome": "neutral", "loss_cause": None}}]
    assert review.batch_stats(items)["finding_causes"] == {"ignored": 1, "unclear": 1}


# ---------------------------------------------------------------- the data-request list
def _clean_requests():
    with SessionLocal() as db:
        db.query(DataRequest).delete()
        db.commit()


def _gap_call(uuid: str, topic: str, at: str = "2026-12-04T10:00:00", in_told: bool = False) -> dict:
    gap = {"turn": "T4", "at": "0:10", "quote": "आपका office कहाँ है", "topic": topic}
    if in_told:
        gap["in_told"] = "line"
    return {"uuid": uuid, "lead": "L", "created_at": at, "pack": {"turns": []},
            "evaluation": {"issues": [], "knowledge_gaps": [gap]}}


def test_data_requests_are_deduplicated_and_reopen_when_asked_again():
    _clean_requests()
    try:
        out = dr.add_from_run(1, {"C1": _gap_call("u1", "Office address"), "C2": _gap_call("u2", "address of office"),
                                  "C3": _gap_call("u3", "delivery days", in_told=True)})
        assert out["new"] == 1
        rows = dr.list_requests()
        assert [(r["topic"], r["asks"], r["calls"]) for r in rows] == [("Office address", 2, ["u1", "u2"])]
        dr.add_from_run(2, {"C1": _gap_call("u1", "office address")})  # the same call reviewed again: no new ask
        assert dr.list_requests()[0]["asks"] == 2
        # a missing-fact finding counts too
        call = {"uuid": "u4", "lead": "L", "created_at": "2026-12-04T11:00:00", "pack": {"turns": []},
                "evaluation": {"issues": [{"cause": "missing_fact", "missing": "the office's address",
                                           "earlier_text": "office कहाँ है"}], "knowledge_gaps": []}}
        dr.add_from_run(3, {"C1": call})
        req = dr.list_requests()[0]
        assert req["asks"] == 3 and len(req["examples"]) == 3
        # answered, then asked on a later call: open again
        done = dr.set_status(req["id"], "answered", "Devendra", "added to the Company section")
        assert done["status"] == "answered" and done["decided_by"] == "Devendra"
        out = dr.add_from_run(4, {"C1": _gap_call("u5", "office address", at="2099-01-01T00:00:00")})
        assert out["reopened"] == 1 and dr.list_requests()[0]["status"] == "open"
        with SessionLocal() as db:
            assert db.scalars(select(ActivityLog).where(ActivityLog.action == "data_request.answered")).first()
    finally:
        _clean_requests()


def test_data_request_api_needs_a_name():
    from app.main import app
    _clean_requests()
    try:
        dr.add_from_run(1, {"C1": _gap_call("u1", "office address")})
        rid = dr.list_requests()[0]["id"]
        with TestClient(app, client=LOCAL) as c:
            assert c.get("/api/review/data-requests", params={"status": "open"}).json()[0]["id"] == rid
            assert c.post(f"/api/review/data-requests/{rid}", json={"status": "dismissed"}).status_code == 422
            assert c.post(f"/api/review/data-requests/{rid}", json={"status": "gone", "by": "A"}).status_code == 422
            r = c.post(f"/api/review/data-requests/{rid}", json={"status": "dismissed", "by": "Asha"})
            assert r.status_code == 200 and r.json()["status"] == "dismissed"
            assert c.post("/api/review/data-requests/999999", json={"status": "open", "by": "A"}).status_code == 404
    finally:
        _clean_requests()


# ---------------------------------------------------------------- a whole review run (scripted model)
def test_a_run_stores_causes_and_fills_the_data_requests(fresh, monkeypatch):
    """Roadmap F3 integration: a scripted judge names causes and a knowledge gap on two calls; the stored verdicts carry
    the checked causes, the batch stats count them, and the gap reaches the data-request list once, asked on 2 calls."""
    import asyncio

    from .test_review_agent import PITCH_QUOTE, FakeModel, _manual, _pitch_call

    judged: list[str] = []

    class Judge(FakeModel):
        async def __call__(self, model, messages, max_out, effort=None):
            if "conversation analyst" in messages[0]["content"]:
                judged.append(messages[0]["content"])
                return {"outcome": "neutral", "intent_lost": False, "verdict": "ok", "issues": [
                    {"category": "too_long", "turn": "T3", "quote": PITCH_QUOTE, "severity": 2, "why": "long",
                     "cause": "ignored"},  # no rule quoted: unclear
                    {"category": "too_long", "turn": "T3", "quote": PITCH_QUOTE, "severity": 1, "why": "dup"}],
                    "knowledge_gaps": [{"turn": "T4", "quote": "ठीक है बाद में देखेंगे", "topic": "Office timings"}]}, 50
            return await super().__call__(model, messages, max_out, effort)

    _clean_requests()
    try:
        monkeypatch.setattr(review, "_ask_json", Judge())
        for _ in range(2):
            _pitch_call()
        out = asyncio.run(_manual(2))
        assert out["status"] == "done"
        detail = review.run_detail(out["id"])
        assert all(i["cause"] == "unclear" for c in detail["calls"] for i in c["evaluation"]["issues"])
        assert detail["report"]["stats"]["finding_causes"] == {"unclear": 2}
        assert detail["report"]["data_requests"] == {"new": 1, "updated": 0, "reopened": 0}
        [req] = dr.list_requests("open")
        assert req["topic"] == "Office timings" and req["asks"] == 2 and req["last_run_id"] == out["id"]
        # the judge was given every cause and the end of the built-in rules (nothing cut off)
        last = review._core_rules(agent_config.load_agent_settings())[-80:]
        assert judged and all("code_rule = " in s and last in s for s in judged)
    finally:
        _clean_requests()


def test_numbers_are_read_as_values_and_only_against_the_facts():
    """Found by F4's planted transcripts: "पाँच सौ" (500) was excused because "पाँच" and "सौ" are each somewhere in her
    rules, and the rules' example lines ("आपने पाँच सौ pouches की बात की थी") hold many numbers."""
    assert causes.numbers("MOQ पाँच सौ pieces") == {"500"}
    assert causes.numbers("एक हज़ार") == causes.numbers("1,000 pieces") == {"1000"}
    assert causes.numbers("one ninety nine rupees") == causes.numbers("₹199") == {"199"}
    assert causes.numbers("दो हज़ार पाँच सौ") == {"2500"} and causes.numbers("डेढ़ हज़ार") == {"1500"}
    told = (TOLD + "\nNumbers: write them as words (\"आपने पाँच सौ pouches की बात की थी\").\n"
            "## Lead-scoring rules\nHot: 500 pieces or more.")
    assert causes.claim_in_told("हमारा MOQ पाँच सौ pieces है", told) is None  # 500 is only in rules and examples
    assert "1000" in causes.claim_in_told("हमारा MOQ एक हज़ार है", told)
    assert "Built-in" not in causes.facts_part(told) and "MOQ 1000" in causes.facts_part(told)
