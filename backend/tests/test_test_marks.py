"""Roadmap H-A (3 Dec 2026): the stale-edit fix (R7) and test marks.

R7: the lead edit form sent back the status and interest it had loaded, so a form left open undid a Do-Not-Call set
after it opened (the customer had asked not to be called), and the scoring of a call overwrote an interest a person set
while that call was being scored. Test marks: every call so far is a team rehearsal. Marked leads, their calls and
marked calls stay out of the dashboard, the PDF and the CSVs unless asked for, and every change to a mark is logged."""
from __future__ import annotations

import csv
import io
import time
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.db import SessionLocal, utcnow
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.main import app
from app.models import ActivityLog, Call, Lead
from app.services import analysis, inbound_audio
from app.services.reporting import calls_in_range, parse_range

LOCAL = ("127.0.0.1", 50000)


@pytest.fixture()
def client():
    with TestClient(app, client=LOCAL) as c:
        yield c


@pytest.fixture(autouse=True)
def _no_clip_prewarm(monkeypatch):
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)


def _phone() -> str:
    return f"+91947{uuid4().int % 10**7:07d}"


def _lead(**kw) -> int:
    with SessionLocal() as db:
        lead = Lead(name=kw.pop("name", "Asha Mehta"), phone=_phone(), **kw)
        db.add(lead)
        db.commit()
        return lead.id


def _lead_row(lead_id: int) -> Lead:
    with SessionLocal() as db:
        return db.get(Lead, lead_id)


def _call(lead_id: int | None, *, started_ago_min: float = 2.0, direction: str = "outbound", **kw) -> str:
    uuid = f"ha-{uuid4().hex[:12]}"
    began = utcnow() - timedelta(minutes=started_ago_min)
    with SessionLocal() as db:
        db.add(Call(uuid=uuid, lead_id=lead_id, channel="phone", direction=direction, status="completed",
                    started_at=began, answered_at=began, end_reason="user_hangup", from_number=_phone(),
                    metrics={"user_words": 12, "agent_audio_ms": 9000}, **kw))
        db.commit()
    return uuid


def _score(uuid: str, **result) -> None:
    analysis._save(uuid, {"summary": "Talked about pouches.", **result}, "done", cfg=dict(DEFAULT_AGENT_SETTINGS))


def _logged(action: str, since: int, timeout: float = 3.0) -> list[ActivityLog]:
    end = time.monotonic() + timeout
    while True:  # entries are written just after the response
        with SessionLocal() as db:
            rows = list(db.scalars(select(ActivityLog).where(ActivityLog.action == action, ActivityLog.id > since)
                                   .order_by(ActivityLog.id)))
        if rows or time.monotonic() > end:
            return rows
        time.sleep(0.05)


def _last_log_id() -> int:
    with SessionLocal() as db:
        return db.scalar(select(ActivityLog.id).order_by(ActivityLog.id.desc()).limit(1)) or 0


# ---------------------------------------------------------------- R7: an edit from an out-of-date form
def test_a_form_left_open_cannot_undo_a_newer_do_not_call(client):
    """Regression for R7 (roadmap integration test): an edit after an automatic Do-Not-Call keeps the Do-Not-Call."""
    lead_id = _lead(status="called", interest="warm")
    opened = client.get(f"/api/leads/{lead_id}").json()  # the form opens: Called, Warm
    _score(_call(lead_id), interest="cold", asked_not_to_be_called=True)  # then the call is scored: Do-Not-Call
    assert _lead_row(lead_id).status == "dnc"

    r = client.patch(f"/api/leads/{lead_id}", json={"notes": "Asked for a sample kit"})  # the form now: changes only
    assert r.status_code == 200 and _lead_row(lead_id).status == "dnc" and r.json()["notes"] == "Asked for a sample kit"
    r = client.patch(f"/api/leads/{lead_id}", json={"status": "called", "expected_status": opened["status"]})
    assert r.status_code == 412 and "Do-Not-Call" in r.json()["detail"] and _lead_row(lead_id).status == "dnc"
    old_form = {"name": opened["name"], "phone": opened["phone"], "status": opened["status"],
                "interest": opened["interest"]}  # a dashboard from before this change: everything it loaded
    r = client.patch(f"/api/leads/{lead_id}", json=old_form)
    assert r.status_code == 412 and _lead_row(lead_id).status == "dnc"
    # someone who sees the Do-Not-Call may still lift it on purpose
    r = client.patch(f"/api/leads/{lead_id}", json={"status": "new", "expected_status": "dnc"})
    assert r.status_code == 200 and _lead_row(lead_id).status == "new"


def test_a_change_from_an_out_of_date_status_or_interest_is_refused(client):
    lead_id = _lead(status="called", interest="warm")
    _score(_call(lead_id), interest="hot")  # the scoring moved it on after the form opened at Warm
    assert _lead_row(lead_id).interest == "hot"
    r = client.patch(f"/api/leads/{lead_id}", json={"interest": "cold", "expected_interest": "warm"})
    assert r.status_code == 412 and "interest changed to hot" in r.json()["detail"]
    assert _lead_row(lead_id).interest == "hot"
    r = client.patch(f"/api/leads/{lead_id}", json={"status": "failed", "expected_status": "new"})
    assert r.status_code == 412 and "status changed to Called" in r.json()["detail"]
    r = client.patch(f"/api/leads/{lead_id}", json={"interest": "cold", "expected_interest": "hot"})  # up to date
    assert r.status_code == 200 and _lead_row(lead_id).interest == "cold"
    r = client.patch(f"/api/leads/{lead_id}", json={"stage": "warm"})  # a move on the lead board: deliberate
    assert r.status_code == 200 and _lead_row(lead_id).interest == "warm"


