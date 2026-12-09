"""SUPER wave 3, W3-2.1: the team's labelling page (services/labels.py, routers/labels.py, tools/eval_labels.py freeze).

Labels carry the labeller's name, never overwrite another person's label, never show another person's label or the
engine's answer, and become frozen sets in the evaluation-set registry: calls the rules were built on as "seen", every
other call "held out" (used for tuning: no)."""
from __future__ import annotations

import json
import uuid as uuidlib
from datetime import date

import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.models import Call, Outcome, TeamLabel, TranscriptTurn
from app.services import labels, lead_engine
from app.services.message_reading import OBJECTION_KINDS, ROLES
from tools import eval_labels

from .test_outcomes import _lead, api  # noqa: F401


def _call(lines: list[tuple[str, str]], *, metrics: dict | None = None) -> tuple[Call, list[int]]:
    lead = _lead("Label Lead")
    with SessionLocal() as db:
        call = Call(uuid=uuidlib.uuid4().hex, lead_id=lead.id, channel="phone", direction="outbound",
                    status="completed", metrics=metrics)
        db.add(call)
        db.flush()
        ids = []
        for i, (role, text) in enumerate(lines):
            t = TranscriptTurn(call_id=call.id, role=role, text=text, offset_ms=i * 1000)
            db.add(t)
            db.flush()
            ids.append(t.id)
        db.commit()
        db.refresh(call)
        return call, ids


CONV = [("agent", "नमस्ते, मैं तारा बोल रही हूँ।"), ("user", "हाँ बोलिए, rate क्या है?"),
        ("agent", "कितने pieces चाहिए?"), ("user", "मैंने बताया ना 2000, बहुत महंगा है आपका")]
TICKED = {"asks": True, "tells": False, "told": False, "cant_hear": False, "line_check": False, "no_calls": False,
          "budget": False, "objections": [], "role": "unknown"}


def test_each_person_sees_only_their_own_label_and_nobody_overwrites_another(api):
    call, ids = _call(CONV, metrics={"lead_engine": {"priority": "bde_now", "label": "BDE call now"}})
    line = ids[1]
    url = f"/api/labels/calls/{call.id}/lines/{line}"
    assert api.post(url, json={"by": "Asha", "reading": TICKED}).status_code == 200
    assert api.post(url, json={"by": "Ravi", "reading": {**TICKED, "asks": False, "tells": True}}).status_code == 200
    # Asha changes her mind: a new row; Ravi's row is untouched
    assert api.post(url, json={"by": "asha", "reading": {**TICKED, "objections": ["price"]}}).status_code == 200
    with SessionLocal() as db:
        rows = db.query(TeamLabel).filter(TeamLabel.turn_id == line).order_by(TeamLabel.id).all()
        assert [r.labeller for r in rows] == ["Asha", "Ravi", "asha"] and rows[1].data["tells"] is True
    asha = api.get(f"/api/labels/calls/{call.id}", params={"by": "Asha"}).json()
    got = next(x for x in asha["lines"] if x["turn_id"] == line)
    assert got["reading"]["objections"] == ["price"] and got["others"] == 1  # her newest; Ravi's only counted
    shown = json.dumps({k: v for k, v in asha.items() if k != "choices"})
    assert "bde_now" not in shown and "BDE call now" not in shown and asha["lead"] is None  # blind: no engine answer
    ravi = api.get(f"/api/labels/calls/{call.id}", params={"by": "Ravi"}).json()
    assert next(x for x in ravi["lines"] if x["turn_id"] == line)["reading"]["tells"] is True
    assert [x["before"] for x in asha["lines"]] == [CONV[0][1], CONV[2][1]]  # what she said just before each line


