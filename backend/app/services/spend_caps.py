"""Hard spending limits on AI (roadmap F2): one per calendar month on all AI use, a smaller one on reviews, and one per
review run. They count what F1 records (services/metering.py: the ai_usage rows, plus the calls in progress, whose
records are written when they end), in US$ at the price of the day (services/ai_prices.py). The amounts are settings.

What a limit stops, and what it never stops:
- All AI, per month (ai_month_cap_usd): no new outbound call is dialled, no browser test call starts, and no review
  starts or goes on. A call in progress always finishes, with its after-call analysis, and inbound callers are still
  answered: a customer calling us is never turned away by our own limit. So a month can end a little over its limit,
  by the calls that were already talking.
- Reviews, per month (review_month_cap_usd) and per run (review_run_cap_usd): every request of a review run is checked
  before it is sent, against what the run and the month have spent so far plus the run's requests on their way, each
  counted at its highest likely cost (all its text as input tokens, its whole answer allowance as output). A run that
  could go over stops cleanly: it is marked failed with the reason and the team gets an alert. After a stop by the
  limit per run, automatic reviews wait until a person runs one (the same calls would only hit it again).
- Alerts: once a month each, when the month passes 80 % of a monthly limit and when it reaches it.
- Only a model with a price can be limited: a review model without one can't be chosen or run, and no call is dialled
  while OPENAI_MODEL has none.

The month is OpenAI's own (UTC: it starts at 5:30 am India time on the 1st), so it matches OpenAI's usage pages. A
request whose tokens OpenAI never reports (a reply cut off mid-stream) has no cost in the records, so it isn't counted.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import case, func, select

from . import alerts, metering
from .ai_prices import price

log = logging.getLogger("spend_caps")

MONTH_KEY, REVIEW_MONTH_KEY, RUN_KEY = "ai_month_cap_usd", "review_month_cap_usd", "review_run_cap_usd"
WARN_SHARE = 0.8  # the early warning: this share of a monthly limit
# The opening of a run's error when the limit per run stopped it (automatic reviews then wait for a person)
RUN_STOP = "Stopped by the limit per review run"
SETTINGS_PLACE = "Settings → AI spending"
CALLS_STOP = ("New outbound and test calls are refused and reviews stop; calls in progress finish and inbound calls are "
              "still answered.")
REVIEWS_STOP = "Reviews stop; calls go on."

_alerted: set[str] = set()  # alerts already sent ("<limit>_<80|full>_<month>", "run_<id>"): each goes once


class CapReached(Exception):
    """A spending limit stops this request: nothing was sent."""


@dataclass(frozen=True)
class Caps:
    month: float         # US$ a month, all AI
    review_month: float  # US$ a month, reviews
    run: float           # US$ per review run

    @classmethod
    def of(cls, cfg: dict[str, Any]) -> Caps:
        from ..defaults import DEFAULT_AGENT_SETTINGS

        def usd(key: str) -> float:
            try:
                value = float(cfg.get(key))
            except (TypeError, ValueError):
                value = 0.0
            return value if value > 0 else float(DEFAULT_AGENT_SETTINGS[key])  # (a broken value never means "no limit")

        return cls(usd(MONTH_KEY), usd(REVIEW_MONTH_KEY), usd(RUN_KEY))


def reset() -> None:
    """Forget which alerts were sent (tests)."""
    _alerted.clear()


# ------------------------------------------------------------------------------------------------ what was spent
def month_start(now: datetime | None = None) -> datetime:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_spend(now: datetime | None = None) -> dict[str, Any]:
    """US$ of AI this month so far: all of it, reviews, and the rest ("calls": the calls, their after-call analyses and
    provider checks), with the number of requests that have no cost (no price, or tokens never reported). From the
    records, plus the calls in progress. Reads the database: call it in a worker thread (run_db)."""
    from ..db import SessionLocal
    from ..models import AiUsage

    start = month_start(now)
    with SessionLocal() as db:
        rows = db.execute(select(AiUsage.kind, func.sum(AiUsage.cost_usd),
                                 func.sum(case((AiUsage.cost_usd.is_(None), 1), else_=0)))
                          .where(AiUsage.at >= start).group_by(AiUsage.kind)).all()
    by_kind: dict[str, float] = {}
    uncounted = 0
    for kind, usd, none in rows:
        by_kind[kind] = by_kind.get(kind, 0.0) + float(usd or 0)
        uncounted += int(none or 0)
    for meter in metering.open_meters():
        for use in list(meter.uses):
            if use.at < start:
                continue
            usd = use.cost_usd
            if usd is None:
                uncounted += 1
            else:
                by_kind[use.kind] = by_kind.get(use.kind, 0.0) + usd
    total = float(sum(by_kind.values()))
    reviews = by_kind.get("review", 0.0)
    return {"all": total, "reviews": reviews, "calls": total - reviews, "uncounted": uncounted}


def highest_cost(model: str, request: dict[str, Any]) -> float | None:
    """The most one request can cost, near enough (the rule tools/ai_budget.py uses): every three bytes of its text an
    input token, and its whole answer allowance as output tokens. None: the model has no price."""
    p = price(model)
    if p is None:
        return None
    text = json.dumps({k: request.get(k) for k in ("messages", "response_format")}, ensure_ascii=False)
    most_in = len(text.encode("utf-8")) // 3 + 50
    most_out = int(request.get("max_completion_tokens") or request.get("max_tokens") or 4000)
    return (most_in * p.input + most_out * p.output) / 1e6


def _alert_once(key: str, kind: str, text: str, severity: str = "error") -> None:
    if key in _alerted:
        return
    _alerted.add(key)
    alerts.alert(kind, text, key=key, severity=severity)


def _reached(spent: float, cap: float, key: str, what: str, stops: str) -> bool:
    """True when `spent` has reached `cap`. On the way, the month's two alerts: past 80 % and at the limit."""
    month = month_start().strftime("%Y-%m")
    if spent >= cap:
        _alert_once(f"{key}_full_{month}", "ai_spend_limit",
                    f"{what}: this month's limit of ${cap:.2f} is reached (${spent:.2f} spent). {stops} "
                    f"Raise the limit in {SETTINGS_PLACE}, or wait for next month.")
        return True
    if spent >= cap * WARN_SHARE:
        _alert_once(f"{key}_80_{month}", "ai_spend_warning",
                    f"{what}: ${spent:.2f} of this month's ${cap:.2f} limit is spent ({spent / cap:.0%}). At the limit: "
                    f"{stops[0].lower() + stops[1:]} The limit is in {SETTINGS_PLACE}.", severity="warning")
    return False


