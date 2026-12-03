"""The compliance check before every outbound call (audit 2026-12-02, T-12; WS7 of the P0 plan).

Found by the audit: "Call now" never checked the calling window (3 calls went out after hours), a campaign could be set to
"Calls any time", any window could be saved, and nothing recorded consent. Each test below is one of those defects or one
of the plan's acceptance checks. The clock is pinned per test (conftest: Wednesday 2 Dec 2026, 11:00 IST by default).
"""
from __future__ import annotations

import io
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.db import SessionLocal, utcnow
from app.main import app
from app.models import ACTIVE_CALL_STATUSES, ActivityLog, Call, Campaign, CampaignLead, Lead
from app.services import call_manager as cm_mod
from app.services import compliance, inbound_audio, lead_csv, vobiz
from app.services import dialer as dialer_mod
from app.services import session as session_mod
from app.services.call_manager import manager
from app.services.compliance import IST, check, in_window
from app.services.dialer import Dialer, dialer

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM, fake_tts_rest

LOCAL = ("127.0.0.1", 50000)
PREFIX = "+91976"  # this file's leads (cleanup ends only their calls)
WED = datetime(2026, 12, 2, tzinfo=IST)  # a Wednesday
SUN = datetime(2026, 12, 6, tzinfo=IST)  # a Sunday
CFG = {"call_window_start": "09:30", "call_window_end": "19:30", "call_days": [0, 1, 2, 3, 4, 5, 6],
       "require_consent": False, "consent_valid_days": 7}


class _Lead:
    def __init__(self, status: str = "new", consent_at: datetime | None = None):
        self.id, self.status, self.consent_at = 1, status, consent_at