def test_a_label_needs_a_name_and_known_answers(api):
    call, ids = _call(CONV)
    url = f"/api/labels/calls/{call.id}/lines/{ids[1]}"
    assert api.post(url, json={"by": " ", "reading": TICKED}).status_code == 422
    assert api.post(url, json={"by": "Asha", "reading": {**TICKED, "objections": ["weather"]}}).status_code == 422
    assert api.post(url, json={"by": "Asha", "reading": {**TICKED, "role": "boss"}}).status_code == 422
    assert api.post(url, json={"by": "Asha", "transcript": {"text": "  "}}).status_code == 422
    assert api.post(f"/api/labels/calls/{call.id}/lines/{ids[0]}", json={"by": "Asha", "reading": TICKED}).status_code == 404
    other, other_ids = _call(CONV)
    assert api.post(f"/api/labels/calls/{call.id}/lines/{other_ids[1]}",
                    json={"by": "Asha", "reading": TICKED}).status_code == 404  # a line of another call
    assert api.post(f"/api/labels/calls/{call.id}/lead", json={"by": "Asha", "priority": "hot"}).status_code == 422
    assert api.get("/api/labels/calls/999999", params={"by": "Asha"}).status_code == 404


def test_the_choices_come_from_the_modules_that_use_the_answers():
    c = labels.choices()
    assert [o["value"] for o in c["objections"]] == list(OBJECTION_KINDS)
    assert [o["value"] for o in c["roles"]] == list(ROLES)
    assert [o["value"] for o in c["priorities"]] == list(lead_engine.PRIORITIES)
    assert {"asks", "told", "cant_hear", "no_calls", "line_check"} <= {t["value"] for t in c["ticks"]}


def test_lead_label_and_the_recorded_sales_result(api):
    call, _ = _call(CONV)
    with SessionLocal() as db:
        db.add(Outcome(lead_id=call.lead_id, stage="quote_sent", happened_on=date.today(), entered_by="Sales",
                       call_id=call.id))
        db.commit()
    assert api.post(f"/api/labels/calls/{call.id}/lead", json={"by": "Asha", "priority": "bde_now"}).status_code == 200
    got = api.get(f"/api/labels/calls/{call.id}", params={"by": "Asha"}).json()
    assert got["lead"] == {"priority": "bde_now", "outcome": "unknown"} and got["recorded_outcome"] == "quote_sent"
    listed = next(c for c in api.get("/api/labels/calls", params={"by": "Asha"}).json()["calls"] if c["id"] == call.id)
    assert listed["lead_labelled"] and listed["lines"] == 2
    withdrawn, _ = _call(CONV)  # a result entered by mistake and withdrawn: no recorded result any more
    with SessionLocal() as db:
        wrong = Outcome(lead_id=withdrawn.lead_id, stage="won", happened_on=date.today(), entered_by="Sales",
                        call_id=withdrawn.id)
        db.add(wrong)
        db.flush()
        db.add(Outcome(lead_id=withdrawn.lead_id, stage="withdrawn", happened_on=date.today(), entered_by="Sales",
                       corrects_id=wrong.id))
        db.commit()
    assert api.get(f"/api/labels/calls/{withdrawn.id}", params={"by": "Asha"}).json()["recorded_outcome"] is None


@pytest.fixture()
def stt_folder(tmp_path, monkeypatch):
    (tmp_path / "clips").mkdir()
    (tmp_path.parent / "secret.txt").write_text("not a clip", encoding="utf-8")  # where "../../secret.txt" would reach
    (tmp_path / "clips" / "line01.wav").write_bytes(b"RIFF....WAVEfake")
    (tmp_path / "lines.json").write_text(json.dumps({"vocabulary": [], "lines": [
        {"n": "1", "turn_id": "5", "call_id": "20", "heard_live": "Corfilm pouch", "clip": "line01.wav", "sec": "2.0"},
        {"n": "2", "turn_id": "6", "call_id": "20", "heard_live": "हाँ", "clip": "../../secret.txt", "sec": "1.0"}]}),
        encoding="utf-8")
    monkeypatch.setattr(get_settings(), "labels_stt_bench_dir", str(tmp_path))
    return tmp_path


