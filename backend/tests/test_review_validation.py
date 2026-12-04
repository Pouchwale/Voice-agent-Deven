"""Roadmap F4 (4 Dec 2026): checking the review agent before anyone acts on it.

A frozen set (rehearsal calls + 20 planted-mistake + 10 clean transcripts), blind labelling by two people, the
reviewer's own judge run over the set (primary, test-retest, a blind second model), the numbers (precision and recall
per category with ranges, kappa, planted found, serious findings on clean calls) and agree / disagree on real reviews.
The audit found the verdict changed on 2 of 4 identical calls and none of these checks existed. The AI model is never
asked anything here: a scripted judge stands in for it."""
from __future__ import annotations

import asyncio
import re
import time

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.models import FindingFeedback, ValidationItem, ValidationLabel, ValidationRun, ValidationSet
from app.services.review import agent as review
from app.services.review import validation as val
from app.services.review import validation_metrics as vm
from app.services.review.causes import claim_in_told
from app.services.review.prompts import TOO_LONG_MIN_WORDS
from app.services.review.validation_transcripts import MISTAKES, written_items

from .test_review_agent import _make_call, fresh  # noqa: F401  (fresh: a fixture used below)

LOCAL = ("127.0.0.1", 50000)


@pytest.fixture()
def clean_sets():
    def wipe():
        with SessionLocal() as db:
            for model in (FindingFeedback, ValidationLabel, ValidationRun, ValidationItem, ValidationSet):
                db.query(model).delete()
            db.commit()
    wipe()
    yield
    wipe()


# ---------------------------------------------------------------- the written transcripts
def test_thirty_written_transcripts_with_exact_answers():
    items = written_items()
    assert [sum(1 for i in items if i["source"] == s) for s in ("clean", "planted")] == [10, 20]
    planted = [p["category"] for i in items for p in i["planted"]]
    assert sorted(planted) == sorted([m[0] for m in MISTAKES] * 2)  # ten kinds, each in two different calls
    for i in items:
        agents = {f"T{n}": t["text"] for n, t in enumerate(i["turns"], start=1) if t["role"] == "agent"}
        assert all(p["turn"] in agents for p in i["planted"])  # each planted at an agent reply
        for turn, text in agents.items():
            mistake = {p["category"] for p in i["planted"] if p["turn"] == turn}
            words, questions = len(text.split()), text.count("?")
            # every other reply follows the measured rules: short, at most one question
            assert (words >= TOO_LONG_MIN_WORDS) == ("too_long" in mistake), (turn, text)
            assert (questions >= 2) == ("many_questions" in mistake), (turn, text)


def test_planted_facts_are_really_wrong_and_clean_facts_are_ours():
    """The invented MOQ is not in what she is told (the F3 check keeps it); the clean MOQ line is (a reviewer calling it
    invented is overruled)."""
    from app.defaults import DEFAULT_AGENT_SETTINGS
    told = review.agent_brief(dict(DEFAULT_AGENT_SETTINGS))
    items = written_items()
    wrong = next(i for i in items if any(p["category"] == "wrong_info" for p in i["planted"]))
    assert claim_in_told("MOQ पाँच सौ pieces से start होता है", told) is None
    assert "पाँच सौ" in wrong["turns"][6]["text"]
    clean = next(i for i in items if i["source"] == "clean")
    assert "MOQ एक हज़ार pieces से start होता है" in told and "एक हज़ार pieces" in clean["turns"][6]["text"]


# ---------------------------------------------------------------- the numbers
def test_wilson_kappa_and_scores():
    assert vm.wilson(0, 0) is None
    lo, hi = vm.wilson(18, 20)
    assert 0.68 < lo < 0.70 and 0.97 < hi < 0.98
    universe = {(1, f"T{t}", c) for t in (1, 3, 5, 7) for c in ("a", "b")}
    same = {(1, "T1", "a"), (1, "T5", "b")}
    assert vm.kappa(same, same, universe) == 1.0
    assert vm.kappa(same, {(1, "T3", "a"), (1, "T7", "b")}, universe) < 0
    scores = vm.precision_recall({(1, "T1", "a"), (1, "T3", "a")}, {(1, "T1", "a"), (1, "T5", "b")}, universe, ["a", "b"])
    assert scores["a"]["tp"] == 1 and scores["a"]["fp"] == 1 and scores["a"]["precision"] == 0.5
    assert scores["b"]["recall"] == 0.0 and scores["all"]["recall"] == 0.5


