"""The sales handoff (SUPER S1-3): a call's sales profile and the lead engine's decision, for the call and lead pages.

Read only. The profile is the one saved with the call's state when it ended (call_states, services/sales_profile.py);
the decision is the one stored in the call's metrics ("lead_engine", services/lead_engine.py). A call that ended before
these were recorded has neither, and says so; nothing is rebuilt or guessed here."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Call, CallStateRecord, Lead
from ..services import lead_engine, sales_profile

router = APIRouter(prefix="/api", tags=["sales"])


def _handoff(db: Session, call: Call) -> dict[str, Any]:
    record = db.scalars(select(CallStateRecord).where(CallStateRecord.call_id == call.id)
                        .order_by(CallStateRecord.id.desc())).first()
    data = record.data if record is not None and isinstance(record.data, dict) else {}
    metrics = call.metrics if isinstance(call.metrics, dict) else {}
    profile = data.get("sales") or None
    return {
        "call_uuid": call.uuid, "call_id": call.id, "at": call.started_at or call.created_at,
        "profile": profile, "engine": metrics.get("lead_engine"),
        "fields": sales_profile.FIELDS, "priorities": lead_engine.LABELS,
        # the after-call AI's view, shown beside the engine's (both are kept; neither overwrites the other)
        "analysis": {"next_action": call.next_action, "interest": call.interest, "rating": call.rating,
                     "objection_tags": metrics.get("objection_tags")},
        "recorded": profile is not None,
    }


@router.get("/calls/{call_uuid}/sales")
def call_sales(call_uuid: str, db: Session = Depends(get_db)):
    call = db.scalar(select(Call).where(Call.uuid == call_uuid))
    if call is None:
        raise HTTPException(404, "Call not found")
    return _handoff(db, call)


@router.get("/leads/{lead_id}/sales")
def lead_sales(lead_id: int, db: Session = Depends(get_db)):
    """The newest call of the lead that has a saved profile; else the newest call (which then says "not recorded")."""
    if db.get(Lead, lead_id) is None:
        raise HTTPException(404, "Lead not found")
    calls = db.scalars(select(Call).where(Call.lead_id == lead_id).order_by(Call.id.desc()).limit(50)).all()
    if not calls:
        return {"call_uuid": None, "recorded": False, "profile": None, "engine": None,
                "fields": sales_profile.FIELDS, "priorities": lead_engine.LABELS, "analysis": None}
    with_state = set(db.scalars(select(CallStateRecord.call_id).where(
        CallStateRecord.call_id.in_([c.id for c in calls]))).all())
    chosen = next((c for c in calls if c.id in with_state), calls[0])
    return _handoff(db, chosen)
