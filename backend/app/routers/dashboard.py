"""Dashboard aggregates.

Scopes: calls / calls_today / connected / connect rate / calls_by_day total+connected+hot are OUTBOUND phone
calls (an inbound call was never dialed); ratings, durations, qualified, end reasons cover ALL phone calls;
inbound calls get their own counters (inbound_today, inbound_missed_today, calls_by_day[].inbound).
Test leads and their calls (roadmap H-A) are left out unless include_tests; `hidden_tests` says how many there are.
Live calls are always counted (a test call still uses a line).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, select, true
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..models import ACTIVE_CALL_STATUSES, Call, Lead
from ..schemas import call_list_out, lead_out
from ..services.reporting import is_outbound, outcome_condition, real_call, real_lead, test_call, test_lead

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])
IST = timezone(timedelta(hours=5, minutes=30))


@router.get("/stats")
def stats(days: int = Query(14, ge=1, le=90), include_tests: bool = False, db: Session = Depends(get_db)):
    now_ist = datetime.now(IST)
    today_start = now_ist.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    since = (now_ist - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    leads_in = true() if include_tests else real_lead()

    leads_total = db.scalar(select(func.count()).select_from(Lead).where(leads_in)) or 0
    interest = {"unknown": 0, "cold": 0, "warm": 0, "hot": 0}
    for k, n in db.execute(select(Lead.interest, func.count()).where(leads_in).group_by(Lead.interest)).all():
        interest[k] = interest.get(k, 0) + n

    def count(*where) -> int:
        return db.scalar(select(func.count()).select_from(Call).where(*where)) or 0

    # business metrics count real phone calls only: browser role-play and team test calls would skew them
    phone = Call.channel == "phone" if include_tests else and_(Call.channel == "phone", real_call())
    outbound = (phone, is_outbound())
    inbound = (phone, Call.direction == "inbound")
    calls_total = count(*outbound)
    calls_today = count(*outbound, Call.created_at >= today_start)
    connected = count(*outbound, Call.answered_at.is_not(None))
    finished = count(*outbound, Call.status.not_in(ACTIVE_CALL_STATUSES))
    inbound_today = count(*inbound, Call.created_at >= today_start)
    inbound_missed_today = count(*inbound, Call.created_at >= today_start, outcome_condition("missed"))
    avg_rating = db.scalar(select(func.avg(Call.rating)).where(phone, Call.rating.is_not(None)))
    avg_dur = db.scalar(select(func.avg(Call.duration_sec)).where(phone, Call.duration_sec.is_not(None),
                                                                  Call.answered_at.is_not(None)))
    qualified = count(phone, Call.qualified.is_(True))
    active = count(Call.status.in_(ACTIVE_CALL_STATUSES))

    hist = {r: 0 for r in range(1, 11)}
    for r, n in db.execute(select(Call.rating, func.count()).where(phone, Call.rating.is_not(None))
                           .group_by(Call.rating)).all():
        if r in hist:
            hist[r] = n

    by_day: dict[str, dict] = {}
    for i in range(days):
        d = (since + timedelta(days=i)).strftime("%Y-%m-%d")
        by_day[d] = {"date": d, "total": 0, "connected": 0, "hot": 0, "inbound": 0}
    rows = db.execute(select(Call.created_at, Call.answered_at, Call.interest, Call.direction)
                      .where(phone, Call.created_at >= since.astimezone(timezone.utc))).all()
    for created, answered, intr, direction in rows:
        d = by_day.get(created.astimezone(IST).strftime("%Y-%m-%d"))
        if d is None:
            continue
        if direction == "inbound":
            d["inbound"] += 1
            continue
        d["total"] += 1
        if answered:
            d["connected"] += 1
        if intr == "hot":
            d["hot"] += 1

    reasons = [{"reason": r or "unknown", "count": n} for r, n in db.execute(
        select(Call.end_reason, func.count()).where(phone, Call.status.not_in(ACTIVE_CALL_STATUSES))
        .group_by(Call.end_reason).order_by(func.count().desc())).all()]

    recent = db.scalars(select(Call).options(selectinload(Call.lead)).where(true() if include_tests else real_call())
                        .order_by(Call.id.desc()).limit(8)).all()
    top = db.scalars(select(Lead).where(Lead.interest == "hot", leads_in)
                     .order_by(Lead.rating.desc().nulls_last(), Lead.last_called_at.desc().nulls_last()).limit(8)).all()
    hidden = {"calls": 0 if include_tests else count(Call.channel == "phone", test_call()),
              "leads": 0 if include_tests else db.scalar(select(func.count()).select_from(Lead).where(test_lead())) or 0}

    return {
        "totals": {
            "leads": leads_total, "calls": calls_total, "calls_today": calls_today, "connected": connected,
            "connect_rate": round(connected / finished, 3) if finished else 0,
            "avg_rating": round(float(avg_rating), 1) if avg_rating is not None else None,
            "avg_duration_sec": round(float(avg_dur), 1) if avg_dur is not None else None,
            "qualified": qualified, "active_calls": active,
            "inbound_today": inbound_today, "inbound_missed_today": inbound_missed_today,
        },
        "interest": interest,
        "rating_histogram": [{"rating": r, "count": n} for r, n in hist.items()],
        "calls_by_day": list(by_day.values()),
        "end_reasons": reasons,
        "recent_calls": [call_list_out(c) for c in recent],
        "top_leads": [lead_out(l) for l in top],
        "hidden_tests": hidden,  # what include_tests would add back (0 and 0 when they are shown)
    }