# ------------------------------------------------------------------------------------------------ the checks
def call_blocker(cfg: dict[str, Any], model: str) -> str | None:
    """Why no new call (outbound, or a browser test) may start now, in a sentence for the dashboard; None: it may."""
    if price(model) is None:
        return (f"OPENAI_MODEL {model} has no price in services/ai_prices.py, so the monthly AI limit can't count what "
                f"calls cost. Add its price, then call again.")
    caps = Caps.of(cfg)
    spent = month_spend()["all"]
    if _reached(spent, caps.month, "ai_month", "AI spending (all)", CALLS_STOP):
        return (f"This month's AI spending limit is reached (${spent:.2f} of ${caps.month:.2f}). Raise it in "
                f"{SETTINGS_PLACE}, or wait for next month.")
    return None


def review_blocker(cfg: dict[str, Any], model: str) -> str | None:
    """Why no review may start now (shown on the Call review page), or None."""
    if price(model) is None:
        return (f"The review model {model} has no price, so its spending can't be limited. Choose a priced model in "
                f"Settings → Review agent.")
    caps = Caps.of(cfg)
    spent = month_spend()
    if _reached(spent["all"], caps.month, "ai_month", "AI spending (all)", CALLS_STOP):
        return (f"This month's AI spending limit is reached (${spent['all']:.2f} of ${caps.month:.2f}): no review "
                f"starts. Raise it in {SETTINGS_PLACE}, or wait for next month.")
    if _reached(spent["reviews"], caps.review_month, "review_month", "Review spending", REVIEWS_STOP):
        return (f"This month's review spending limit is reached (${spent['reviews']:.2f} of ${caps.review_month:.2f}): "
                f"no review starts. Raise it in {SETTINGS_PLACE}, or wait for next month.")
    # a run starts only when it can't be stopped halfway by a monthly limit (and doesn't start again every 30 minutes
    # only to stop at its first request)
    room = min(caps.month - spent["all"], caps.review_month - spent["reviews"])
    if room < caps.run:
        return (f"This month has ${room:.2f} left under its spending limits, less than one review run may spend "
                f"(${caps.run:.2f}): no review starts. Raise the limits in {SETTINGS_PLACE}, or wait for next month.")
    return None


