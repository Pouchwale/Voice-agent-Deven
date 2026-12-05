"""What the PC itself must do for Heer (W3-3.3): read by ops/heer-supervisor.ps1 on this PC."""
from __future__ import annotations

from fastapi import APIRouter

from ..services import dialer
from ..services.agent_config import load_agent_settings
from ..services.call_manager import manager

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/awake")
def awake() -> dict:
    """Must the PC stay awake now (a call in progress, or inside the calling window)? The supervisor holds Windows
    awake while this says yes."""
    keep, why = dialer.keep_awake(load_agent_settings(), len(manager.sessions))
    return {"keep_awake": keep, "why": why}
