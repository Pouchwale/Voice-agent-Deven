"""Roadmap H-B (4 Dec 2026): what really happened with each lead after the calls, in an append-only ledger.

No sales stage existed (no quote, sample, won, lost or value), so nothing could say whether a version of Heer sold
more. A result has a stage, the day it happened, an optional value in rupees, a lost reason, a note and the name of
whoever entered it; it is never edited (a correction is a new row), goes with its lead, and is tied to the conversation
it followed. A sheet import is previewed, committed all or nothing, never creates leads and adds nothing the second
time. Nothing is sent anywhere here.
"""
from __future__ import annotations

import uuid as uuidlib
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal, utcnow
from app.main import app
from app.models import ActivityLog, Call, Lead, Outcome, TranscriptTurn
from app.services import inbound_audio, outcomes

LOCAL = ("127.0.0.1", 50000)
TODAY = outcomes.today_ist()
DAY = TODAY.strftime("%d/%m/%Y")


@pytest.fixture()
def api(monkeypatch):
    # the app's start would build the inbound greeting and unavailable clips, which later tests don't expect (the other
    # app fixtures switch it off too)
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    with TestClient(app, client=LOCAL) as c:
        yield c


def _lead(name: str = "Outcome Lead") -> Lead:
    with SessionLocal() as db:
        lead = Lead(name=name, phone=f"+9197{uuidlib.uuid4().int % 10**8:08d}", company="Pouch Co")
        db.add(lead)
        db.commit()
        db.refresh(lead)
        return lead


def _conversation(lead_id: int, days_ago: int) -> Call:
    """A phone call of the lead in which the customer spoke, `days_ago` days before today."""
    when = utcnow() - timedelta(days=days_ago)
    with SessionLocal() as db:
        call = Call(uuid=uuidlib.uuid4().hex, lead_id=lead_id, channel="phone", direction="outbound",
                    status="completed", started_at=when, answered_at=when, ended_at=when, created_at=when,
                    analysis_status="done")
        db.add(call)
        db.flush()
        db.add(TranscriptTurn(call_id=call.id, role="agent", text="नमस्ते जी", offset_ms=0))
        db.add(TranscriptTurn(call_id=call.id, role="user", text="हाँ बोलिए", offset_ms=3000))
        db.commit()
        db.refresh(call)
        return call


def _rows(lead_id: int) -> list[Outcome]:
    with SessionLocal() as db:
        return list(db.scalars(select(Outcome).where(Outcome.lead_id == lead_id).order_by(Outcome.id)).all())


def _sheet(*lines: str) -> bytes:
    return ("phone,stage,date,value,lost reason,note,by\n" + "\n".join(lines) + "\n").encode("utf-8")


def _upload(api, path: str, raw: bytes, by: str = ""):
    return api.post(path, files={"file": ("results.csv", raw, "text/csv")}, data={"entered_by": by})


# ------------------------------------------------------------------------------------------------ one result
def test_a_result_has_its_stage_day_value_name_and_the_conversation_it_followed(api):
    lead = _lead("Rahul Sharma")
    older, newer = _conversation(lead.id, 6), _conversation(lead.id, 1)
    yesterday = (TODAY - timedelta(days=3)).strftime("%d/%m/%Y")
    r = api.post(f"/api/leads/{lead.id}/outcomes", json={"stage": "Quote sent", "happened_on": yesterday,
                                                          "value_inr": "₹45,000", "note": "500 stand-up pouches",
                                                          "entered_by": "  Priya  Mehta "})
    assert r.status_code == 201, r.text
    now = r.json()["current"]
    assert (now["stage"], now["value_inr"], now["entered_by"], now["source"]) == ("quote_sent", 45000, "Priya Mehta",
                                                                                   "manual")
    assert now["happened_on"] == (TODAY - timedelta(days=3)).isoformat()
    assert now["call"]["uuid"] == older.uuid  # the newest conversation on or before its day (not the later call)
    later = api.post(f"/api/leads/{lead.id}/outcomes",
                     json={"stage": "won", "happened_on": DAY, "value_inr": 52000, "entered_by": "Priya"}).json()
    assert later["current"]["stage"] == "won" and later["current"]["call"]["uuid"] == newer.uuid
    assert [i["stage"] for i in later["items"]] == ["won", "quote_sent"]  # newest first
    with SessionLocal() as db:
        logged = db.scalars(select(ActivityLog).where(ActivityLog.action == "lead.outcome")
                            .order_by(ActivityLog.id.desc())).first()
    assert logged.summary.startswith("Recorded a sales result for Rahul Sharma") and "Won, ₹52,000" in logged.summary
    assert "(by Priya)" in logged.summary
    detail = api.get(f"/api/calls/{newer.uuid}").json()  # the call page lists what followed it
    assert [(o["stage"], o["value_inr"]) for o in detail["outcomes"]] == [("won", 52000)]