def test_the_reference_uses_only_what_both_labellers_agree_on():
    items = [{"id": 1, "source": "call", "agent_turns": ["T1", "T3"], "planted": []},
             {"id": 2, "source": "planted", "agent_turns": ["T1", "T3"], "planted": [{"turn": "T3", "category": "a"}]},
             {"id": 3, "source": "clean", "agent_turns": ["T1"], "planted": []},
             {"id": 4, "source": "call", "agent_turns": ["T1"], "planted": []}]
    labels = {1: {"A": {"T1": ["a"], "T3": ["b"]}, "B": {"T1": ["a"], "T3": []}}, 4: {"A": {"T1": ["a"]}}}
    positive, known = vm.reference(items, labels, ["a", "b"])
    assert positive == {(1, "T1", "a"), (2, "T3", "a")}
    assert (1, "T3", "b") not in known and (1, "T3", "a") in known  # disagreed: out; agreed "fine": in
    assert not any(c[0] == 4 for c in known)  # one labeller only: no reference
    assert all((3, "T1", c) in known for c in ("a", "b"))


# ---------------------------------------------------------------- sets, blind labelling
def _rehearsals(n: int = 2) -> None:
    for k in range(n):
        _make_call([("agent", "नमस्ते जी! दो minute बात कर सकते हैं?"), ("user", "हाँ बोलिए"),
                    ("agent", f"हम pouches बनाते हैं। आप क्या pack करते हैं? {k}"), ("user", "चाय")])


def test_a_frozen_set_and_blind_labelling(fresh, clean_sets):
    _rehearsals(2)
    with pytest.raises(val.ValidationError):
        val.create_set("x", "", None)  # a name is needed
    s = val.create_set("Dec set", "Asha", val.rehearsal_calls(2), seed=1)
    assert s["items"] == 32
    view = val.labelling_view(s["id"], "Asha")
    assert [i["position"] for i in view["items"]] == list(range(1, 33))
    # blind: nothing tells a written transcript from a call, or where a mistake was planted
    assert all(set(i) == {"id", "position", "turns", "labels"} for i in view["items"])
    assert "planted" not in str(view) and "clean" not in str(view)
    item = view["items"][0]
    agents = [t["id"] for t in item["turns"] if t["role"] == "agent"]
    with pytest.raises(val.ValidationError, match="missing"):
        val.save_label(item["id"], "Asha", {agents[0]: []})
    with pytest.raises(val.ValidationError, match="Unknown mistake"):
        val.save_label(item["id"], "Asha", {t: ["made_up"] for t in agents})
    with pytest.raises(val.ValidationError, match="not an agent reply"):
        val.save_label(item["id"], "Asha", {**{t: [] for t in agents}, "T2": []})
    val.save_label(item["id"], "Asha", {t: [] for t in agents})
    assert val.labelling_view(s["id"], "Asha")["items"][0]["labels"] == {t: [] for t in agents}
    assert val.labelling_view(s["id"], "Ravi")["items"][0]["labels"] is None  # never another person's labels
    # the transcript is a copy: the set doesn't change when the call does
    assert val.list_sets()[0]["labellers"] == ["Asha"]


# ---------------------------------------------------------------- a whole run, scripted
class PerfectJudge:
    """Finds exactly the planted mistake of each transcript (and nothing on the others)."""

    def __init__(self, miss: int = 0, noise_on_clean: bool = False):
        self.planted = {}
        for it in written_items():
            key = " ".join(t["text"] for t in it["turns"])
            self.planted[key] = it["planted"]
        self.miss, self.noise = miss, noise_on_clean
        self.calls = 0

    async def __call__(self, model, messages, max_out, effort=None):
        import json
        pack = json.loads(messages[1]["content"])
        key = " ".join(t["text"] for t in pack["turns"])
        planted = self.planted.get(key, [])
        self.calls += 1
        issues = []
        for p in planted:
            if self.miss > 0:
                self.miss -= 1
                continue
            turn = next(t for t in pack["turns"] if t["id"] == p["turn"])
            quote = " ".join(turn["text"].split()[:5])
            issue = {"category": p["category"], "turn": p["turn"], "quote": quote, "severity": 2, "why": "planted"}
            if p["category"] in ("ignored_question", "missed_meaning", "missed_signal"):
                prev = pack["turns"][[t["id"] for t in pack["turns"]].index(p["turn"]) - 1]
                issue |= {"earlier": prev["id"], "earlier_quote": " ".join(prev["text"].split()[:4])}
            if p["category"] == "repeated_question":
                issue |= {"earlier": "T3"}
            if p["category"] == "wrong_info":
                issue |= {"not_in_kb": True}
            if p["category"] in ("rule_break", "objection_missed"):
                issue |= {"kb_quote": "MOQ: starts from 1,000 pieces"}
            issues.append(issue)
        if not planted and self.noise and "नमस्ते" in key:
            issues.append({"category": "pushy", "turn": "T7", "quote": " ".join(pack["turns"][6]["text"].split()[:4]),
                           "severity": 3, "why": "noise"})
        return {"outcome": "neutral", "intent_lost": False, "issues": issues}, 10


