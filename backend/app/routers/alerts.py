"""Alerts: the record of what was sent to the team, and a test send to check the set-up (services/alerts.py)."""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from ..config import get_settings
from ..db import SessionLocal
from ..models import Alert
from ..schemas import iso
from ..services import alerts

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
settings = get_settings()


@router.get("")
def recent_alerts(limit: int = 50) -> dict:
    with SessionLocal() as db:
        rows = db.scalars(select(Alert).order_by(Alert.id.desc()).limit(max(1, min(limit, 200)))).all()
        items = [{"id": a.id, "created_at": iso(a.created_at), "kind": a.kind, "severity": a.severity, "text": a.text,
                  "channels": a.channels, "delivered": a.delivered, "error": a.error} for a in rows]
    return {"channels": alerts.channels(), "items": items}


@router.post("/test")
async def send_test_alert() -> dict:
    """Sends a test alert through every channel set in backend/.env and says how each one went."""
    if not settings.alerts_enabled:
        return {"channels": [], "results": {},
                "detail": "Alerts are switched off: set ALERTS_ENABLED=true in backend/.env and restart the backend."}
    if not alerts.channels():
        return {"channels": [], "results": {},
                "detail": "No alert channel is set: add ALERT_EMAIL_TO with SMTP_HOST / SMTP_USER / SMTP_PASSWORD, "
                          "or ALERT_WEBHOOK_URL, to backend/.env and restart the backend."}
    return {"channels": alerts.channels(), "results": await alerts.send_test()}