@pytest.mark.parametrize("body, why", [
    ({"stage": "won", "happened_on": DAY}, "say who is entering it"),
    ({"stage": "maybe later", "happened_on": DAY, "entered_by": "Priya"}, "not understood"),
    ({"stage": "won", "happened_on": "31/02/2026", "entered_by": "Priya"}, "write the day first"),
    ({"stage": "won", "happened_on": (TODAY + timedelta(days=1)).strftime("%d/%m/%Y"), "entered_by": "Priya"},
     "in the future"),
    ({"stage": "won", "happened_on": DAY, "lost_reason": "price", "entered_by": "Priya"}, "goes with the stage Lost"),
    ({"stage": "won", "happened_on": DAY, "value_inr": "lots", "entered_by": "Priya"}, "not an amount"),
    ({"stage": "withdrawn", "happened_on": DAY, "entered_by": "Priya"}, "not understood"),  # only as a correction
])
def test_a_result_that_cannot_be_saved_says_why_and_adds_nothing(api, body, why):
    lead = _lead()
    r = api.post(f"/api/leads/{lead.id}/outcomes", json=body)
    assert r.status_code == 422 and why in r.json()["detail"], r.text
    assert _rows(lead.id) == []


def test_a_correction_is_a_new_row_and_the_newest_uncorrected_result_counts(api):
    lead, other = _lead(), _lead("Someone Else")
    path = f"/api/leads/{lead.id}/outcomes"
    first = api.post(path, json={"stage": "interested", "happened_on": DAY, "entered_by": "Priya"}).json()
    won = api.post(path, json={"stage": "won", "happened_on": DAY, "value_inr": 9000, "entered_by": "Priya"}).json()
    won_id = won["current"]["id"]
    fixed = api.post(path, json={"stage": "lost", "happened_on": DAY, "lost_reason": "Price too high",
                                 "entered_by": "Amit", "corrects_id": won_id}).json()
    assert fixed["current"]["stage"] == "lost" and fixed["current"]["corrects_id"] == won_id
    rows = {i["id"]: i for i in fixed["items"]}
    assert rows[won_id]["corrected"] and rows[won_id]["value_inr"] == 9000  # still there, never edited
    again = api.post(path, json={"stage": "won", "happened_on": DAY, "entered_by": "Amit", "corrects_id": won_id})
    assert again.status_code == 422 and "already corrected" in again.json()["detail"]  # only the newer one
    foreign = api.post(f"/api/leads/{other.id}/outcomes", json={"stage": "won", "happened_on": DAY,
                                                                 "entered_by": "Amit", "corrects_id": won_id})
    assert foreign.status_code == 422 and "not one of this lead's" in foreign.json()["detail"]
    gone = api.post(path, json={"stage": "withdrawn", "happened_on": DAY, "entered_by": "Amit",
                                "corrects_id": fixed["current"]["id"]}).json()
    assert gone["current"]["id"] == first["current"]["id"]  # entered by mistake: the result before it counts again
    assert len(_rows(lead.id)) == 4  # nothing was ever changed or removed


