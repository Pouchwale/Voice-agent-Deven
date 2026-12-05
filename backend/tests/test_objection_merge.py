"""Integration (5 Dec 2026): CHAT_2 (11e98bf) and CHAT_1 (620a422) each built the OBJECTION_POLICY verdict. Both are
kept: objections_verdict picks the scorer by what it is given, and a run's two verdicts are combined the safe way."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import eval_labels as ev  # noqa: E402

GO, OFF, NM = "may go on", "stays off", ev.NOT_MEASURED


def _v(verdict: str, why: str = "x") -> dict:
    return {"OBJECTION_POLICY": {"verdict": verdict, "why": why}}


def test_either_scorer_saying_stays_off_keeps_the_policy_off():
    assert ev.combine_objection_verdicts(_v(GO, "scores"), _v(OFF, "lines"))["OBJECTION_POLICY"]["verdict"] == OFF
    assert ev.combine_objection_verdicts(_v(OFF), _v(GO))["OBJECTION_POLICY"]["verdict"] == OFF


def test_it_may_go_on_only_when_every_measured_scorer_agrees():
    assert ev.combine_objection_verdicts(_v(GO), _v(GO))["OBJECTION_POLICY"]["verdict"] == GO
    got = ev.combine_objection_verdicts(_v(NM, "no comparison"), _v(GO, "scores ok"))["OBJECTION_POLICY"]
    assert got["verdict"] == GO and "scores ok" in got["why"]


def test_nothing_measured_stays_not_measured_and_says_why():
    got = ev.combine_objection_verdicts(_v(NM, "needs 150"), _v(NM, "needs 150"))["OBJECTION_POLICY"]
    assert got["verdict"] == NM and got["why"] == "needs 150"


def test_each_scorer_gets_the_input_it_was_built_for():
    comparison = {"objections": {"lines_with_pushback": 160, "kinds": {"price": {"precision": 0.9},
                                                                        "moq": {"precision": 0.8}}}}
    assert ev.objections_verdict([comparison])["OBJECTION_POLICY"]["verdict"] == OFF  # CHAT_2's rule: moq 80% < 85%
    assert ev.objections_verdict([])["OBJECTION_POLICY"]["verdict"] == NM
    assert ev.objections_verdict(None)["OBJECTION_POLICY"]["verdict"] == NM


def test_a_paid_run_with_both_scorers_keeps_the_policy_off_when_the_line_comparison_says_so():
    """M3: the run's verdict uses both; CHAT_1's scores alone would say "may go on" here."""
    from tools import paid_run

    from .test_objection_scoring import GOOD

    names = [s.name for s in paid_run.RUNS["reading-held-out"].steps]
    lines_off = {"decisions": {}, "objections": {"lines_with_pushback": 160, "kinds": {"price": {"precision": 0.5}}}}
    scores = {k: v for k, v in GOOD.items() if k not in ("examples", "replies")}
    results = {n: {"objections": scores, "vs_labels": lines_off} for n in names}
    only_scores = paid_run.verdicts(paid_run.RUNS["reading-held-out"], {n: {"objections": scores} for n in names},
                                    {"steps": {}}, None)
    assert only_scores["OBJECTION_POLICY"]["verdict"] == GO
    both = paid_run.verdicts(paid_run.RUNS["reading-held-out"], results, {"steps": {}}, None)
    assert both["OBJECTION_POLICY"]["verdict"] == OFF, both