def test_the_scoring_of_an_older_call_never_overwrites_a_persons_interest(client):
    lead_id = _lead(status="called", interest="warm")
    older = _call(lead_id, started_ago_min=4)  # this call began before the person's change
    r = client.patch(f"/api/leads/{lead_id}", json={"interest": "cold", "expected_interest": "warm"})
    assert r.status_code == 200 and _lead_row(lead_id).interest_set_at is not None
    _score(older, interest="hot", rating=9)
    lead = _lead_row(lead_id)
    assert lead.interest == "cold" and lead.rating == 9  # the person's interest stands; the call's own score is kept
    with SessionLocal() as db:
        assert db.scalar(select(Call.interest).where(Call.uuid == older)) == "hot"
    newer = _call(lead_id, started_ago_min=-0.05)  # began after the change: it may move the interest, as before
    _score(newer, interest="warm", rating=6)
    assert _lead_row(lead_id).interest == "warm"


# ---------------------------------------------------------------- test marks
def _csv_rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))


def test_test_leads_and_calls_stay_out_of_the_dashboard_and_the_reports(client):
    real_lead, test_lead = _lead(name="Real Customer"), _lead(name="Team Phone")
    real_call, test_call = _call(real_lead), _call(test_lead)
    loose = _call(None, direction="inbound")  # a call from a number with no lead, marked on its own
    legacy = _call(real_lead)  # a row from before the mark existed (NULL): real
    with SessionLocal() as db:  # (the ORM fills in the column's default for None, so set NULL directly)
        db.execute(update(Call).where(Call.uuid == legacy).values(is_test=None))
        db.commit()
        assert db.scalar(select(Call.is_test).where(Call.uuid == legacy)) is None
    r = client.post("/api/leads/bulk-test", json={"ids": [test_lead], "is_test": True})
    assert r.status_code == 200 and r.json()["changed"] == 1
    r = client.patch(f"/api/calls/{loose}", json={"is_test": True})
    assert r.status_code == 200 and r.json()["is_test"] and r.json()["test_marked"]

    shown = client.get("/api/dashboard/stats").json()
    every = client.get("/api/dashboard/stats", params={"include_tests": "true"}).json()
    recent = {c["uuid"] for c in shown["recent_calls"]}
    assert {real_call, legacy} <= recent and not {test_call, loose} & recent
    assert {real_call, test_call, loose} <= {c["uuid"] for c in every["recent_calls"]}
    assert shown["hidden_tests"]["calls"] >= 2 and shown["hidden_tests"]["leads"] >= 1
    assert every["hidden_tests"] == {"calls": 0, "leads": 0}
    assert every["totals"]["calls"] - shown["totals"]["calls"] >= 1  # the outbound test call
    assert every["totals"]["leads"] - shown["totals"]["leads"] >= 1
    assert {c["uuid"]: c["is_test"] for c in every["recent_calls"]}[test_call] is True  # (a test lead's call)

    rng = parse_range(None, None, default_days=1)
    with SessionLocal() as db:  # the PDF, the charts and calls.csv all take their calls from here
        hidden = {c.uuid for c in calls_in_range(db, rng)}
        all_calls = {c.uuid for c in calls_in_range(db, rng, include_tests=True)}
    assert {real_call, legacy} <= hidden and not {test_call, loose} & hidden
    assert {real_call, test_call, loose, legacy} <= all_calls

    calls_csv = {row["call_id"] for row in _csv_rows(client.get("/api/reports/calls.csv").text)}
    assert real_call in calls_csv and test_call not in calls_csv and loose not in calls_csv
    for path in ("/api/reports/leads.csv", "/api/leads/export"):  # (a "+" cell gets a leading ' for spreadsheets)
        phones = {row["phone"].lstrip("'") for row in _csv_rows(client.get(path).text)}
        phones_all = {row["phone"].lstrip("'")
                      for row in _csv_rows(client.get(path, params={"include_tests": "true"}).text)}
        assert _lead_row(real_lead).phone in phones and _lead_row(test_lead).phone not in phones, path
        assert _lead_row(test_lead).phone in phones_all, path

    inbound = client.get("/api/inbound/summary").json()["totals"]["calls"]
    inbound_all = client.get("/api/inbound/summary", params={"include_tests": "true"}).json()["totals"]["calls"]
    assert inbound_all - inbound >= 1


def test_every_change_to_a_test_mark_is_logged(client):
    since = _last_log_id()
    lead_a, lead_b = _lead(name="Ravi Team"), _lead(name="Neha Team")
    assert client.post("/api/leads/bulk-test", json={"ids": [lead_a, lead_b], "is_test": True}).json()["changed"] == 2
    rows = _logged("lead.test_mark", since)
    assert len(rows) == 1 and rows[0].summary == "Marked 2 leads as test"
    assert client.post("/api/leads/bulk-test", json={"ids": [lead_a], "is_test": True}).json()["changed"] == 0
    time.sleep(0.3)
    assert len(_logged("lead.test_mark", since)) == 1  # nothing changed, nothing logged

    since = _last_log_id()
    r = client.patch(f"/api/leads/{lead_b}", json={"is_test": False})
    assert r.status_code == 200 and r.json()["is_test"] is False
    rows = _logged("lead.update", since)
    assert len(rows) == 1 and "Test lead" in rows[0].summary

    since = _last_log_id()
    uuid = _call(None, direction="inbound")
    assert client.patch(f"/api/calls/{uuid}", json={"is_test": True}).status_code == 200
    rows = _logged("call.test_mark", since)
    assert len(rows) == 1 and rows[0].summary.endswith("as a test call")
