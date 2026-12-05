"""Objection scoring (CHAT_2's request to CHAT_1, 5 Dec): the message reading's pushback, budget and role against the
team's labels. Free: no test here sends anything; the readings are written by hand, many of them deliberately wrong."""
from __future__ import annotations

import json
import sqlite3

import pytest

from app.services import objection_scoring as sc
from app.services.paid_runs import RULES
from tools import eval_labels as ev
from tools import message_reading_eval as mre
from tools import paid_run


def lab(*kinds, **more):
    return {"asks": False, "objections": sorted(kinds), "budget": False, "role": "unknown", **more}


def said(*kinds, budget="", role="unknown", quote="words"):
    return {"objections": [{"kind": k, "quote": f"{quote} {k}"} for k in kinds], "budget_words": budget,
            "role": role, "role_words": "मैं ही" if role != "unknown" else ""}


def line(call, turn, labels, reading, text="rate ज़्यादा है", reply=None):
    return {"call": call, "turn_id": turn, "text": text, "labels": labels, "reading": reading, "reply": reply}


def test_right_answers_score_full_marks():
    r = sc.score([line(1, 1, lab("price"), said("price")), line(1, 2, lab(), said()),
                  line(2, 3, lab("moq", "existing_supplier"), said("moq", "existing_supplier"))])
    assert r["micro"] == {"tp": 3, "fp": 0, "fn": 0, "precision": 1.0, "recall": 1.0, "f1": 1.0}
    assert r["detection"]["tp"] == 2 and r["detection"]["tn"] == 1
    assert r["category"]["share_same_kinds"] == 1.0 and not r["category"]["confusions"]


def test_deliberately_wrong_readings_are_counted_as_missed_wrong_and_wrong_kind():
    r = sc.score([
        line(1, 1, lab("price"), said()),                  # missed
        line(1, 2, lab(), said("trust")),                  # named wrongly (no pushback)
        line(2, 3, lab("moq"), said("price")),             # right line, wrong kind
        line(3, 4, lab("timeline"), said("timeline")),     # right
    ])
    k = r["kinds"]
    assert (k["price"]["tp"], k["price"]["fp"], k["price"]["fn"]) == (0, 1, 1)
    assert (k["moq"]["tp"], k["moq"]["fn"], k["moq"]["precision"]) == (0, 1, None)  # never named: n/a, not 0 %
    assert k["trust"]["precision"] == 0.0 and k["trust"]["recall"] is None  # nothing labelled: recall n/a
    assert k["timeline"]["f1"] == 1.0
    assert r["micro"] == sc.prf(1, 2, 2)
    assert r["detection"] == {**sc.prf(2, 1, 1), "tn": 0}  # line 3 found pushback, so the any-pushback row counts it
    assert r["category"]["confusions"] == {"moq -> price": 1} and r["category"]["same_kinds"] == 1
    assert [e["kind"] for e in r["examples"]["missed"]] == ["price", "moq"]
    assert r["examples"]["wrong_kind"][0] == {"call": 2, "turn_id": 3, "kind": "moq", "said_kind": "price",
                                              "customer_words": "rate ज़्यादा है", "reading_quote": "words price"}


def test_two_objections_on_one_line_and_the_same_kind_named_twice_are_not_double_counted():
    twice = {"objections": [{"kind": "price", "quote": "महंगा"}, {"kind": "price", "quote": "rate"}],
             "budget_words": "", "role": "unknown"}
    r = sc.score([line(1, 1, lab("price", "moq"), twice)])
    assert r["kinds"]["price"]["tp"] == 1 and r["kinds"]["price"]["fp"] == 0 and r["kinds"]["moq"]["fn"] == 1
    assert r["micro"]["tp"] + r["micro"]["fp"] == 1


def test_one_call_raising_the_same_pushback_on_three_lines_counts_once_per_call():
    r = sc.score([line(7, n, lab("price"), said("price" if n != 3 else "trust")) for n in (1, 2, 3)])
    assert r["kinds"]["price"]["tp"] == 2 and r["kinds"]["price"]["fn"] == 1  # per line
    assert (r["calls"]["tp"], r["calls"]["fp"], r["calls"]["fn"]) == (1, 1, 0)  # per call: price found, trust wrong


