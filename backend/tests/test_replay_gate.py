"""SUPER S3-3 (5 Dec 2026): the replay regression gate (tools/eval_replay_gate.py).

What the code decides on every customer turn (plan, kind of line, ending, the guard on her reply; the ledger and the
line outcomes at the end) is recorded with the code before a change and after it, and compared. The same code twice
gives no difference; a difference fails unless ops/replay-approved.json names it with a reason and who approved it; the
printed report never shows a customer's words. ops/deploy.ps1 runs it before anything live changes (also -DryRun).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from collections import namedtuple
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "tools"))
import eval_replay_gate as g  # noqa: E402

SECRET = "मेरा नंबर 98XXXX है और मसाला चाहिए"


def _write(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def _row(conv, turn, **decisions):
    return {"conv": conv, "turn": turn, "decisions": decisions}


def test_the_same_code_twice_gives_no_difference(tmp_path):
    """The written scenarios through this backend, each side in its own process (as the deploy runs it)."""
    r = subprocess.run([sys.executable, "-B", str(BACKEND / "tools" / "eval_replay_gate.py"), "gate", "--before",
                        str(BACKEND), "--after", str(BACKEND), "--out-dir", str(tmp_path)],
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 differences" in r.stdout and "REPLAY GATE PASSED" in r.stdout
    rows = [json.loads(x) for x in (tmp_path / "after.jsonl").read_text(encoding="utf-8").splitlines()]
    by = {(x["conv"], x["turn"]): x["decisions"] for x in rows}
    assert by[("s-guard", 1)]["guard"] and {c["kind"] for c in by[("s-guard", 1)]["guard"]} >= {"money", "order"}
    assert by[("s-no-calls", 1)]["ending"]["ok"] is True
    assert by[("s-order", 7)]["ending"]["ok"] is True and by[("s-order", 1)]["ending"]["ok"] is False
    # a question ("rate क्या रहेगा?") keeps the call going for a known reason, not an unsure one
    assert by[("s-order", 5)]["ending"]["ok"] is False and by[("s-order", 5)]["ending"]["unsure"] is False
    assert isinstance(by[("s-order", "end")]["ledger"], list)
    # how each sentence of her reply is said (W3-3.1): recorded with every reply, one fingerprint per sentence
    assert all(isinstance(d.get("spoken"), list) and d["spoken"] for d in by.values() if "guard" in d)
    assert len(by[("s-english", 1)]["spoken"]) == 3
    assert "error" not in json.dumps(rows) and g.ABSENT not in json.dumps([r["decisions"] for r in rows])


def test_a_changed_decision_is_a_difference_and_fails(tmp_path, capsys):
    before = _write(tmp_path / "b.jsonl", [_row("97", 3, ending={"ok": False}, plan={"next": "qty"}),
                                           _row("97", "end", ledger=[])])
    after = _write(tmp_path / "a.jsonl", [_row("97", 3, ending={"ok": True}, plan={"next": "qty"}),
                                          _row("97", "end", ledger=[])])
    assert g.compare(before, after, None) == 1
    out = capsys.readouterr().out
    assert "97 turn 3 ending" in out and "REPLAY GATE FAILED" in out and "plan" not in out.split("FAILED")[0]


def test_a_turn_only_one_side_has_is_a_difference(tmp_path):
    b = {("97", "3"): {"plan": 1}}
    a = {("97", "3"): {"plan": 1}, ("97", "5"): {"plan": 1}}
    assert g.differences(b, a) == [{"conv": "97", "turn": "5", "field": "turn", "before": "missing", "after": "present"}]


def test_an_approval_names_the_field_and_optionally_the_turn(tmp_path):
    before = _write(tmp_path / "b.jsonl", [_row("97", 3, ending=1, plan=1), _row("98", 4, ending=1, plan=1)])
    after = _write(tmp_path / "a.jsonl", [_row("97", 3, ending=2, plan=1), _row("98", 4, ending=2, plan=2)])
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"approved": [{"field": "ending", "reason": "B-x changes endings", "by": "Asha"},
                                           {"field": "plan", "conv": "98", "turn": 4, "reason": "one turn", "by": "Asha"}]}))
    assert g.compare(before, after, ok) == 0
    narrow = tmp_path / "narrow.json"
    narrow.write_text(json.dumps({"approved": [{"field": "ending", "conv": "97", "reason": "r", "by": "Asha"},
                                               {"field": "plan", "conv": "98", "turn": 4, "reason": "r", "by": "Asha"}]}))
    assert g.compare(before, after, narrow) == 1  # call 98's ending is not approved


def test_an_approval_without_a_reason_and_a_name_is_refused(tmp_path):
    f = tmp_path / "ok.json"
    f.write_text(json.dumps({"approved": [{"field": "*"}]}))
    with pytest.raises(ValueError):
        g.load_approved(f)


def test_the_report_never_prints_a_customer_line(tmp_path, capsys):
    before = _write(tmp_path / "b.jsonl", [_row("99", 2, kind={"asks": False})])
    after = _write(tmp_path / "a.jsonl", [_row("99", 2, kind={"asks": True})])
    g.compare(before, after, None)
    assert SECRET not in capsys.readouterr().out
    # the record itself holds no line either: only decisions keyed by conversation and turn
    assert set(json.loads(after.read_text(encoding="utf-8").splitlines()[0])) == {"conv", "turn", "decisions"}


def test_a_function_that_moved_to_another_module_is_still_found(monkeypatch):
    """Wave 2 splits session.py: call_plan may live in a new module, re-exported or not."""
    def call_plan(before, text, cfg):
        return None

    moved = types.ModuleType("app.services.turns")
    call_plan.__module__ = moved.__name__
    moved.call_plan = call_plan
    session = types.ModuleType("app.services.session")
    session.call_plan = call_plan  # (a re-export: found once, in the module that defines it)
    finder = g.Finder()
    monkeypatch.setattr(finder, "_modules", lambda: [session, moved])
    assert finder("call_plan") is call_plan and finder("no_such_thing") is None
    # a module that imported something else under the same name is not where the decision lives
    def other(*a):
        return "not the plan"

    other.__module__ = "app.services.order_size"
    shadow = types.ModuleType("app.services.session")
    shadow.call_plan = other
    finder = g.Finder()
    monkeypatch.setattr(finder, "_modules", lambda: [shadow, moved])
    assert finder("call_plan") is call_plan


def test_a_decision_that_now_raises_or_is_gone_is_recorded_as_such():
    def broken(text):
        raise KeyError("x")

    assert g.safely(broken, "हाँ") == {"error": "KeyError"}
    assert g.safely(None, "हाँ") == g.ABSENT


def test_values_compare_the_same_whenever_the_decision_is_the_same():
    Ending = namedtuple("Ending", "ok why")
    assert g.plain(Ending(True, "bye")) == {"ok": True, "why": "bye"}
    assert g.plain({"b": {3, 1, 2}, "a": (1, 2)}) == {"a": [1, 2], "b": [1, 2, 3]}
    words = {f"topic{i}" for i in range(12)}  # (strings: a set's order changes from one process to the next)
    assert g.plain(words) == sorted(words)
    assert list(g.plain({"b": 1, "a": 2})) == ["a", "b"]


def test_the_deploy_runs_the_gate_before_anything_live_changes():
    ps = (BACKEND.parent / "ops" / "deploy.ps1").read_text(encoding="utf-8")
    gate_at = ps.index("eval_replay_gate.py")
    assert gate_at < ps.index("if ($DryRun) {") < ps.rindex("/api/admin/drain")  # (the header names it too)
    assert "replay-approved.json" in ps and "throw \"Replay gate" in ps
    approved = json.loads((BACKEND.parent / "ops" / "replay-approved.json").read_text(encoding="utf-8"))
    assert all(r.get("reason") and r.get("by") for r in approved["approved"])


def test_what_she_says_is_compared_and_never_printed(tmp_path, monkeypatch, capsys):
    """W3-3.1: the text sent to the voice (speakable) is part of the record, as a fingerprint per sentence, so a change
    in how a reply is said (SPEAKABLE_ENGLISH_V1: an English sentence on a Hindi call) shows as a difference."""
    from app.defaults import DEFAULT_AGENT_SETTINGS
    from app.services import sarvam

    cfg = {**DEFAULT_AGENT_SETTINGS, "voice": "aparna_hi_customer", "language_code": "hi-IN"}  # (Heer's voice)
    reply = "Got it! I will schedule a call for you tomorrow between 9 to 5. ठीक है, कितने पीस चाहिए?"  # (call 23)
    monkeypatch.setattr(sarvam.settings, "speakable_english_v1", False)
    off = g._spoken(g.Finder(), reply, cfg)
    monkeypatch.setattr(sarvam.settings, "speakable_english_v1", True)
    on = g._spoken(g.Finder(), reply, cfg)
    assert len(off) == len(on) == 3
    assert off[1] != on[1] and off[0] == on[0] and off[2] == on[2]  # only the English sentence is said differently
    assert g._spoken(lambda name: None, reply, cfg) == g.ABSENT  # a release without speakable()
    before = _write(tmp_path / "b.jsonl", [_row("s-english", 1, spoken=off)])
    after = _write(tmp_path / "a.jsonl", [_row("s-english", 1, spoken=on)])
    assert [d["field"] for d in g.differences(g.load_record(before), g.load_record(after))] == ["spoken"]
    assert g.compare(before, after, None) == 1
    out = capsys.readouterr().out
    assert "spoken" in out and "schedule" not in out and "पीस" not in out


def test_a_rollback_is_never_stopped_by_the_gate():
    """W3-3.5: rollback.ps1 deploys an older release (-Release). The gate compares it with the live one; its differences
    are the ones approved on the way up, seen backwards, so they are shown but must not stop the way back."""
    ps = (BACKEND.parent / "ops" / "deploy.ps1").read_text(encoding="utf-8")
    block = ps[ps.index("eval_replay_gate.py"):ps.index("if ($DryRun) {")]
    assert "if (-not $Release) {" in block and block.index("if (-not $Release) {") < block.index("throw \"Replay gate")
    assert "rollback" in block.lower()
