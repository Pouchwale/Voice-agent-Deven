"""Lane 1's request (roadmap E, 4 Dec 2026): the review's evidence shows the customer questions the call's question
ledger still had open at the end, so an "ignored question" finding can cite the ledger entry.

The ledger entries are in lane 1's saved format (call_states.data["ledger"], services/question_ledger.to_dicts): id = the
customer line, text, kind, status, asks, lost, corrects."""
from __future__ import annotations

import uuid as uuidlib

from app.db import SessionLocal, utcnow
from app.models import Call, CallStateRecord, Lead, TranscriptTurn
from app.services.review import agent
from app.services.review.evidence import MAX_OPEN_QUESTIONS, build_evidence

TURNS = [
    {"role": "agent", "text": "नमस्ते जी, मैं PouchWale से बोल रही हूँ।", "offset_ms": 0},
    {"role": "user", "text": "आपका MOQ कितना है?", "offset_ms": 4000, "line_n": 1},
    {"role": "agent", "text": "आप कौन सा product pack करते हैं?", "offset_ms": 8000, "line_n": 1},
    {"role": "user", "text": "rate क्या रहेगा?", "offset_ms": 12000, "line_n": 2},
    {"role": "agent", "text": "Rate हमारी team आपको बताएगी।", "offset_ms": 16000, "line_n": 2},
]
LEDGER = [
    {"id": 1, "text": "आपका MOQ कितना है?", "topic": "", "kind": "own", "status": "pending", "asks": 2, "lost": ""},
    {"id": 2, "text": "rate क्या रहेगा?", "topic": "rate", "kind": "expert", "status": "handed_over", "asks": 1},
]


def _open(pack):
    return [f for f in pack["facts"] if f["type"] == "question_open"]


def test_an_open_question_is_a_fact_on_her_next_reply():
    pack = build_evidence({"metrics": {"questions": {"pending": 1, "handed_over": 1}, "questions_open": 1},
                           "ledger": LEDGER}, TURNS, None)
    (f,) = _open(pack)  # the handed-over rate question is settled: no fact
    assert f["turn"] == "T3" and "आपका MOQ कितना है?" in f["text"] and "asked 2 times" in f["text"]
    assert pack["call"]["questions"] == {"pending": 1, "handed_over": 1} and pack["call"]["questions_open"] == 1


def test_why_it_stayed_open_is_said_and_the_count_is_capped():
    cut = [{**LEDGER[0], "asks": 1, "lost": "cut", "kind": "expert"}]
    (f,) = _open(build_evidence({"ledger": cut}, TURNS, None))
    assert "cut off" in f["text"] and "for our expert" in f["text"] and "asked" not in f["text"]
    last = [{**LEDGER[1], "status": "pending", "lost": "no_voice"}]  # no reply after it: the fact sits on the question
    (f,) = _open(build_evidence({"ledger": last}, TURNS[:4], None))
    assert f["turn"] == "T4" and "line was lost (no_voice)" in f["text"]
    many = [{**LEDGER[0], "id": n} for n in range(30)]
    assert len(_open(build_evidence({"ledger": many}, TURNS, None))) == MAX_OPEN_QUESTIONS


def test_calls_without_a_ledger_are_unchanged():
    pack = build_evidence({"metrics": {}}, TURNS, None)
    assert _open(pack) == [] and "questions" not in pack["call"]


def test_the_review_reads_the_ledger_the_call_saved():
    with SessionLocal() as db:
        lead = Lead(name="Ledger Lead", phone=f"+9197{uuidlib.uuid4().int % 10**8:08d}")
        db.add(lead)
        db.flush()
        call = Call(uuid=uuidlib.uuid4().hex, lead_id=lead.id, channel="phone", direction="outbound",
                    status="completed", end_reason="user_hangup", started_at=utcnow(), ended_at=utcnow(),
                    duration_sec=20.0, analysis_status="done", metrics={"questions_open": 1,
                                                                         "questions": {"pending": 1}})
        db.add(call)
        db.flush()
        for t in TURNS:
            db.add(TranscriptTurn(call_id=call.id, role=t["role"], text=t["text"], offset_ms=t["offset_ms"],
                                  line_n=t.get("line_n")))
        db.add(CallStateRecord(call_id=call.id, data={"ledger": []}))  # an older state: the newest one counts
        db.flush()
        db.add(CallStateRecord(call_id=call.id, data={"ledger": LEDGER}))
        db.commit()
        call_id = call.id
    (got,) = agent._load_packs([call_id])
    (f,) = _open(got["pack"])
    assert f["turn"] == "T3" and got["pack"]["call"]["questions_open"] == 1
