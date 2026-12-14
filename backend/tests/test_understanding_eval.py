"""Phase 3 (14 Dec 2026): tools/understanding_eval.py scores the rules, the shadow reading and the shadow policy on the
team's labels; only agreed labels count, and a meaning offered from labels version 2 is never read from an older one."""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

from app.config import get_settings
from app.db import SessionLocal
from app.models import Call, Lead, TeamLabel, TranscriptTurn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import understanding_eval as ue  # noqa: E402


def test_only_agreed_labels_count_and_old_labels_have_no_new_meanings():
    rows = [("turn:1", "Asha", json.dumps({"no_calls": True, "ending": True}), 1),            # v1: no "ending"
            ("turn:1", "Ravi", json.dumps({"no_calls": True, "ending": False, "v": 2}), 1),
            ("turn:2", "Asha", json.dumps({"busy_now": True, "v": 2}), 1),
            ("turn:2", "Ravi", json.dumps({"busy_now": False, "v": 2}), 1),
            ("turn:3", "Asha", json.dumps({"skip": True}), 1)]
    labels, split = ue.agreed_labels(rows)
    assert labels["turn:1"]["no_calls"] is True and labels["turn:1"]["ending"] is False  # only Ravi's v2 label speaks
    assert "busy_now" not in labels["turn:2"] and split["busy_now"] == 1
    assert "turn:3" not in labels


def test_scores_and_the_switch_rule():
    s = ue.score([(True, True), (True, False), (False, True), (False, False)])
    assert (s["tp"], s["false_alarms"], s["missed"], s["precision"], s["recall"]) == (1, 1, 1, 0.5, 0.5)
    rules = {"lines": 40, "positive": 6, "false_alarms": 2, "recall": 0.5, "precision": 0.6}
    assert ue.verdict("no_calls", rules, {**rules, "false_alarms": 0, "recall": 0.8}) == "MEETS THE RULE"
    assert ue.verdict("no_calls", rules, {**rules, "false_alarms": 3, "recall": 0.9}) == "BELOW THE RULES"
    assert ue.verdict("urgent", rules, {**rules, "lines": 10}).startswith("NOT ENOUGH LABELS")


def test_a_labelled_call_is_scored_from_the_database():
    with SessionLocal() as db:
        lead = Lead(name="Eval", phone=f"+9196{uuid.uuid4().int % 10**8:08d}")
        db.add(lead)
        db.flush()
        call = Call(uuid=str(uuid.uuid4()), lead_id=lead.id, status="completed", to_number=lead.phone)
        db.add(call)
        db.flush()
        db.add(TranscriptTurn(call_id=call.id, role="agent", text="क्या अभी 2 minute बात कर सकते हैं?"))
        turn = TranscriptTurn(call_id=call.id, role="user", text="आज call मत कीजिए, कल सुबह कीजिए")
        db.add(turn)
        db.flush()
        db.add(TeamLabel(kind="reading", item=f"turn:{turn.id}", call_id=call.id, labeller="Asha",
                         data={"callback": True, "no_calls": False, "v": 2}))
        db.commit()
    db_path = Path(get_settings().database_url.replace("sqlite:///", ""))
    report = ue.evaluate(db_path)
    held = report["parts"]["held_out"]
    assert held["no_calls"]["rules"]["false_alarms"] == 0   # the fixed rule: no Do-Not-Call for "not today"
    assert held["callback"]["rules"]["tp"] >= 1
