"""SUPER wave 3, W3-2.3: results vs the team's held-out labels (tools/eval_labels.py, printed by tools/paid_run.py).

Every evaluation ends in the decision rule written in SUPER.md ("Decisions waiting"): a switch may go on only if the
numbers hold on HELD-OUT labels; NOT MEASURED while there are too few. The lead engine is compared with the team's
priority and with the real outcome as confusion tables."""
from __future__ import annotations

import json
import sqlite3
import uuid as uuidlib
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.models import Call, TeamLabel
from tools import eval_labels as ev
from tools import paid_run


def _labels(n_yes: int, key: str = "asks") -> list[dict]:
    return [{"text": f"line {i}", "before": [], "labels": {key: i < n_yes}} for i in range(n_yes + 5)]


def _repeat(p: float, r: float, rules_r: float = 0.5, key: str = "asks") -> dict:
    return {"reading": {key: {"precision": p, "recall": r}}, "rules": {key: {"precision": 0.7, "recall": rules_r}}}


def test_a_reading_switch_goes_on_only_when_every_repeat_holds_on_enough_held_out_lines():
    good = [_repeat(0.95, 0.9)] * 3
    assert ev.reading_verdicts(good, _labels(20))["READING_ASKS"]["verdict"] == "may go on"
    one_bad = [_repeat(0.95, 0.9), _repeat(0.85, 0.9), _repeat(0.95, 0.9)]
    assert ev.reading_verdicts(one_bad, _labels(20))["READING_ASKS"]["verdict"] == "stays off"
    worse_than_rules = [_repeat(0.95, 0.6, rules_r=0.7)] * 3
    assert ev.reading_verdicts(worse_than_rules, _labels(20))["READING_ASKS"]["verdict"] == "stays off"
    assert ev.reading_verdicts(good, _labels(19))["READING_ASKS"]["verdict"] == ev.NOT_MEASURED
    assert ev.reading_verdicts(good[:2], _labels(20))["READING_ASKS"]["verdict"] == ev.NOT_MEASURED
    assert ev.reading_verdicts(good, _labels(20), held_out=False)["READING_ASKS"]["verdict"] == ev.NOT_MEASURED
    # "don't call me" needs every one right
    nc = [_repeat(0.97, 0.9, key="no_calls")] * 3
    assert ev.reading_verdicts(nc, _labels(12, "no_calls"))["READING_NO_CALLS"]["verdict"] == "stays off"
    assert ev.reading_verdicts([_repeat(1.0, 0.9, key="no_calls")] * 3,
                               _labels(12, "no_calls"))["READING_NO_CALLS"]["verdict"] == "may go on"


def test_the_printed_rules_carry_the_numbers_the_verdicts_use():
    text = "\n".join(ev.rules_text())
    r = ev.RULES
    for needle in (f"{r['reading']['precision']:.0%}", f"at least {r['reading']['positives']} labelled",
                   f"{r['reading_no_calls']['precision']:.0%}", f"{r['lead']['agreement']:.0%}",
                   f"at least {r['lead']['calls']} held-out", f"{r['a4']['fact_check']:.0%}"):
        assert needle in text, needle


