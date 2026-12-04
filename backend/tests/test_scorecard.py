"""SUPER S3-1 (5 Dec 2026): the call quality scorecard, from stored data only.

Every number comes from a record a call wrote; where no record exists the scorecard says NOT MEASURED, never 0 (a call
from before the line records has no "lines lost", not "none lost"). Test calls are scored apart from real ones.
"""
from __future__ import annotations

import uuid as uuidlib
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import AiUsage, Call, CallStateRecord, Lead, TranscriptTurn
from app.services import inbound_audio
from app.services import scorecard as sc

NM = sc.NM
LOCAL = ("127.0.0.1", 50000)


def _call(id_: int = 1, *, metrics=None, status="completed", end_reason="user_hangup", is_test=False, lead=None,
          channel="phone", stamp=None, analysis_status="done"):
    return NS(id=id_, uuid=f"u{id_}", metrics=metrics, status=status, end_reason=end_reason, is_test=is_test, lead=lead,
              channel=channel, stamp=stamp, analysis_status=analysis_status)


def _turn(role="agent", latency_ms=None, heard_ms=None):
    return NS(role=role, latency_ms=latency_ms, heard_ms=heard_ms)


OLD = {"turns": 6, "user_words": 40, "agent_words": 60, "agent_audio_ms": 9000, "barge_ins": 2, "replies_held": 1}


def test_a_call_from_before_the_line_records_is_not_measured_not_zero():
    card = sc.call_card(_call(metrics=dict(OLD)), turns=[_turn(latency_ms=900), _turn(role="user")])
    tt = card["turn_taking"]
    assert tt["lines"] == NM and tt["lines_lost"] == NM and tt["false_interruptions"] == NM
    assert tt["missed_interruptions"] == NM  # no release records it yet
    assert tt["barge_ins"] == 2 and tt["held_replies"] == 1
    assert all(v == NM for v in card["conversation"].values())
    assert all(v == NM for v in card["sales"].values())
    assert card["cost"]["ai_usd"] == NM and card["reliability"]["ai_failed"] == NM
    assert card["latency"]["sent_ms"]["p50"] == 900 and card["latency"]["heard_ms"]["p50"] == NM


def test_lines_lost_are_the_lines_never_answered():
    m = dict(OLD, false_starts=1, line_counts={"answered": 7, "joined": 2, "reaction": 3, "no_final": 1, "unanswered": 2})
    tt = sc.call_card(_call(metrics=m))["turn_taking"]
    assert tt["lines"] == 15 and tt["lines_lost"] == 3 and tt["false_interruptions"] == 1


def test_questions_repeats_and_corrections_come_from_the_ledger():
    m = dict(OLD, questions={"pending": 1, "answered": 2, "handed_over": 1, "clarified": 0, "superseded": 1})
    ledger = [
        {"id": 2, "status": "answered", "asks": 3, "corrects": None},
        {"id": 4, "status": "superseded", "asks": 1, "corrects": None},
        {"id": 5, "status": "answered", "asks": 1, "corrects": 4},     # a correction that was then answered
        {"id": 7, "status": "pending", "asks": 2, "corrects": None},
        {"id": 9, "status": "handed_over", "asks": 1, "corrects": None},
    ]
    conv = sc.call_card(_call(metrics=m), state={"ledger": ledger})["conversation"]
    assert conv == {"questions": 5, "answered": 3, "still_open": 1, "repeated_asks": 3, "corrections": 1,
                    "corrections_followed": 1}


def test_a_ledger_without_ask_counts_leaves_repeats_not_measured():
    conv = sc.call_card(_call(metrics=dict(OLD)), state={"ledger": [{"id": 1, "status": "pending"}]})["conversation"]
    assert conv["questions"] == 1 and conv["still_open"] == 1 and conv["repeated_asks"] == NM


def test_sales_is_not_measured_until_the_profile_exists_then_counts_filled_fields():
    assert sc.call_card(_call(metrics=dict(OLD)), state={"ledger": []})["sales"] == {
        "profile_fields_filled": NM, "next_action_present": NM}
    state = {"sales_profile": {"business_type": {"value": "bakery", "status": "told"}, "quantity": {"value": None},
                               "supplier": "Local"},
             "lead_engine": {"next_action": "send sample"}}
    assert sc.call_card(_call(metrics=dict(OLD)), state=state)["sales"] == {
        "profile_fields_filled": 2, "next_action_present": 1}


def test_the_speech_trace_is_preferred_for_what_they_waited():
    m = dict(OLD, speech_trace=[{"heard_ms": 1200}, {"heard_ms": None}, {"heard_ms": 800}])
    lat = sc.call_card(_call(metrics=m), turns=[_turn(heard_ms=5000), _turn(heard_ms=6000)])["latency"]["heard_ms"]
    assert lat["n"] == 2 and lat["p50"] == 800 and lat["p95"] == 1200  # the transcript rows' 5-6 s are not used


def test_release_waits_are_pooled_over_every_reply_not_averaged_per_call():
    a = sc.call_card(_call(1, metrics=dict(OLD)), turns=[_turn(latency_ms=v) for v in (100, 200, 300, 400)])
    b = sc.call_card(_call(2, metrics=dict(OLD)), turns=[_turn(latency_ms=5000)])
    lat = sc.aggregate([a, b])["latency"]["sent_ms"]
    assert lat["n"] == 5 and lat["p50"] == 300 and lat["p99"] == 5000


