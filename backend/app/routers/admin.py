"""Local-only controls for a safe update (audit 2026-12-02, T-5; WS4b of the P0 plan). ops/deploy.ps1 and
ops/rollback.ps1 use them; a person can too, from this computer (http://localhost:8100/docs).

  GET    /api/admin/drain    whether new calls are paused, and the calls still in progress
  POST   /api/admin/drain    pause new calls: campaigns wait, Call now and browser tests are refused, inbound callers
                             hear the unavailable message (listed as missed calls to call back). Calls in progress go
                             on to their normal end.
  DELETE /api/admin/drain    allow calls again (an update that was called off)
  POST   /api/admin/restart  only while paused with no call in progress: the backend shuts down cleanly and the
                             supervisor (ops/heer-supervisor.ps1) starts it again from D:/Heer-live, the new release.
                             Refused when no supervisor started it: nothing would start it again.

Only from this computer without a proxy in between: the ngrok tunnel and other machines get 403.
"""
from __future__ import annotations

import asyncio
import logging
import signal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import release
from ..security import is_direct_local
from ..services import alerts
from ..services.call_manager import manager
from ..services.repo import run_db

log = logging.getLogger("admin")
router = APIRouter(prefix="/api/admin", tags=["admin"])
EXIT_DELAY_SEC = 0.5  # the answer reaches the deploy script before the shutdown starts


class DrainBody(BaseModel):
    reason: str = Field(default="", max_length=200)  # e.g. "deploy of release 6808351abcde"


def _local_only(request: Request) -> None:
    client = request.client.host if request.client else None
    if not is_direct_local(client, {k.lower(): v for k, v in request.headers.items()}):
        raise HTTPException(403, "Only from the computer Heer runs on")


@router.get("/drain")
async def drain_status(request: Request):
    _local_only(request)
    return await run_db(manager.drain_state)


@router.post("/drain")
async def drain(request: Request, body: DrainBody | None = None):
    _local_only(request)
    manager.start_drain(body.reason if body else "")
    return await run_db(manager.drain_state)


@router.delete("/drain")
async def resume(request: Request):
    _local_only(request)
    manager.stop_drain()
    return await run_db(manager.drain_state)


@router.post("/restart")
async def restart(request: Request, unsupervised: bool = False):
    """unsupervised=true: shut down even though no supervisor will start it again (a person starts it by hand)."""
    _local_only(request)
    problem = await run_db(manager.restart_problem)
    if problem:
        raise HTTPException(409, problem)
    if not release.supervised() and not unsupervised:
        raise HTTPException(409, "This backend was not started by the supervisor (ops/heer-supervisor.ps1): after a "
                                 "restart nothing would start it again. Install the supervisor tasks first.")
    reason = (manager.draining or {}).get("reason") or "an update"
    log.warning("restart for %s: shutting down cleanly (release %s)", reason, release.info()["id"])
    try:  # the supervisor reads it when the process ends: a planned stop, start again at once
        alerts.planned_restart_path().write_text(f"{reason}, release {release.info()['id']}", encoding="utf-8")
    except OSError as e:
        log.warning("planned-restart note not written (the supervisor will wait a few seconds): %s", e)
    asyncio.get_running_loop().call_later(EXIT_DELAY_SEC, _exit)
    return {"ok": True, "release": release.info()["id"], "supervised": release.supervised()}


def _exit() -> None:
    """uvicorn's own Ctrl+C handling: the clean shutdown (lifespan end: dialer, calls, the clean-stop mark) runs, then
    the process ends and the supervisor starts it again."""
    signal.raise_signal(signal.SIGINT)
