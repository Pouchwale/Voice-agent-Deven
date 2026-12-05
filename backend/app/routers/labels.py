"""The team's labelling page (SUPER wave 3, W3-2.1; services/labels.py). Local only: the customer lines, recordings and
STT clips it serves never leave this PC, and nothing here sends anything anywhere."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..services import labels

router = APIRouter(prefix="/api/labels", tags=["labels"])


class LineLabelIn(BaseModel):
    by: str
    transcript: dict[str, Any] | None = None
    reading: dict[str, Any] | None = None


class LeadLabelIn(BaseModel):
    by: str
    priority: str | None = None
    outcome: str | None = None


class SttLabelIn(BaseModel):
    by: str
    text: str | None = None
    skip: bool = False


def _fail(e: labels.LabelError) -> HTTPException:
    return HTTPException(e.status, str(e))


@router.get("/calls")
def calls(by: str | None = None, db: Session = Depends(get_db)):
    return {"calls": labels.list_calls(db, by), "summary": labels.summary(db)}


@router.get("/calls/{call_id}")
def call_task(call_id: int, by: str = Query(...), db: Session = Depends(get_db)):
    try:
        return labels.call_task(db, call_id, by)
    except labels.LabelError as e:
        raise _fail(e) from e


@router.post("/calls/{call_id}/lines/{turn_id}")
def save_line(call_id: int, turn_id: int, body: LineLabelIn, db: Session = Depends(get_db)):
    try:
        return labels.save_line(db, call_id, turn_id, body.by, transcript=body.transcript, reading=body.reading)
    except labels.LabelError as e:
        raise _fail(e) from e


@router.post("/calls/{call_id}/lead")
def save_lead(call_id: int, body: LeadLabelIn, db: Session = Depends(get_db)):
    try:
        return labels.save_lead(db, call_id, body.by, {"priority": body.priority, "outcome": body.outcome})
    except labels.LabelError as e:
        raise _fail(e) from e


@router.get("/stt")
def stt(by: str = Query(...), db: Session = Depends(get_db)):
    try:
        return labels.stt_task(db, by)
    except labels.LabelError as e:
        raise _fail(e) from e


@router.get("/stt/{n}/audio")
def stt_audio(n: str):
    try:
        return FileResponse(labels.stt_clip(n), media_type="audio/wav")
    except labels.LabelError as e:
        raise _fail(e) from e


@router.post("/stt/{n}")
def save_stt(n: str, body: SttLabelIn, db: Session = Depends(get_db)):
    try:
        return labels.save_stt(db, n, body.by, {"text": body.text, "skip": body.skip})
    except labels.LabelError as e:
        raise _fail(e) from e


@router.get("/paid-runs")
def paid_runs(db: Session = Depends(get_db)):
    """W3-2.4: what each paid run unlocks, what it costs, which labels it needs and whether it is ready (read only)."""
    from ..services import paid_runs as runs
    return runs.status(db)
