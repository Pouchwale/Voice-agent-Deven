"""One compliance check before every outbound phone call (audit 2026-12-02, T-12; WS7 of the P0 plan).

Until now the calling window held only for campaigns that had it switched on, "Call now" never checked it (3 calls went
out after hours), any window could be saved, and Do-Not-Call was only our own lead status. Every outbound path (Call now,
campaigns, call-backs) goes through call_manager.start_phone_call, which asks check() before it writes anything or asks
any provider; the dialer asks calling_now() before it plans a campaign's calls.

Rules, in order:
  1. Do-Not-Call: a lead marked Do-Not-Call is never dialed.
  2. The calling days (Settings call_days; every day unless the team changes it) and the calling window (call_window_start
     to call_window_end, IST), inside the outer bounds LEGAL_START to LEGAL_END. A call-back the customer asked for may be
     placed outside the window and days, with the reason written, but never outside the outer bounds.
  3. Consent (Settings require_consent, off until counsel signs off): the lead's consent_at, no older than
     consent_valid_days. Turned on today it would refuse every lead: none has consent data yet.
Every decision is logged ("compliance: ..."). The outer bounds and the consent rules are for counsel to confirm (plan D9).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

log = logging.getLogger("compliance")

IST = timezone(timedelta(hours=5, minutes=30))
LEGAL_START, LEGAL_END = "09:00", "21:00"  # no outbound call outside these hours, whatever the window says (D9a)
WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
WINDOW_CODES = ("outside_window", "outside_days", "outside_legal_hours")  # the dialer tries these again later


@dataclass(frozen=True)
class Decision:
    allowed: bool
    code: str      # ok | callback_override | dnc | outside_window | outside_days | outside_legal_hours | no_consent |
                   # consent_expired
    message: str   # shown on the dashboard when refused


def ist_now() -> datetime:
    """Now in IST (tests set their own clock here)."""
    return datetime.now(IST)


def in_window(hhmm: str, start: str, end: str) -> bool:
    """`hhmm` (HH:MM) inside start..end, both included; a window that ends before it starts goes across midnight."""
    return start <= hhmm <= end if start <= end else (hhmm >= start or hhmm <= end)


def _window(cfg: dict[str, Any]) -> tuple[str, str]:
    """The calling window, kept inside the outer bounds even if an older setting is wider."""
    start = str(cfg.get("call_window_start") or LEGAL_START)[:5]
    end = str(cfg.get("call_window_end") or LEGAL_END)[:5]
    return max(start, LEGAL_START), min(end, LEGAL_END)


def _days(cfg: dict[str, Any]) -> list[int]:
    days = cfg.get("call_days")
    return sorted({int(d) for d in days}) if isinstance(days, list) and days else list(range(7))


def calling_now(cfg: dict[str, Any], now: datetime | None = None) -> bool:
    """Inside the calling days and the calling window right now (what a campaign may dial)."""
    now = (now or ist_now()).astimezone(IST)
    start, end = _window(cfg)
    return now.weekday() in _days(cfg) and in_window(now.strftime("%H:%M"), start, end)


def _when_again(cfg: dict[str, Any]) -> str:
    start, end = _window(cfg)
    days = _days(cfg)
    on = "every day" if len(days) == 7 else ", ".join(WEEKDAY_NAMES[d][:3] for d in days)
    return f"Calls go out {on}, {start} to {end} IST."


def check(lead: Any, cfg: dict[str, Any], now: datetime | None = None, *, purpose: str = "manual",
          callback_reason: str | None = None) -> Decision:
    """May this lead be phoned now? `lead`: anything with status, consent_at (and id). purpose: "manual" (Call now),
    "campaign" or "callback" (a call-back the customer asked for: callback_reason says so, in a few words)."""
    now = (now or ist_now()).astimezone(IST)
    hhmm = now.strftime("%H:%M")
    if getattr(lead, "status", None) == "dnc":
        return Decision(False, "dnc", "Lead is marked Do-Not-Call")
    if not in_window(hhmm, LEGAL_START, LEGAL_END):
        return Decision(False, "outside_legal_hours", f"No calls outside {LEGAL_START} to {LEGAL_END} IST, not even a "
                                                      f"call-back the customer asked for. {_when_again(cfg)}")
    override = purpose == "callback" and bool((callback_reason or "").strip())
    start, end = _window(cfg)
    if now.weekday() not in _days(cfg) and not override:
        return Decision(False, "outside_days", f"Not a calling day ({WEEKDAY_NAMES[now.weekday()]}). "
                                               f"{_when_again(cfg)}")
    if not in_window(hhmm, start, end) and not override:
        return Decision(False, "outside_window", f"Outside the calling window ({start} to {end} IST). "
                                                 f"{_when_again(cfg)}")
    if cfg.get("require_consent", False):
        consent_at = getattr(lead, "consent_at", None)
        if consent_at is None:
            return Decision(False, "no_consent", "No consent recorded for this lead (Settings: consent is required).")
        if consent_at.tzinfo is None:
            consent_at = consent_at.replace(tzinfo=timezone.utc)
        valid_days = int(cfg.get("consent_valid_days") or 0)
        if now - consent_at > timedelta(days=valid_days):
            return Decision(False, "consent_expired", f"The lead's consent is older than {valid_days} days.")
    if override and not (now.weekday() in _days(cfg) and in_window(hhmm, start, end)):
        return Decision(True, "callback_override", f"Call-back the customer asked for: {callback_reason.strip()[:200]}")
    return Decision(True, "ok", "")


def logged(decision: Decision, lead_id: int, purpose: str) -> Decision:
    """Every decision goes into the log (the plan's acceptance: decisions appear in the log)."""
    if decision.allowed:
        log.info("compliance: lead %s (%s) may be called: %s%s", lead_id, purpose, decision.code,
                 f" ({decision.message})" if decision.message else "")
    else:
        log.warning("compliance: lead %s (%s) refused: %s (%s)", lead_id, purpose, decision.code, decision.message)
    return decision
