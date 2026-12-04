"""Call quality scorecard (SUPER S3-1): GET /api/scorecard (per release, real and test calls apart) and
GET /api/scorecard/calls/{uuid} (one call). Read-only, stored data only (services/scorecard.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..models import Call
from ..services import launch_gate, scorecard
from ..services.reporting import calls_in_range, parse_range

router = APIRouter(prefix="/api/scorecard", tags=["scorecard"])


@router.get("")
def release_scorecard(from_: str | None = Query(None, alias="from"), to: str | None = None,
                      with_calls: bool = False, db: Session = Depends(get_db)):
    """Calls created in the IST range (default: the last 30 days), every finished call: real and test calls are
    scored apart, never mixed. with_calls adds each call's own card."""
    rng = parse_range(from_, to, strict=True)
    out = scorecard.build(db, calls_in_range(db, rng, include_tests=True))
    if not with_calls:
        out.pop("cards", None)
    out["range"] = {"from": rng.start.isoformat(), "to": rng.end.isoformat()}
    return out


@router.get("/calls/{uuid}")
def call_scorecard(uuid: str, db: Session = Depends(get_db)):
    call = db.scalar(select(Call).options(selectinload(Call.lead)).where(Call.uuid == uuid))
    if call is None:
        raise HTTPException(404, "Call not found")
    out = scorecard.build(db, [call])
    return {"card": out["cards"][0], "metrics": out["metrics"], "not_measured": out["not_measured"]}


@router.get("/launch-gate")
def launch_gate_status(from_: str | None = Query(None, alias="from"), to: str | None = None,
                       db: Session = Depends(get_db)):
    """SUPER S3-6: each go-live criterion with its value from the stored calls of the IST range (default 30 days), or
    NOT MEASURED. Read-only."""
    rng = parse_range(from_, to, strict=True)
    out = launch_gate.compute(db, calls_in_range(db, rng, include_tests=True), since=rng.start_utc)
    out["range"] = {"from": rng.start.isoformat(), "to": rng.end.isoformat()}
    return out