def test_no_objection_is_never_confused_with_not_evaluated():
    r = sc.score([
        line(1, 1, lab(), said()),                           # labelled: no pushback; none named -> true negative
        line(1, 2, None, said("price")),                     # no label
        line(1, 3, {"skip": True}, said("price")),           # skipped by the labellers
        line(1, 4, {"asks": True, "role": "unknown"}, said("price")),  # labellers disagree: field left out
        line(1, 5, lab("price"), None),                      # no usable reading
    ])
    assert r["lines"]["evaluated"] == 1 and r["lines"]["labelled_no_pushback"] == 1
    assert r["lines"]["not_evaluated"] == {"no label": 1, "skipped by the labellers": 1,
                                           "no pushback label (labellers disagree, or the set has none)": 1, "no usable reading": 1}
    assert r["detection"]["tn"] == 1 and r["micro"] == sc.prf(0, 0, 0)
    assert r["micro"]["precision"] is None and r["micro"]["recall"] is None and r["micro"]["f1"] is None


def test_budget_and_the_decision_maker_are_scored_as_their_own_rows():
    r = sc.score([
        line(1, 1, lab(budget=True, role="decides"), said(budget="50 हज़ार तक", role="decides")),
        line(1, 2, lab(budget=True, role="advises"), said(role="decides")),    # budget missed, role wrong
        line(1, 3, lab(budget=False, role="unknown"), said(budget="पैसे कम", role="advises")),  # both named wrongly
    ])
    assert (r["budget"]["tp"], r["budget"]["fp"], r["budget"]["fn"], r["budget"]["lines"]) == (1, 1, 1, 3)
    assert r["role"]["lines"] == 3
    assert (r["role"]["decides"]["tp"], r["role"]["decides"]["fp"], r["role"]["decides"]["fn"]) == (1, 1, 0)
    assert (r["role"]["advises"]["tp"], r["role"]["advises"]["fp"], r["role"]["advises"]["fn"]) == (0, 1, 1)


def test_her_replies_stay_not_evaluated_until_the_team_judges_them():
    cfg = {"objection_handling": "- Price too high / what is the rate: we match the market rate\n"}
    r = sc.score([line(1, 1, lab("price", "trust"), said("price"), reply="जी, rate market के हिसाब से है।"),
                  line(1, 2, lab("moq"), None, reply="MOQ 1000 है।")], cfg)  # (her reply needs no reading)
    rp = r["replies"]
    assert rp["pushback_labelled"] == 3 and rp["judged"] == 0 and rp["not_evaluated"] == 3
    assert rp["kinds_without_team_answer"] == ["moq", "trust"]
    assert rp["items"][0]["her_reply"].startswith("जी") and rp["items"][0]["team_answer"] is True
    judged = sc.score([line(1, 1, lab("price", "trust", reply_ok={"price": True, "trust": False}), said())])
    assert (judged["replies"]["judged"], judged["replies"]["ok"]) == (2, 1)
    assert sc.score([line(1, 1, lab("price"), said())])["replies"]["items"][0]["team_answer"] is None  # (no cfg)


def _repeat(price_fp: int, lines: int) -> dict:
    items = [line(1, n, lab("price"), said("price")) for n in range(lines)]
    items += [line(2, 1000 + n, lab(), said("price")) for n in range(price_fp)]
    return sc.score(items)


GOOD = _repeat(0, 150)


@pytest.mark.parametrize("repeats,held_out,want", [
    ([], True, "NOT MEASURED"),
    ([_repeat(0, 20)] * 3, True, "NOT MEASURED"),       # 20 pushback lines, the rule needs 150
    ([GOOD] * 3, False, "NOT MEASURED"),                # not held out
    ([GOOD, GOOD], True, "NOT MEASURED"),               # 2 of the reading's 3 repeats (a run stopped at its budget)
    ([GOOD, _repeat(40, 150), GOOD], True, "stays off"),  # one repeat: price 79 % precise
    ([_repeat(10, 150), GOOD, GOOD], True, "may go on"),  # 94 %, 100 %, 100 %
])
def test_the_policy_verdict_follows_the_rule(repeats, held_out, want):
    got = ev.objections_verdict(repeats, held_out=held_out)["OBJECTION_POLICY"]
    assert got["verdict"] == want, got
    if want == "stays off":
        assert "price" in got["why"] and "79%" in got["why"]


def test_the_rule_is_the_page_s_rule():
    assert RULES["objections"] == {"precision": 0.85, "lines": 150}


def _db(path):
    con = sqlite3.connect(path)
    con.execute("create table transcript_turns (id integer primary key, call_id int, role text, text text)")
    con.execute("create table agent_settings (id integer primary key, data text)")
    con.executemany("insert into transcript_turns values (?, ?, ?, ?)",
                    [(1, 9, "agent", "नमस्ते"), (2, 9, "user", "rate बहुत ज़्यादा है"), (3, 9, "agent", "जी, समझ सकती हूँ।"),
                     (4, 9, "user", "हम्म"), (5, 9, "user", "MOQ कम करो")])
    con.execute("insert into agent_settings (data) values (?)",
                (json.dumps({"objection_handling": "- MOQ / minimum quantity: we can start smaller\n"}),))
    con.commit()
    con.close()