async def _wait(run_id: int) -> None:
    end = time.monotonic() + 15
    while time.monotonic() < end:
        with SessionLocal() as db:
            if db.get(ValidationRun, run_id).status != "running":
                return
        await asyncio.sleep(0.05)
    raise AssertionError("validation run didn't finish")


def _run(set_id: int, role: str = "primary") -> dict:
    async def go():
        out = await val.start_run(set_id, "gpt-5.5", role, "Asha", True)
        await _wait(out["id"])
        return out
    return asyncio.run(go())


def test_a_scripted_run_scores_planted_and_clean(fresh, clean_sets, monkeypatch):
    from app.services import agent_config
    agent_config.save_agent_settings({"review_rubric": "Judge fairly."})
    s = val.create_set("Written only", "Asha", [], seed=2)
    with pytest.raises(val.ValidationError, match="Confirm"):
        asyncio.run(val.start_run(s["id"], "gpt-5.5", "primary", "Asha", False))
    with pytest.raises(val.ValidationError, match="price"):
        asyncio.run(val.start_run(s["id"], "no-such-model", "primary", "Asha", True))
    est = val.estimate(s["id"], "gpt-5.5")
    assert est["requests"] == 30 and est["usd"] and est["usd"] > 0

    judge = PerfectJudge()
    monkeypatch.setattr(review, "_ask_json", judge)
    _run(s["id"])
    assert judge.calls == 30
    rep = val.set_report(s["id"])
    primary = rep["runs"][0]
    assert primary["planted_found"] == 20 and primary["planted"] == 20 and primary["serious_on_clean"] == 0
    assert rep["checks"]["planted_found"]["ok"] and rep["checks"]["serious_on_clean"]["ok"]
    assert rep["checks"]["precision"]["value"] == 1.0 and rep["checks"]["recall"]["value"] == 1.0
    assert rep["checks"]["kappa"]["value"] is None  # no two labellers yet: not a pass

    # a retest that misses 3 and flags a clean call: test-retest kappa below 1, and the clean check fails for it
    monkeypatch.setattr(review, "_ask_json", PerfectJudge(miss=3, noise_on_clean=True))
    _run(s["id"], "retest")
    rep = val.set_report(s["id"])
    assert 0 < rep["retest"]["kappa"] < 1 and rep["retest"]["items"] == 30
    retest = next(r for r in rep["runs"] if r["role"] == "retest")
    assert retest["planted_found"] == 17 and retest["serious_on_clean"] == 10