def _lead_rows(n: int, agree: int, bde_good: int, rest_good: int) -> list[dict]:
    rows = []
    for i in range(n):
        engine = "bde_now" if i % 2 == 0 else "follow_up"
        team = engine if i < agree else ("close" if engine == "bde_now" else "nurture")
        good = (i // 2 < bde_good) if engine == "bde_now" else (i // 2 < rest_good)
        rows.append({"call": i, "engine": engine, "team": team, "outcome": "quote_sent" if good else "lost",
                     "split": "held_out"})
    return rows


def test_the_lead_engine_vs_the_team_and_the_real_outcome():
    report = ev.lead_report(_lead_rows(30, agree=27, bde_good=10, rest_good=5))
    assert report["agree"] == 27 and report["engine_vs_team"]["bde_now"]["bde_now"] == 14
    assert report["engine_vs_team"]["follow_up"]["nurture"] == 2  # (rows 27, 29 disagree: engine follow_up)
    assert report["engine_vs_outcome"]["bde_now"] == {"lost": 5, "quote_sent": 10}
    assert report["verdict"]["lead engine priority"]["verdict"] == "trusted"
    assert ev.lead_report(_lead_rows(30, agree=20, bde_good=10, rest_good=5))["verdict"][
        "lead engine priority"]["verdict"] == "not trusted"  # 67% < 80%
    assert ev.lead_report(_lead_rows(30, agree=30, bde_good=2, rest_good=10))["verdict"][
        "lead engine priority"]["verdict"] == "not trusted"  # its "call now" leads did worse
    few = ev.lead_report(_lead_rows(29, agree=29, bde_good=10, rest_good=5))
    assert few["verdict"]["lead engine priority"]["verdict"] == ev.NOT_MEASURED
    seen = ev.lead_report([{**r, "split": "seen"} for r in _lead_rows(40, 40, 10, 5)])
    assert seen["held_out"] == 0 and seen["engine_vs_team"] == ev.NOT_MEASURED  # seen calls never decide


def test_lead_rows_come_from_the_labels_and_the_engine_stored_with_the_call(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.services import labels

    with SessionLocal() as db:
        call = Call(uuid=uuidlib.uuid4().hex, channel="phone", direction="outbound", status="completed",
                    metrics={"lead_engine": {"priority": "bde_now"}})
        old = Call(uuid=uuidlib.uuid4().hex, channel="phone", direction="outbound", status="completed")
        db.add_all([call, old])
        db.flush()
        db.add_all([TeamLabel(kind="lead", item=f"call:{call.id}", call_id=call.id, labeller="Asha",
                              data={"priority": "follow_up", "outcome": "won"}),
                    TeamLabel(kind="lead", item=f"call:{old.id}", call_id=old.id, labeller="Asha",
                              data={"priority": "close", "outcome": "unknown"})])
        db.commit()
        ids = (call.id, old.id)
    src = Path(get_settings().database_url.removeprefix("sqlite:///"))  # (the tool copies it: through the backup API,
    rows = {r["call"]: r for r in ev.lead_rows_from(src)}                # so the rows still in the -wal file count)
    assert rows[ids[0]]["engine"] == "bde_now" and rows[ids[0]]["team"] == "follow_up" and rows[ids[0]]["outcome"] == "won"
    assert rows[ids[1]]["engine"] is None and rows[ids[1]]["outcome"] is None  # a call from before the engine
    assert all(r["split"] == labels.split_of(r["call"]) for r in rows.values())


def test_stt_keyterms_verdict_needs_labels_and_no_word_nobody_said():
    unlabelled = {"lines": 40, "labelled": 0, "configs": {"live": {"wer": "NOT MEASURED (no labels yet)"},
                                                          "vocabulary": {"wer": "NOT MEASURED (no labels yet)"}}}
    assert ev.stt_verdict(unlabelled)["STT_KEYTERMS"]["verdict"] == ev.NOT_MEASURED
    better = {"configs": {"live": {"wer": 0.20}, "vocabulary": {"wer": 0.18, "terms_not_in_live_output": 0}}}
    assert ev.stt_verdict(better)["STT_KEYTERMS"]["verdict"] == "may go on"
    inserts = {"configs": {"live": {"wer": 0.20}, "vocabulary": {"wer": 0.18, "terms_not_in_live_output": 4}}}
    assert ev.stt_verdict(inserts)["STT_KEYTERMS"]["verdict"] == "stays off"  # (the 5 Dec run: 4 terms put in)


def test_the_a4_verdict_compares_the_candidate_with_the_live_model_in_the_same_run():
    res = {"fact-check": {"fact_check": {"passed": 96, "total": 100}}, "reading": {"messages": 100, "unusable": 1},
           "replies": {"replies": {"gpt-4.1-mini": 900.0, "gpt-6-luna": 800.0}}}
    assert ev.a4_verdict(res, "gpt-4.1-mini", "gpt-6-luna")["A4 model switch"]["verdict"] == "may go on"
    slower = {**res, "replies": {"replies": {"gpt-4.1-mini": 800.0, "gpt-6-luna": 900.0}}}
    assert ev.a4_verdict(slower, "gpt-4.1-mini", "gpt-6-luna")["A4 model switch"]["verdict"] == "stays off"
    weak = {**res, "fact-check": {"fact_check": {"passed": 90, "total": 100}}}
    assert ev.a4_verdict(weak, "gpt-4.1-mini", "gpt-6-luna")["A4 model switch"]["verdict"] == "stays off"
    assert ev.a4_verdict({}, "gpt-4.1-mini", "gpt-6-luna")["A4 model switch"]["verdict"] == ev.NOT_MEASURED


def test_a_held_out_dry_run_reads_the_evaluators_own_numbers_and_prints_the_rule(tmp_path):
    """The real tool's printed recall / precision lines are what the verdict reads (a format change fails here)."""
    labels = tmp_path / "held.json"
    labels.write_text(json.dumps([{"text": "rate क्या है?", "before": [], "labels": {"asks": True}},
                                  {"text": "ठीक है", "before": [], "labels": {"asks": False}}], ensure_ascii=False),
                      encoding="utf-8")
    report = paid_run.execute(paid_run.RUNS["reading-held-out"], dry=True, budget_usd=None, approved_by=None, db=None,
                              model=None, proposal=None, labels_file=str(labels), resume=False, spending_file=None,
                              root=tmp_path / "runs")
    for step in ("reading-1", "reading-2", "reading-3"):
        got = report["results"][step]
        assert set(got["reading"]["asks"]) == {"recall", "precision"} and "asks" in got["rules"]
    assert report["verdicts"]["READING_ASKS"]["verdict"] == ev.NOT_MEASURED  # 1 yes-line, the rule needs 20
    assert "OBJECTION_POLICY" in report["verdicts"]
    assert "DRY RUN: fake answers" in (tmp_path / "runs" / "reading-held-out-dry" / "report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["objections", "lead-engine", "rehearsal-calls"])
def test_runs_with_nothing_to_send_still_say_what_decides(name, tmp_path, capsys):
    out = paid_run.execute(paid_run.RUNS[name], dry=True, budget_usd=None, approved_by=None, db=None, model=None,
                           proposal=None, labels_file=None, resume=False, spending_file=None, root=tmp_path)
    assert out["steps"] == {}
    if name == "objections":
        assert out["verdicts"]["OBJECTION_POLICY"]["verdict"] == ev.NOT_MEASURED
    assert "nothing to send" in capsys.readouterr().out


def test_report_command_on_a_database_without_labels_says_not_measured(tmp_path, capsys):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("create table calls (id integer primary key, uuid text, metrics text)")
    con.commit()
    con.close()
    assert ev.main.__name__ == "main"
    rows = ev.lead_rows_from(db)
    assert rows == [] and ev.lead_report(rows)["verdict"]["lead engine priority"]["verdict"] == ev.NOT_MEASURED