def month_report(cfg: dict[str, Any]) -> dict[str, Any]:
    """This month's spending and the limits, for the dashboard."""
    caps = Caps.of(cfg)
    spent = month_spend()
    return {"month": month_start().strftime("%Y-%m"), "all_usd": round(spent["all"], 4),
            "reviews_usd": round(spent["reviews"], 4), "calls_usd": round(spent["calls"], 4),
            "uncounted_requests": spent["uncounted"], "ai_month_cap_usd": caps.month,
            "review_month_cap_usd": caps.review_month, "review_run_cap_usd": caps.run, "warn_share": WARN_SHARE}


class RunGuard:
    """One review run's spending: every request is checked before it is sent (see the notes at the top)."""

    def __init__(self, run_id: int, caps: Caps):
        self.run_id, self.caps = run_id, caps
        self.spent = 0.0       # what its answered requests cost
        self.on_the_way = 0.0  # its requests sent and not over yet, each at its highest likely cost
        self.stopped: str | None = None

    def _stop(self, why: str) -> None:
        self.stopped = why
        log.warning("review #%d stopped by a spending limit: %s", self.run_id, why)
        _alert_once(f"run_{self.run_id}", "review_spend_limit", f"Review run #{self.run_id}: {why}")
        raise CapReached(why)

    async def reserve(self, model: str, request: dict[str, Any]) -> float:
        """Count the request as on its way, at its highest likely cost; CapReached (nothing sent) if it could take the
        run or the month over a limit."""
        from .repo import run_db

        most = highest_cost(model, request)
        if most is None:
            self._stop(f"The review model {model} has no price, so its spending can't be limited.")
        spent = await run_db(month_spend)  # (includes this run's answered requests: each is written when it is over)
        if self.stopped:  # (another request of the run stopped it meanwhile)
            raise CapReached(self.stopped)
        waiting = f", ${self.on_the_way:.2f} more could be on its way" if self.on_the_way else ""
        if self.spent + self.on_the_way + most > self.caps.run:
            self._stop(f"{RUN_STOP} (${self.caps.run:.2f}): ${self.spent:.2f} was spent{waiting}, and the next request "
                       f"could cost up to ${most:.2f}. Automatic reviews wait until a review is run by hand. To review "
                       f"this many calls, raise the limit in {SETTINGS_PLACE}, or choose a cheaper model or a lower "
                       f"reasoning effort.")
        if spent["reviews"] + self.on_the_way + most > self.caps.review_month:
            self._stop(f"Stopped by this month's review limit (${self.caps.review_month:.2f}): ${spent['reviews']:.2f} "
                       f"is spent{waiting}, and the next request could cost up to ${most:.2f}. Raise it in "
                       f"{SETTINGS_PLACE}, or wait for next month.")
        if spent["all"] + self.on_the_way + most > self.caps.month:
            self._stop(f"Stopped by this month's AI limit (${self.caps.month:.2f}): ${spent['all']:.2f} is spent"
                       f"{waiting}, and the next request could cost up to ${most:.2f}. Raise it in {SETTINGS_PLACE}, "
                       f"or wait for next month.")
        self.on_the_way += most
        return most

    def settle(self, most: float, usd: float) -> None:
        """A request is over: it cost `usd` (its highest likely cost when OpenAI may have charged without saying)."""
        self.on_the_way = max(0.0, self.on_the_way - most)
        self.spent += max(0.0, usd)