def test_the_tool_scores_saved_readings_free_with_her_replies(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(mre, "openai_key", lambda env: pytest.fail("the free mode read a key"))
    monkeypatch.setattr(mre, "OpenAI", lambda **k: pytest.fail("the free mode made a client"))
    _db(tmp_path / "copy.db")
    saved = [line(9, 2, lab("price"), said("price"), text="rate बहुत ज़्यादा है"),
             line(9, 4, lab("moq"), said("price"), text="MOQ कम करो")]
    for s in saved:
        s.pop("reply")
    (tmp_path / "readings.json").write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    report = tmp_path / "objections.md"
    monkeypatch.setattr("sys.argv", ["x", "--score", str(tmp_path / "readings.json"), "--db", str(tmp_path / "copy.db"),
                                     "--objections-report", str(report)])
    mre.main()
    out = capsys.readouterr().out
    assert "objections price" in out and "taken for another: {'moq -> price': 1}" in out
    machine = json.loads(next(x for x in out.splitlines() if x.startswith("OBJECTION_SCORES "))[17:])
    assert machine["kinds"]["price"]["fp"] == 1 and "examples" not in machine and "items" not in machine["replies"]
    assert "ज़्यादा" not in next(x for x in out.splitlines() if x.startswith("OBJECTION_SCORES "))  # numbers only
    md = report.read_text(encoding="utf-8")
    assert "जी, समझ सकती हूँ।" in md and "| moq (named price) |" in md
    full = json.loads(report.with_suffix(".json").read_text(encoding="utf-8"))
    assert full["replies"]["items"][1]["her_reply"] is None  # (the customer spoke again before she did)
    assert full["replies"]["kinds_without_team_answer"] == ["price"]  # the copy's section answers MOQ only


def test_the_paid_run_kit_reads_the_scores_and_judges_the_policy(tmp_path):
    numbers = {k: v for k, v in _repeat(0, 150).items() if k not in ("examples", "replies")}
    (tmp_path / "reading-1.log").write_text("1 messages, 0 unusable readings\nreading asks recall 90% precision 95%\n"
                                            "OBJECTION_SCORES " + json.dumps(numbers) + "\n", encoding="utf-8")
    names = [s.name for s in paid_run.RUNS["reading-held-out"].steps]
    for name in names:
        (tmp_path / f"{name}.log").write_text((tmp_path / "reading-1.log").read_text(encoding="utf-8"), encoding="utf-8")
    got = paid_run.parse_results(tmp_path, {"steps": {n: {} for n in names}})
    assert got[names[0]]["objections"]["lines"]["with_pushback_labelled"] == 150
    verdict = paid_run.verdicts(paid_run.RUNS["reading-held-out"], got, {"steps": {}}, None)
    assert verdict["OBJECTION_POLICY"]["verdict"] == "may go on", verdict
    one = paid_run.verdicts(paid_run.RUNS["reading-held-out"], {names[0]: got[names[0]]}, {"steps": {}}, None)
    assert one["OBJECTION_POLICY"]["verdict"] == "NOT MEASURED"


def test_a_held_out_dry_run_prints_objection_scores_from_the_real_tool(tmp_path):
    """End to end on fake providers: the tool's own OBJECTION_SCORES line reaches the report (a format change fails)."""
    labels = tmp_path / "held.json"
    labels.write_text(json.dumps([{"call": 500, "turn_id": 1, "text": "rate बहुत ज़्यादा है", "before": [],
                                   "labels": lab("price")},
                                  {"call": 500, "turn_id": 2, "text": "ठीक है", "before": [], "labels": lab()}],
                                 ensure_ascii=False), encoding="utf-8")
    report = paid_run.execute(paid_run.RUNS["reading-held-out"], dry=True, budget_usd=None, approved_by=None, db=None,
                              model=None, proposal=None, labels_file=str(labels), resume=False, spending_file=None,
                              root=tmp_path / "runs")
    scored = [r["objections"] for r in report["results"].values() if r.get("objections")]
    assert len(scored) == len(paid_run.RUNS["reading-held-out"].steps)
    assert all(s["lines"]["total"] == 2 for s in scored)
    v = report["verdicts"]["OBJECTION_POLICY"]
    assert v["verdict"] == "NOT MEASURED" and "needs 150" in v["why"]