def test_test_calls_are_scored_apart_from_real_ones():
    stamp = {"release": "abc123"}
    cards = [sc.call_card(_call(1, metrics=dict(OLD), stamp=stamp)),
             sc.call_card(_call(2, metrics=dict(OLD), stamp=stamp, is_test=True)),
             sc.call_card(_call(3, metrics=dict(OLD), stamp=stamp, lead=NS(is_test=True))),
             sc.call_card(_call(4, metrics=dict(OLD), stamp=stamp, channel="browser")),
             sc.call_card(_call(5, metrics=dict(OLD)))]
    groups = {(g["release"], g["kind"]): g["calls"] for g in sc.scorecard(cards)["groups"]}
    assert groups == {("abc123", "real"): 1, ("abc123", "test"): 3, (sc.NO_RELEASE, "real"): 1}


def test_reliability_tells_a_failed_dial_from_a_call_ended_by_a_failure():
    dial = sc.call_card(_call(1, metrics=None, status="failed", end_reason="error"))
    ended = sc.call_card(_call(2, metrics=dict(OLD), end_reason="error"))
    assert dial["reliability"]["dial_failed"] == 1 and dial["reliability"]["ended_by_error"] == 0
    assert ended["reliability"]["ended_by_error"] == 1 and ended["reliability"]["dial_failed"] == 0
    assert dial["connected"] is False and dial["turn_taking"]["barge_ins"] == NM  # nothing to score but the dial
    agg = sc.aggregate([dial, ended])
    assert agg["reliability"]["dial_failed"] == {"value": 1, "calls": 2}
    assert agg["turn_taking"]["barge_ins"] == {"value": 2, "calls": 1}  # rests on the one connected call


def test_ai_usage_rows_win_over_the_summary_and_cost_per_call_rests_on_measured_calls():
    rows = [NS(status="ok", cost_usd=0.002), NS(status="failed", cost_usd=None), NS(status="ok", cost_usd=0.001)]
    m = dict(OLD, usage={"ai_requests": 1, "ai_failed": 0, "ai_stopped": 0, "ai_usd": 9.0, "voice_chars": 500,
                         "stt_sec": 61.0})
    a = sc.call_card(_call(1, metrics=m), usage_rows=rows)
    assert a["cost"] == {"ai_usd": 0.003, "ai_requests": 3, "voice_chars": 500, "stt_sec": 61.0}
    assert a["reliability"]["ai_failed"] == 1
    b = sc.call_card(_call(2, metrics=dict(OLD)))  # no usage at all: not a $0 call
    agg = sc.aggregate([a, b])
    assert agg["cost"]["ai_usd"] == {"value": 0.003, "calls": 1}
    assert agg["rates"]["ai_usd_per_connected_call"] == 0.003


@pytest.fixture()
def api(monkeypatch):
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    with TestClient(app, client=LOCAL) as c:
        yield c


def test_the_api_scores_stored_calls_by_release_with_tests_apart(api):
    tag = uuidlib.uuid4().hex[:8]
    with SessionLocal() as db:
        test_lead = Lead(name="Team", phone=f"+9196{uuidlib.uuid4().int % 10**8:08d}", is_test=True)
        db.add(test_lead)
        db.flush()
        rel = f"rel-{tag}"
        real = Call(uuid=f"real-{tag}", status="completed", end_reason="user_hangup", stamp={"release": rel},
                    metrics=dict(OLD, line_counts={"answered": 4, "no_final": 1}, questions={"pending": 1, "answered": 1},
                                 speech_trace=[{"heard_ms": 1400}, {"heard_ms": 900}]))
        test = Call(uuid=f"test-{tag}", status="completed", end_reason="agent_ended", stamp={"release": rel},
                    lead_id=test_lead.id, metrics=dict(OLD))
        db.add_all([real, test])
        db.flush()
        db.add(TranscriptTurn(call_id=real.id, role="agent", text="जी", latency_ms=700))
        db.add(CallStateRecord(call_id=real.id, data={"ledger": [{"id": 1, "status": "answered", "asks": 2},
                                                                 {"id": 3, "status": "pending", "asks": 1}]}))
        db.add(AiUsage(kind="reply", model="gpt-4o-mini", status="ok", cost_usd=0.004, call_uuid=real.uuid))
        db.commit()
    out = api.get("/api/scorecard").json()
    groups = {g["kind"]: g for g in out["groups"] if g["release"] == f"rel-{tag}"}
    assert set(groups) == {"real", "test"} and groups["real"]["calls"] == 1 and groups["test"]["calls"] == 1
    r = groups["real"]
    assert r["turn_taking"]["lines_lost"] == {"value": 1, "calls": 1}
    assert r["conversation"]["repeated_asks"] == {"value": 1, "calls": 1}
    assert r["latency"]["heard_ms"]["n"] == 2 and r["latency"]["sent_ms"]["p50"] == 700
    assert r["cost"]["ai_usd"] == {"value": 0.004, "calls": 1}
    assert groups["test"]["turn_taking"]["lines_lost"] == {"value": NM, "calls": 0}
    assert out["metrics"]["turn_taking"]["missed_interruptions"]["source"]
    one = api.get(f"/api/scorecard/calls/real-{tag}").json()
    assert one["card"]["conversation"]["still_open"] == 1 and "waits" not in one["card"]
    assert api.get("/api/scorecard/calls/nope").status_code == 404
