"""SUPER S1-3 (5 Dec 2026): the sales handoff for the call and lead pages, read only.

The card shows what the call proved (the profile saved with the call's state), the lead engine's next step (the call's
metrics) and, beside it, the after-call AI's own suggestion. A call that ended before profiles were recorded says so;
nothing is rebuilt or guessed.
"""
from __future__ import annotations

import uuid as uuidlib

from app.db import SessionLocal
from app.models import Call, CallStateRecord
from app.services import lead_engine, sales_profile

from .test_outcomes import _lead, api  # noqa: F401  (api: the app, with its start-up clips switched off)


def _call(lead_id: int, *, state: dict | None, metrics: dict | None = None, next_action: str | None = None) -> Call:
    with SessionLocal() as db:
        call = Call(uuid=uuidlib.uuid4().hex, lead_id=lead_id, channel="phone", direction="outbound",
                    status="completed", metrics=metrics, next_action=next_action, interest="warm")
        db.add(call)
        db.flush()
        if state is not None:
            db.add(CallStateRecord(call_id=call.id, version="v1", data=state))
        db.commit()
        db.refresh(call)
        return call


def test_a_call_shows_its_profile_the_engine_and_the_ais_view(api):
    lead = _lead("Sales Card")
    profile = sales_profile.build({"messages": [{"id": 1, "text": "मुझे 2000 pieces चाहिए", "reading": {}}]}).to_dict()
    decision = {"priority": "follow_up", "label": "Follow up", "action": "Call again.", "status": "open",
                "quantity_check": "meets_moq", "reasons": []}
    call = _call(lead.id, state={"sales": profile}, metrics={"lead_engine": decision}, next_action="Send a quote")
    got = api.get(f"/api/calls/{call.uuid}/sales").json()
    assert got["recorded"] and got["profile"]["slots"][0]["field"] == "quantity" and got["engine"] == decision
    assert got["analysis"]["next_action"] == "Send a quote" and got["fields"] == sales_profile.FIELDS
    assert got["priorities"] == lead_engine.LABELS


def test_a_lead_shows_its_newest_recorded_call_and_an_older_call_says_not_recorded(api):
    lead = _lead("Sales Lead")
    old = _call(lead.id, state={"sales": {"slots": [], "objections": [], "signals": [], "missing": [],
                                          "open_questions": []}})
    newest_unrecorded = _call(lead.id, state=None)
    got = api.get(f"/api/leads/{lead.id}/sales").json()
    assert got["call_uuid"] == old.uuid and got["recorded"]  # the newest call WITH a profile
    plain = api.get(f"/api/calls/{newest_unrecorded.uuid}/sales").json()
    assert plain["recorded"] is False and plain["profile"] is None and plain["engine"] is None


def test_unknown_ids_and_a_lead_with_no_calls(api):
    assert api.get("/api/calls/nope/sales").status_code == 404
    assert api.get("/api/leads/999999/sales").status_code == 404
    lead = _lead("No Calls")
    got = api.get(f"/api/leads/{lead.id}/sales").json()
    assert got["call_uuid"] is None and got["recorded"] is False
