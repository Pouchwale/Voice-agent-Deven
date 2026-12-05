"""W3-3.3: when the PC must stay awake for Heer (dialer.keep_awake, GET /api/ops/awake; ops/heer-supervisor.ps1 holds
Windows awake while it says yes). The PC slept ~60 of 140 calling hours in late November (memory: pc-sleep-stops-calls)."""
from __future__ import annotations

from datetime import datetime

from fastapi.testclient import TestClient

from app.main import app
from app.services import dialer
from app.services.compliance import IST

CFG = {"call_window_start": "09:30", "call_window_end": "18:30", "call_days": [0, 1, 2, 3, 4, 5]}  # Mon-Sat
FRIDAY_11 = datetime(2026, 12, 4, 11, 0, tzinfo=IST)
FRIDAY_22 = datetime(2026, 12, 4, 22, 0, tzinfo=IST)
SUNDAY_11 = datetime(2026, 12, 6, 11, 0, tzinfo=IST)


def test_inside_the_calling_window_the_pc_stays_awake():
    keep, why = dialer.keep_awake(CFG, 0, FRIDAY_11)
    assert keep is True and "calling window" in why


def test_at_night_and_on_a_day_off_it_may_sleep():
    assert dialer.keep_awake(CFG, 0, FRIDAY_22)[0] is False
    assert dialer.keep_awake(CFG, 0, SUNDAY_11)[0] is False


def test_a_call_in_progress_keeps_it_awake_at_any_hour():
    keep, why = dialer.keep_awake(CFG, 1, FRIDAY_22)
    assert keep is True and "1 call" in why


def test_the_supervisor_can_ask_the_backend():
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        r = c.get("/api/ops/awake")
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["keep_awake"], bool) and body["why"]
