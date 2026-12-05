"""SUPER S3-6 (5 Dec 2026): the launch gate. Each go-live criterion shows its value from stored data or NOT MEASURED,
and NOT MEASURED is never "met"; the gate is ready only when every criterion is met."""
from __future__ import annotations

import json
import uuid as uuidlib
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import Alert, Call, TranscriptTurn
from app.services import inbound_audio, launch_gate


def _db_call(tag: str, *, waits=(), stamp=None, lines=True, questions=None):
    with SessionLocal() as db:
        m = {"turns": 4, "user_words": 10, "agent_words": 20, "agent_audio_ms": 3000,
             "speech_trace": [{"heard_ms": w} for w in waits]}
        if lines:
            m["line_counts"] = {"answered": 3}
        if questions:
            m["questions"] = questions
        c = Call(uuid=f"lg-{tag}-{uuidlib.uuid4().hex[:6]}", status="completed", end_reason="user_hangup", metrics=m,
                 stamp=stamp)
        db.add(c)
        db.commit()
        return c.id


def _gate(ids, today=date(2026, 12, 5), since=None):
    with SessionLocal() as db:
        calls = [db.get(Call, i) for i in ids]
        return {it["key"]: it for it in launch_gate.compute(db, calls, today=today, since=since)["items"]}


def test_latency_is_judged_against_the_goals():
    fast = _db_call("fast", waits=[600, 800, 900, 1000, 1700])
    slow = _db_call("slow", waits=[1500, 2400, 2600])
    g = _gate([fast])
    assert g["latency_p50"]["value"] == 900 and g["latency_p50"]["status"] == "met"
    assert g["latency_p95"]["status"] == "met"
    g = _gate([fast, slow])  # pooled over every reply: P50 1500, P95 2600
    assert g["latency_p50"]["status"] == "not met" and g["latency_p95"]["status"] == "not met"


def test_what_no_record_supports_is_not_measured_and_never_met():
    old = _db_call("old", lines=False)
    g = _gate([old])
    for key in ("latency_p50", "stale_audio", "duplicate_replies", "questions_answered", "held_out"):
        assert g[key]["value"] == launch_gate.NM and g[key]["status"] == launch_gate.NM, key
    # a call from before releases were stamped could not record its lines (B1 came with the stamps): not a failure
    assert g["dispositions"]["value"] == launch_gate.NM and g["dispositions"]["status"] == launch_gate.NM
    assert g["compliance"]["status"] == "not met"  # nobody has signed
    assert _gate([])["latency_p50"]["status"] == launch_gate.NM


def test_the_retiring_model_fails_until_switched():
    a = _db_call("m1", stamp={"ai_model": "gpt-4.1-mini"})
    g = _gate([a])
    assert g["model_switched"]["status"] == "not met" and "40 days left" in g["model_switched"]["source"]
    _db_call("m2", stamp={"ai_model": "gpt-6-luna"})  # the newest call's stamp decides
    assert _gate([a])["model_switched"]["status"] == "met"


def test_questions_answered_and_a_delivered_alert():
    c = _db_call("q", questions={"pending": 1, "answered": 2, "handed_over": 1})
    assert _gate([c])["questions_answered"]["value"] == 0.75
    from app.db import utcnow

    with SessionLocal() as db:  # one that arrived, but before the gate's period
        db.add(Alert(kind="test", severity="info", text="Old test alert", channels="ntfy", delivered=True))
        db.commit()
    import time

    time.sleep(0.02)  # (times are stored to the millisecond)
    since = utcnow()  # (the gate looks at its own period)
    with SessionLocal() as db:
        db.add(Alert(kind="test", severity="info", text="Test alert", channels="ntfy", delivered=False,
                     error="ntfy: failed"))
        db.commit()
    assert _gate([c], since=since)["alert_delivered"]["status"] == launch_gate.NM  # tried, never arrived
    with SessionLocal() as db:
        db.add(Alert(kind="test", severity="info", text="Test alert", channels="ntfy", delivered=True))
        db.commit()
    assert _gate([c], since=since)["alert_delivered"]["status"] == "met"


def test_a_compliance_signoff_is_read_from_the_ops_file(tmp_path, monkeypatch):
    f = tmp_path / "launch-gate.json"
    f.write_text(json.dumps({"signoffs": {"compliance": {"by": "Asha", "on": "2026-12-20"}}}), encoding="utf-8")
    monkeypatch.setattr(launch_gate, "SIGNOFFS", f)
    c = _db_call("s")
    g = _gate([c])
    assert g["compliance"]["status"] == "met" and "Asha" in g["compliance"]["value"]
    real = json.loads((launch_gate.REPO / "ops" / "launch-gate.json").read_text(encoding="utf-8"))
    assert real["signoffs"]["compliance"] is None  # nobody has signed it in the repo


@pytest.fixture()
def api(monkeypatch):
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        yield c


def test_the_api_is_never_ready_while_anything_is_not_measured(api):
    _db_call("api", waits=[500, 600])
    out = api.get("/api/scorecard/launch-gate").json()
    keys = [it["key"] for it in out["items"]]
    assert keys == ["latency_p50", "latency_p95", "stale_audio", "duplicate_replies", "dispositions",
                    "questions_answered", "alert_delivered", "model_switched", "held_out", "compliance"]
    assert out["ready"] is False and out["calls"]["calls"] >= 1

def test_line_outcomes_are_judged_only_on_calls_whose_release_records_them():
    """W3-3.2: on the copy of the live data all 77 connected calls came from the release before stamps, and the gate
    said "0 %, not met"; those calls could not record a line's outcome at all."""
    stamp = {"release": "fd52b9aaa4fe", "ai_model": "gpt-4.1-mini"}
    old = _db_call("before", lines=False)
    kept = _db_call("kept", lines=True, stamp=stamp)
    lost = _db_call("lost", lines=False, stamp=stamp)
    g = _gate([old, kept])
    assert g["dispositions"]["value"] == 1.0 and g["dispositions"]["status"] == "met"
    assert "1 of 1" in g["dispositions"]["source"]
    g = _gate([old, kept, lost])
    assert g["dispositions"]["value"] == 0.5 and g["dispositions"]["status"] == "not met"