def test_the_stt_bench_lines_are_the_first_transcript_task(api, stt_folder):
    got = api.get("/api/labels/stt", params={"by": "Asha"}).json()
    assert got["available"] and [x["heard"] for x in got["lines"]] == ["Corfilm pouch", "हाँ"]
    assert api.get("/api/labels/stt/1/audio").content.startswith(b"RIFF")
    assert api.get("/api/labels/stt/2/audio").status_code == 404  # a clip name can't leave the clips folder
    assert api.get("/api/labels/stt/9/audio").status_code == 404
    assert api.post("/api/labels/stt/1", json={"by": "Asha", "text": "3 side seal pouch"}).status_code == 200
    assert api.post("/api/labels/stt/9", json={"by": "Asha", "text": "x"}).status_code == 404
    mine = api.get("/api/labels/stt", params={"by": "Asha"}).json()["lines"][0]
    assert mine["label"] == {"text": "3 side seal pouch"}


def test_export_keeps_what_labellers_agree_on_and_splits_seen_from_held_out(api, monkeypatch, stt_folder):
    seen_call, seen_ids = _call(CONV)
    held_call, held_ids = _call(CONV)
    monkeypatch.setattr(labels, "SEEN_CALL_IDS", frozenset({seen_call.id}))
    for by, asks in (("Asha", True), ("Ravi", True)):
        api.post(f"/api/labels/calls/{held_call.id}/lines/{held_ids[3]}",
                 json={"by": by, "reading": {**TICKED, "asks": False, "told": True,
                                             "objections": ["price"] if by == "Asha" else []}})
        api.post(f"/api/labels/calls/{seen_call.id}/lines/{seen_ids[1]}", json={"by": by, "reading": {**TICKED, "asks": asks}})
    api.post(f"/api/labels/calls/{held_call.id}/lines/{held_ids[1]}", json={"by": "Asha", "transcript": {"text": "हाँ बोलिए, rate क्या है"}})
    api.post(f"/api/labels/calls/{held_call.id}/lead", json={"by": "Asha", "priority": "follow_up", "outcome": "lost"})
    api.post("/api/labels/stt/1", json={"by": "Ravi", "text": "3 side seal pouch"})
    with SessionLocal() as db:
        data = labels.export(db)
    held = [x for x in data["reading"]["held_out"] if x["call"] == held_call.id]
    assert len(held) == 1 and held[0]["labels"]["told"] is True and "objections" not in held[0]["labels"]
    assert held[0]["before"][-1] == {"role": "assistant", "content": CONV[2][1]} and held[0]["text"] == CONV[3][1]
    assert data["disagreements"]["reading.objections"] >= 1
    assert any(x["call"] == seen_call.id for x in data["reading"]["seen"])
    assert not any(x["call"] == seen_call.id for x in data["reading"]["held_out"])
    assert any(x["call"] == held_call.id and x["priority"] == "follow_up" for x in data["lead"]["held_out"])
    assert data["stt"]["1"] == "3 side seal pouch"  # the form stt_bench.py score --labels reads


def test_freeze_registers_held_out_sets_that_say_used_for_tuning_no(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"about": "test", "sets": []}), encoding="utf-8")
    data = {"reading": {"held_out": [{"text": "rate?", "before": [], "labels": {"asks": True}, "labelled_by": ["A"]}],
                        "seen": []},
            "transcript": {"held_out": [], "seen": []}, "lead": {"held_out": [], "seen": []}, "stt": {"1": "x"}}
    made = eval_labels.write_sets(data, tmp_path / "out", day="2026-12-05")
    entries = eval_labels.register(made, manifest)
    sets = {s["name"]: s for s in json.loads(manifest.read_text(encoding="utf-8"))["sets"]}
    held = sets["team-reading-held-out-2026-12-05"]
    assert held["status"] == "held_out" and held["used_for_tuning"] is False and held["private"] and held["sha256"]
    assert sets["team-stt-labels-2026-12-05"]["status"] == "seen" and len(entries) == 2
    with pytest.raises(ValueError):  # a name is never reused: a frozen set is never edited
        eval_labels.register(made, manifest)
