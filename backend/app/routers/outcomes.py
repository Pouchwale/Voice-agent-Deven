"""Sales results (roadmap H-B): each lead's results, adding one (or a correction), and a sheet import with a preview.

Nothing here edits or deletes a result: the ledger only grows (services/outcomes.py)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Lead
from ..services import audit, lead_csv, outcomes

router = APIRouter(prefix="/api", tags=["outcomes"])
settings = get_settings()


def _lead(db: Session, lead_id: int) -> Lead:
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(404, "Lead not found")
    return lead


@router.get("/leads/{lead_id}/outcomes")
def lead_outcomes(lead_id: int, db: Session = Depends(get_db)):
    _lead(db, lead_id)
    return outcomes.lead_results(db, lead_id)


@router.post("/leads/{lead_id}/outcomes", status_code=201)
def add_outcome(lead_id: int, body: dict[str, Any] = Body(...), db: Session = Depends(get_db)):
    """One result: {stage, happened_on (day first, or YYYY-MM-DD), value_inr, lost_reason, note, entered_by,
    corrects_id (the result it replaces, for a correction)}. 422 with the reason when it can't be saved."""
    lead = _lead(db, lead_id)
    try:
        row = outcomes.add(db, lead_id, body)
    except outcomes.OutcomeError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from None
    audit.record(db, area="leads", action="lead.outcome", summary=outcomes.describe(row, lead), target_type="lead",
                 target_id=lead_id, details={"outcome_id": row.id, "corrects_id": row.corrects_id})
    db.commit()
    return outcomes.lead_results(db, lead_id)


@router.get("/outcomes/template")
def template():
    return Response(outcomes.TEMPLATE_CSV, media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="sales-results-template.csv"'})


def _plan(db: Session, file: UploadFile, entered_by: str, commit: bool) -> dict[str, Any]:
    raw = lead_csv.read_upload(file)
    try:
        if commit:
            return outcomes.commit(db, raw, entered_by, allow_international=settings.allow_international)
        result = outcomes.plan(db, raw, entered_by, allow_international=settings.allow_international)
        result.pop("_adds", None)
        return result
    except outcomes.OutcomeError as e:
        db.rollback()
        raise HTTPException(400, str(e)) from None


@router.post("/outcomes/import/preview")
def import_preview(file: UploadFile = File(...), entered_by: str = Form(""), db: Session = Depends(get_db)):
    """What the sheet would add, row by row (new, already imported, or a problem). Changes nothing."""
    return _plan(db, file, entered_by, commit=False)


@router.post("/outcomes/import")
def import_sheet(file: UploadFile = File(...), entered_by: str = Form(""), db: Session = Depends(get_db)):
    """Adds every new row of the sheet, all or nothing; rows imported before are never added twice."""
    result = _plan(db, file, entered_by, commit=True)
    if result["added"]:
        audit.record(db, area="leads", action="lead.outcome_import",
                     summary=f"Imported {result['added']} sales result(s) from a sheet "
                             f"(by {result['entered_by'] or 'the names in the sheet'})"
                             + (f"; {result['counts']['already']} were already in" if result["counts"]["already"] else ""),
                     details={"added": result["added"], "already": result["counts"]["already"]})
    db.commit()
    return result