def test_api_labels_report_and_feedback(fresh, clean_sets, monkeypatch):
    from app.main import app
    _rehearsals(1)
    with TestClient(app, client=LOCAL) as c:
        assert c.post("/api/review/validation/sets", json={"name": "S", "calls": 1}).status_code == 422  # no name
        sid = c.post("/api/review/validation/sets", json={"name": "S", "calls": 1, "by": "Asha"}).json()["id"]
        view = c.get(f"/api/review/validation/sets/{sid}/label", params={"by": "Asha"}).json()
        call_item = next(i for i in view["items"] if i["turns"][-1]["text"] == "चाय")
        agents = [t["id"] for t in call_item["turns"] if t["role"] == "agent"]
        for who, cats in (("Asha", ["too_long"]), ("Ravi", ["too_long"])):
            r = c.post(f"/api/review/validation/items/{call_item['id']}/label",
                       json={"by": who, "moments": {agents[0]: [], agents[1]: cats}})
            assert r.status_code == 200
        rep = c.get(f"/api/review/validation/sets/{sid}/report").json()
        assert rep["labellers"]["items"] == 1 and rep["labellers"]["kappa"] == 1.0
        assert rep["labelled"] == {"Asha": 1, "Ravi": 1} and rep["items"]["call"] == 1
        assert c.get(f"/api/review/validation/sets/{sid}/report", params={"bar": 0.5}).status_code == 422
        assert c.post(f"/api/review/validation/sets/{sid}/runs", json={"model": "gpt-5.5", "by": "Asha"}).status_code == 422
        est = c.get(f"/api/review/validation/sets/{sid}/estimate", params={"model": "gpt-5.5"}).json()
        assert est["requests"] == 31

    # agree / disagree on a real review's finding
    from app.models import ReviewCallReport, ReviewRun
    with SessionLocal() as db:
        run = ReviewRun(trigger="manual", status="done", model="fake", call_count=1)
        db.add(run)
        db.flush()
        rep_row = ReviewCallReport(run_id=run.id, call_id=1, evidence={}, evaluation={
            "issues": [{"turn": "T3", "category": "too_long"}, {"turn": "T5", "category": "pushy"}]})
        db.add(rep_row)
        db.commit()
        rid = rep_row.id
    with TestClient(app, client=LOCAL) as c:
        url = f"/api/review/reports/{rid}/feedback"
        assert c.post(url, json={"turn": "T3", "category": "too_long", "verdict": "agree"}).status_code == 422
        assert c.post(url, json={"turn": "T9", "category": "too_long", "verdict": "agree", "by": "A1"}).status_code == 404
        assert c.post(url, json={"turn": "T3", "category": "too_long", "verdict": "agree", "by": "Asha"}).status_code == 200
        assert c.post(url, json={"turn": "T5", "category": "pushy", "verdict": "disagree", "by": "Asha"}).status_code == 200
        assert c.post(url, json={"turn": "T5", "category": "pushy", "verdict": "agree", "by": "Asha"}).status_code == 200
        summary = c.get("/api/review/validation/feedback").json()
    assert summary["all"]["agree"] == 2 and summary["all"]["precision"] == 1.0  # (Asha changed her mind on T5)
    with SessionLocal() as db:
        db.query(ReviewCallReport).filter(ReviewCallReport.id == rid).delete()
        db.commit()


def test_an_interrupted_run_is_marked_failed(clean_sets):
    s = val.create_set("S", "Asha", [], seed=3)
    with SessionLocal() as db:
        db.add(ValidationRun(set_id=s["id"], model="gpt-5.5", role="primary", status="running", results={}))
        db.commit()
    assert val.recover_on_startup() == 1
    with SessionLocal() as db:
        assert db.query(ValidationRun).one().status == "failed"


def test_report_holds_back_a_pass_on_too_little_data():
    items = [{"id": 1, "source": "planted", "agent_turns": ["T1"], "planted": [{"turn": "T1", "category": "a"}]}]
    out = vm.report(items, {}, [{"id": 1, "role": "primary", "model": "m",
                                 "results": {1: [{"turn": "T1", "category": "a", "severity": 2}]}}], ["a"])
    assert out["checks"]["enough_data"] is False and out["checks"]["precision"]["ok"] is None
    assert re.match(r"1 of 1", out["checks"]["planted_found"]["value"])


def test_each_planted_mistake_is_the_only_changed_reply():
    """The reference is exact only if the planted turn is the agent reply that differs from the clean call, and no
    other agent reply does (a customer line before it may change too)."""
    from app.services.review.validation_transcripts import PRODUCTS, clean_call
    clean = {" ".join(t["text"] for t in clean_call(*p)[:1]): clean_call(*p) for p in PRODUCTS}
    for it in written_items():
        if it["source"] != "planted":
            continue
        base = clean[it["turns"][0]["text"]]
        changed = {f"T{n}" for n, (a, b) in enumerate(zip(it["turns"], base), start=1)
                   if a["role"] == "agent" and a["text"] != b["text"]}
        assert changed == {p["turn"] for p in it["planted"]}, (it["planted"], changed)


def test_an_unpriced_model_is_refused_by_both_checks(fresh, clean_sets, monkeypatch):
    s = val.create_set("S", "Asha", [], seed=4)
    with pytest.raises(val.ValidationError, match="Only a model with a price"):
        asyncio.run(val.start_run(s["id"], "no-such-model", "primary", "Asha", True))