def test_results_go_with_their_lead(api):
    lead, other = _lead(), _lead()
    for who in (lead, other):
        api.post(f"/api/leads/{who.id}/outcomes", json={"stage": "won", "happened_on": DAY, "entered_by": "Priya"})
    assert api.delete(f"/api/leads/{lead.id}").status_code == 200
    assert api.post("/api/leads/bulk-delete", json={"ids": [other.id]}).status_code == 200
    assert _rows(lead.id) == [] and _rows(other.id) == []  # deleted with the lead (privacy)


# ------------------------------------------------------------------------------------------------ a sheet
def test_a_sheet_is_previewed_then_added_all_or_nothing_and_never_twice(api):
    a, b, c = _lead("Rahul Sharma"), _lead("Neha Gupta"), _lead("Vikram Rao")
    day = (TODAY - timedelta(days=2))
    good = [f"{a.phone[3:]},Quotation,{day:%d/%m/%Y},\"₹12,500\",,first quote,Priya",
            f"{b.phone},sample,{day:%d-%m-%y},,,kit sent,",
            f"{c.phone},Order received,{DAY},40000,price ok,repeat order,Priya"]
    raw = _sheet(*good, "9100000000,won,01/12/2026,,,,")  # nobody has this number
    preview = _upload(api, "/api/outcomes/import/preview", raw)
    assert preview.status_code == 200, preview.text
    p = preview.json()
    assert p["counts"] == {"new": 3, "already": 0, "error": 1}
    assert "never creates leads" in p["rows"][3]["problems"][0]
    assert p["rows"][0]["happened_on"] == day.isoformat() and p["rows"][0]["value_inr"] == 12500  # day first
    assert p["rows"][2]["warnings"] == ["a lost reason on a stage other than Lost: kept in the note"]
    assert _rows(a.id) == []  # a preview changes nothing
    refused = _upload(api, "/api/outcomes/import", raw, "Amit")
    assert refused.status_code == 400 and "nothing was added" in refused.json()["detail"]
    assert _rows(a.id) == [] and _rows(b.id) == []  # all or nothing
    nameless = _upload(api, "/api/outcomes/import", _sheet(*good))
    assert nameless.status_code == 400 and "who is importing" in nameless.json()["detail"]  # row 2 has no "by"
    done = _upload(api, "/api/outcomes/import", _sheet(*good), "Amit").json()
    assert done["added"] == 3 and done["counts"] == {"new": 3, "already": 0, "error": 0}
    (ra,), (rb,), (rc,) = _rows(a.id), _rows(b.id), _rows(c.id)
    assert (ra.stage, ra.value_inr, ra.entered_by, ra.source) == ("quote_sent", 12500, "Priya", "import")
    assert (rb.stage, rb.entered_by, rb.happened_on) == ("sample_sent", "Amit", day)  # no "by": whoever imported
    assert (rc.stage, rc.note) == ("won", "repeat order (reason: price ok)")
    again = _upload(api, "/api/outcomes/import", _sheet(*good), "Someone Else").json()
    assert again["added"] == 0 and again["counts"]["already"] == 3  # safe to repeat
    with SessionLocal() as db:
        logged = db.scalars(select(ActivityLog).where(ActivityLog.action == "lead.outcome_import")).all()
    assert len(logged) == 1 and logged[0].summary.startswith("Imported 3 sales result(s) from a sheet (by Amit)")


def test_a_sheet_without_the_needed_columns_is_refused(api):
    r = _upload(api, "/api/outcomes/import/preview", b"name,phone\nA,9876543210\n", "Amit")
    assert r.status_code == 400 and "needs the columns phone, stage and date" in r.json()["detail"]


def test_a_sheet_name_that_differs_from_the_lead_is_flagged(api):
    lead = _lead("Rahul Sharma")
    raw = f"phone,name,stage,date\n{lead.phone},Suresh Kumar,won,{DAY}\n".encode()
    row = _upload(api, "/api/outcomes/import/preview", raw, "Amit").json()["rows"][0]
    assert row["status"] == "new" and row["warnings"] == ["the sheet says 'Suresh Kumar', the lead is 'Rahul Sharma'"]