def at(day: datetime, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return day.replace(hour=int(h), minute=int(m))


def _clock(monkeypatch, when: datetime) -> None:
    monkeypatch.setattr(compliance, "ist_now", lambda: when)


# ---------------------------------------------------------------- the rules themselves
def test_a_window_that_ends_before_it_starts_goes_across_midnight():
    assert in_window("23:30", "22:00", "06:00") and in_window("05:59", "22:00", "06:00")
    assert not in_window("12:00", "22:00", "06:00")
    assert in_window("09:30", "09:30", "19:30") and in_window("19:30", "09:30", "19:30")  # both ends included
    assert not in_window("19:31", "09:30", "19:30") and not in_window("09:29", "09:30", "19:30")


def test_inside_the_window_on_a_calling_day_is_allowed():
    d = check(_Lead(), CFG, at(WED, "11:00"))
    assert (d.allowed, d.code) == (True, "ok")


def test_outside_the_window_or_the_days_is_refused_and_says_when_calls_go_out():
    early = check(_Lead(), CFG, at(WED, "09:29"))
    assert (early.allowed, early.code) == (False, "outside_window")
    assert "09:30 to 19:30" in early.message and "every day" in early.message
    late = check(_Lead(), CFG, at(WED, "19:31"))
    assert (late.allowed, late.code) == (False, "outside_window")
    weekdays = {**CFG, "call_days": [0, 1, 2, 3, 4]}
    sunday = check(_Lead(), weekdays, at(SUN, "11:00"))
    assert (sunday.allowed, sunday.code) == (False, "outside_days")
    assert "Sunday" in sunday.message and "Mon, Tue, Wed, Thu, Fri" in sunday.message


def test_no_window_setting_can_reach_outside_nine_to_nine():
    """An older saved window wider than the outer bounds is cut down to them; the outer bounds can't be overridden."""
    wide = {**CFG, "call_window_start": "07:00", "call_window_end": "23:00"}
    for hhmm in ("08:59", "21:01", "23:00", "03:00"):
        d = check(_Lead(), wide, at(WED, hhmm))
        assert (d.allowed, d.code) == (False, "outside_legal_hours"), hhmm
        assert not compliance.calling_now(wide, at(WED, hhmm)), hhmm  # a campaign doesn't even plan a call
    assert check(_Lead(), wide, at(WED, "09:00")).allowed and check(_Lead(), wide, at(WED, "21:00")).allowed
    assert "09:00 to 21:00" in check(_Lead(), wide, at(WED, "23:00")).message  # says the hours that really apply


def test_a_call_back_the_customer_asked_for_may_go_outside_the_window_with_its_reason():
    asked = "Customer asked: call after 8 pm"
    d = check(_Lead(), CFG, at(WED, "20:15"), purpose="callback", callback_reason=asked)
    assert (d.allowed, d.code) == (True, "callback_override") and asked in d.message
    weekdays = {**CFG, "call_days": [0, 1, 2, 3, 4]}
    d = check(_Lead(), weekdays, at(SUN, "11:00"), purpose="callback", callback_reason=asked)
    assert (d.allowed, d.code) == (True, "callback_override")
    # inside the window a call-back is simply a call
    assert check(_Lead(), CFG, at(WED, "11:00"), purpose="callback", callback_reason=asked).code == "ok"


def test_the_call_back_override_needs_a_reason_and_never_passes_the_outer_bounds_or_do_not_call():
    for reason in (None, "", "   "):
        d = check(_Lead(), CFG, at(WED, "20:15"), purpose="callback", callback_reason=reason)
        assert (d.allowed, d.code) == (False, "outside_window"), reason
    # only a call-back may use it: a campaign or "Call now" with a reason is still refused
    for purpose in ("campaign", "manual"):
        d = check(_Lead(), CFG, at(WED, "20:15"), purpose=purpose, callback_reason="asked")
        assert (d.allowed, d.code) == (False, "outside_window"), purpose
    for hhmm in ("21:01", "07:30"):
        d = check(_Lead(), CFG, at(WED, hhmm), purpose="callback", callback_reason="asked")
        assert (d.allowed, d.code) == (False, "outside_legal_hours"), hhmm
    d = check(_Lead("dnc"), CFG, at(WED, "11:00"), purpose="callback", callback_reason="asked")
    assert (d.allowed, d.code) == (False, "dnc")


def test_do_not_call_is_refused_on_every_path_at_every_hour():
    for purpose in ("manual", "campaign", "callback"):
        for hhmm in ("11:00", "20:15", "23:00"):
            d = check(_Lead("dnc"), CFG, at(WED, hhmm), purpose=purpose, callback_reason="asked")
            assert (d.allowed, d.code) == (False, "dnc"), (purpose, hhmm)


def test_consent_is_checked_only_when_required_and_must_be_recent():
    now = at(WED, "11:00")
    assert check(_Lead(), CFG, now).allowed  # off (today's setting): no consent needed
    on = {**CFG, "require_consent": True}
    assert check(_Lead(), on, now).code == "no_consent"
    assert check(_Lead(consent_at=now - timedelta(days=3)), on, now).code == "ok"
    expired = check(_Lead(consent_at=now - timedelta(days=8)), on, now)
    assert (expired.allowed, expired.code) == (False, "consent_expired") and "7 days" in expired.message
    assert check(_Lead(consent_at=now - timedelta(days=8)), {**on, "consent_valid_days": 30}, now).allowed
    # a stored time without a zone is UTC (how the database keeps times)
    naive = (now - timedelta(days=6, hours=23)).astimezone(timezone.utc).replace(tzinfo=None)
    assert check(_Lead(consent_at=naive), on, now).code == "ok"
    # a call-back outside the window still needs consent when consent is required
    assert check(_Lead(), on, at(WED, "20:15"), purpose="callback", callback_reason="asked").code == "no_consent"


def test_every_decision_is_written_to_the_log(caplog):
    caplog.set_level("INFO", logger="compliance")
    compliance.logged(check(_Lead(), CFG, at(WED, "20:15")), 41, "manual")
    compliance.logged(check(_Lead(), CFG, at(WED, "11:00")), 42, "campaign")
    lines = [r.getMessage() for r in caplog.records if r.name == "compliance"]
    assert any("lead 41 (manual) refused: outside_window" in line for line in lines)
    assert any("lead 42 (campaign) may be called: ok" in line for line in lines)


# ---------------------------------------------------------------- Call now (the API)
def _end_my_calls() -> None:
    with SessionLocal() as db:
        uuids = list(db.scalars(select(Call.uuid).where(Call.status.in_(ACTIVE_CALL_STATUSES),
                                                        Call.to_number.like(f"{PREFIX}%"))).all())
        if uuids:
            db.execute(update(Call).where(Call.uuid.in_(uuids)).values(status="failed", end_reason="error",
                                                                       ended_at=utcnow()))
            db.commit()
    for u in uuids:
        manager.prepared.pop(u, None)


@pytest.fixture()
def client(monkeypatch):
    FakeSTT.instances.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(session_mod, "stream_reply", ScriptedLLM(["जी बिल्कुल।"]))
    monkeypatch.setattr(cm_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    dialed: list[str] = []

    async def fake_make_call(call_uuid, to, max_sec, caller_name=""):
        dialed.append(to)
        return f"vobiz-{call_uuid[:8]}"

    async def fake_hangup(pid):
        return True

    monkeypatch.setattr(vobiz, "make_call", fake_make_call)
    monkeypatch.setattr(vobiz, "hangup_call", fake_hangup)
    with SessionLocal() as db:  # running campaigns left by other tests would be dialed by this test's app
        parked = list(db.scalars(select(Campaign.id).where(Campaign.status == "running")).all())
        if parked:
            db.execute(update(Campaign).where(Campaign.id.in_(parked)).values(status="paused"))
            db.commit()
    try:
        with TestClient(app, client=LOCAL) as c:
            c.portal.call(dialer.stop)  # campaigns here are driven by hand
            c.dialed = dialed
            yield c
    finally:
        _end_my_calls()
        if parked:
            with SessionLocal() as db:
                db.execute(update(Campaign).where(Campaign.id.in_(parked), Campaign.status == "paused")
                           .values(status="running"))
                db.commit()


_n = iter(range(10000, 99999))


def _lead(status: str = "new", consent_at: datetime | None = None) -> dict:
    phone = f"{PREFIX}{next(_n):07d}"
    with SessionLocal() as db:
        lead = Lead(name="Compliance Lead", phone=phone, status=status, consent_at=consent_at)
        db.add(lead)
        db.commit()
        return {"id": lead.id, "phone": phone}


def _calls_of(lead_id: int) -> list[Call]:
    with SessionLocal() as db:
        return list(db.scalars(select(Call).where(Call.lead_id == lead_id)).all())


def _untouched(lead: dict) -> bool:
    with SessionLocal() as db:
        row = db.get(Lead, lead["id"])
        return (row.status, row.attempts or 0, row.last_called_at) == ("new", 0, None) and _calls_of(lead["id"]) == []


def test_call_now_outside_the_window_is_refused_before_any_row_or_provider_request(client, monkeypatch):
    """The audit's finding: 3 "Call now" calls went out after hours. Now refused, nothing written, nobody rung."""
    _clock(monkeypatch, at(WED, "20:05"))
    lead = _lead()
    r = client.post("/api/calls", json={"lead_id": lead["id"]})
    assert r.status_code == 409, r.text
    assert "Outside the calling window" in r.json()["detail"] and "09:30 to 19:30" in r.json()["detail"]
    assert client.dialed == [] and _untouched(lead)
    _clock(monkeypatch, at(WED, "11:00"))  # inside the window the same button works
    assert client.post("/api/calls", json={"lead_id": lead["id"]}).status_code == 201
    assert client.dialed == [lead["phone"]]


def test_a_call_back_with_its_reason_goes_out_after_the_window_never_after_nine(client, monkeypatch):
    lead = _lead()
    _clock(monkeypatch, at(WED, "21:10"))
    r = client.post("/api/calls", json={"lead_id": lead["id"], "callback_reason": "Customer asked: after 8 pm"})
    assert r.status_code == 409 and "21:00" in r.json()["detail"], r.text
    assert client.dialed == [] and _untouched(lead)

    _clock(monkeypatch, at(WED, "20:15"))
    assert client.post("/api/calls", json={"lead_id": lead["id"], "callback_reason": "  "}).status_code == 409
    r = client.post("/api/calls", json={"lead_id": lead["id"], "callback_reason": "Customer asked: after 8 pm"})
    assert r.status_code == 201, r.text
    assert client.dialed == [lead["phone"]]

    def entry() -> str | None:
        with SessionLocal() as db:
            return db.scalar(select(ActivityLog.summary).where(ActivityLog.action == "call.start",
                                                               ActivityLog.summary.like("%Customer asked: after 8 pm%")))

    end = time.time() + 5
    while entry() is None and time.time() < end:
        time.sleep(0.05)
    assert entry() and entry().startswith("Started a call-back to")  # the reason is kept with the call


def test_do_not_call_is_refused_through_the_api_even_as_a_call_back(client, monkeypatch):
    lead = _lead("dnc")
    for body in ({"lead_id": lead["id"]}, {"lead_id": lead["id"], "callback_reason": "asked"}):
        r = client.post("/api/calls", json=body)
        assert r.status_code == 409 and "Do-Not-Call" in r.json()["detail"], r.text
    assert client.dialed == [] and _calls_of(lead["id"]) == []


def test_with_consent_required_a_lead_without_recent_consent_is_not_rung(client, monkeypatch):
    assert client.put("/api/settings", json={"require_consent": True}).status_code == 200  # reset after the test
    none, old = _lead(), _lead(consent_at=utcnow() - timedelta(days=30))
    for lead, words in ((none, "No consent recorded"), (old, "older than 7 days")):
        r = client.post("/api/calls", json={"lead_id": lead["id"]})
        assert r.status_code == 409 and words in r.json()["detail"], r.text
    assert client.dialed == []
    fresh = _lead(consent_at=utcnow() - timedelta(days=1))
    assert client.post("/api/calls", json={"lead_id": fresh["id"]}).status_code == 201
    assert client.dialed == [fresh["phone"]]


def test_a_lead_keeps_its_consent_through_the_api(client):
    r = client.post("/api/leads", json={"name": "Consent API", "phone": "9760000101", "consent_source": "web form",
                                        "consent_at": "2026-12-01T10:30:00+05:30"})
    assert r.status_code in (200, 201), r.text
    lead = r.json()
    assert lead["consent_source"] == "web form" and lead["consent_at"].startswith("2026-12-01T05:00:00")
    r = client.patch(f"/api/leads/{lead['id']}", json={"consent_source": "WhatsApp opt-in"})
    assert r.status_code == 200 and r.json()["consent_source"] == "WhatsApp opt-in", r.text
    assert r.json()["consent_at"].startswith("2026-12-01T05:00:00")


# ---------------------------------------------------------------- campaigns
def _campaign(leads: list[dict]) -> int:
    with SessionLocal() as db:
        camp = Campaign(name="compliance", status="running", concurrency=5, max_attempts=2, retry_delay_min=15,
                        respect_call_window=False)  # the old "Calls any time": no longer honoured
        db.add(camp)
        db.flush()
        for lead in leads:
            db.add(CampaignLead(campaign_id=camp.id, lead_id=lead["id"], status="pending", attempts=0))
        db.commit()
        return camp.id


def _items(cid: int) -> list[CampaignLead]:
    with SessionLocal() as db:
        return list(db.scalars(select(CampaignLead).where(CampaignLead.campaign_id == cid)
                               .order_by(CampaignLead.id)).all())


def _free_lines(monkeypatch) -> None:
    with SessionLocal() as db:  # calls other tests left open must not use up the lines this test needs
        open_calls = len(db.scalars(select(Call.id).where(Call.channel == "phone",
                                                          Call.status.in_(ACTIVE_CALL_STATUSES))).all())
    monkeypatch.setattr(dialer_mod, "GLOBAL_MAX_CONCURRENT", open_calls + 20)


def _stop(cid: int) -> None:
    with SessionLocal() as db:
        db.execute(update(Campaign).where(Campaign.id == cid).values(status="paused"))
        db.commit()


def test_a_campaign_set_to_call_any_time_waits_for_the_window(client, monkeypatch, caplog):
    _free_lines(monkeypatch)
    leads = [_lead(), _lead()]
    cid = _campaign(leads)
    caplog.set_level("INFO", logger="compliance")
    try:
        _clock(monkeypatch, at(WED, "20:30"))
        client.portal.call(Dialer()._tick)
        assert client.dialed == []
        assert [(it.status, it.attempts) for it in _items(cid)] == [("pending", 0)] * 2  # no attempt used
        # outside the window the dialer plans nothing: no call even reaches the check before dialing
        assert not [r for r in caplog.records if r.name == "compliance"]
        _clock(monkeypatch, at(WED, "11:00"))
        client.portal.call(Dialer()._tick)
        assert sorted(client.dialed) == sorted(lead["phone"] for lead in leads)
    finally:
        _stop(cid)


def test_a_campaign_whose_window_closes_while_dialing_is_put_back_with_the_attempt_kept(client, monkeypatch):
    """Planned at 19:29:59, dialed at 19:31: the check before the call refuses, the items go back unchanged."""
    _free_lines(monkeypatch)
    leads = [_lead(), _lead()]
    cid = _campaign(leads)
    monkeypatch.setattr(dialer_mod, "in_call_window", lambda cfg: True)  # the plan still saw the window open
    _clock(monkeypatch, at(WED, "19:31"))
    try:
        client.portal.call(Dialer()._tick)
        assert client.dialed == [] and all(_calls_of(lead["id"]) == [] for lead in leads)
        assert [(it.status, it.attempts, it.last_call_uuid, it.skip_reason) for it in _items(cid)] == \
            [("pending", 0, None, None)] * 2
        with SessionLocal() as db:
            assert db.get(Campaign, cid).status == "running"  # not paused, not failed: it carries on tomorrow
    finally:
        _stop(cid)


def test_a_campaign_skips_do_not_call_and_no_consent_leads_and_says_why(client, monkeypatch):
    _free_lines(monkeypatch)
    assert client.put("/api/settings", json={"require_consent": True}).status_code == 200  # reset after the test
    ok = _lead(consent_at=utcnow() - timedelta(days=1))
    no_consent, dnc_later = _lead(), _lead()
    cid = _campaign([ok, no_consent, dnc_later])
    with SessionLocal() as db:  # marked Do-Not-Call after the campaign was made
        db.get(Lead, dnc_later["id"]).status = "dnc"
        db.commit()
    try:
        client.portal.call(Dialer()._tick)
        assert client.dialed == [ok["phone"]]
        got = {it.lead_id: (it.status, it.skip_reason) for it in _items(cid)}
        assert got[no_consent["id"]] == ("skipped", "no_consent")
        assert got[dnc_later["id"]] == ("skipped", "dnc")
        assert got[ok["id"]][0] == "dialing"
        reasons = {row["lead"]["id"]: row["skip_reason"] for row in client.get(f"/api/campaigns/{cid}").json()["items"]}
        assert reasons[no_consent["id"]] == "no_consent" and reasons[ok["id"]] is None
    finally:
        _stop(cid)


# ---------------------------------------------------------------- settings
def test_a_window_outside_nine_to_nine_or_ending_before_it_starts_cannot_be_saved(client):
    for patch in ({"call_window_start": "08:30"}, {"call_window_end": "21:30"},
                  {"call_window_start": "10:00", "call_window_end": "09:45"},
                  {"call_window_start": "10:00", "call_window_end": "10:00"},
                  {"call_window_end": "09:15"}):  # before the saved start (09:30)
        r = client.put("/api/settings", json=patch)
        assert r.status_code == 422, (patch, r.text)
    r = client.put("/api/settings", json={"call_window_start": "9:00", "call_window_end": "21:00"})
    assert r.status_code == 200 and (r.json()["call_window_start"], r.json()["call_window_end"]) == ("09:00", "21:00")


def test_calling_days_and_consent_validity_are_checked(client):
    for patch in ({"call_days": []}, {"call_days": [7]}, {"call_days": ["x"]}, {"call_days": "1,2"},
                  {"consent_valid_days": 0}, {"consent_valid_days": 400}, {"require_consent": "maybe"}):
        assert client.put("/api/settings", json=patch).status_code == 422, patch
    r = client.put("/api/settings", json={"call_days": ["3", 1, 1], "consent_valid_days": 30})
    assert r.status_code == 200 and r.json()["call_days"] == [1, 3] and r.json()["consent_valid_days"] == 30


# ---------------------------------------------------------------- consent from a CSV
def test_consent_dates_from_a_csv_are_read_as_ist_and_never_from_the_future():
    now = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)
    utc = timezone.utc
    assert lead_csv.consent_time("2026-12-01", now) == datetime(2026, 11, 30, 18, 30, tzinfo=utc)  # start of day IST
    assert lead_csv.consent_time("01/12/2026 10:30", now) == datetime(2026, 12, 1, 5, 0, tzinfo=utc)  # day first
    assert lead_csv.consent_time("01-12-2026", now) == datetime(2026, 11, 30, 18, 30, tzinfo=utc)
    assert lead_csv.consent_time("2026-12-01T10:30:00+05:30", now) == datetime(2026, 12, 1, 5, 0, tzinfo=utc)
    assert lead_csv.consent_time("2026-12-01T05:00:00Z", now) == datetime(2026, 12, 1, 5, 0, tzinfo=utc)
    for bad in ("yesterday", "31/31/2026", "12/25/2026", "2027-01-01", ""):
        assert lead_csv.consent_time(bad, now) is None, bad


def test_a_lead_csv_with_consent_columns_imports_them_and_reports_a_date_it_cannot_read(client):
    csv_text = ("name,phone,consent source,consent date\n"
                "Consent One,9760000201,Website form,01/12/2026\n"
                "Consent Two,9760000202,WhatsApp,someday\n"
                "Consent Three,9760000203,,\n")
    r = client.post("/api/leads/import", files={"file": ("leads.csv", io.BytesIO(csv_text.encode()), "text/csv")})
    assert r.status_code == 200 and r.json()["imported"] == 3, r.text
    assert any("consent date 'someday' not understood" in e for e in r.json()["errors"])
    with SessionLocal() as db:
        got = {lead.name: (lead.consent_source, lead.consent_at) for lead in db.scalars(
            select(Lead).where(Lead.phone.in_(("+919760000201", "+919760000202", "+919760000203")))).all()}
    one = got["Consent One"][1]
    one = one if one.tzinfo else one.replace(tzinfo=timezone.utc)
    assert got["Consent One"][0] == "Website form" and one == datetime(2026, 11, 30, 18, 30, tzinfo=timezone.utc)
    assert got["Consent Two"] == ("WhatsApp", None)  # no readable date: no consent (refused while it is required)
    assert got["Consent Three"] == (None, None)
