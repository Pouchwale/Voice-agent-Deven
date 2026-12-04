"""What a call or a review run used (roadmap F1): one record per AI request, failed and stopped ones too, and per call
the seconds of sound sent to speech recognition and the characters sent to the voice.

On a call nothing here may slow down or break the call: its records are kept in memory (a list append) and written
once, when the call ends (CallSession._finalize). Everywhere else (the after-call analysis, review runs, the Settings
provider check) a record is written as soon as its request is over, so a run that stops halfway keeps its records.

Which call or run a request belongs to travels with the asyncio task (a ContextVar): a call session sets it when it
starts and where speech events reach it, a phone call's greeting when it is made before the call connects, and the
after-call analysis and a review run around their work (`scope`). A request with none of these is still recorded.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator

from .ai_prices import cost

log = logging.getLogger("metering")

# ok: answered, with its tokens. failed: it ended in an error (refused, or no connection): usually nothing is charged.
# stopped: we stopped waiting or reading (a time limit, a reply cut off or no longer wanted, the losing request of a
# race): OpenAI may still charge for it, but never says the tokens.
STATUSES = ("ok", "failed", "stopped")
MAX_OPEN_CALLS = 200  # meters of calls that never connected (a greeting made, nobody answered): dropped past this


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Use:
    kind: str
    model: str = ""
    status: str = "ok"
    input_tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    ms: int | None = None
    error: str | None = None
    call_uuid: str | None = None
    review_run_id: int | None = None
    at: datetime = field(default_factory=_now)

    @property
    def cost_usd(self) -> float | None:
        return cost(self.model, self.input_tokens, self.cached_tokens, self.output_tokens, self.at.date())

    @property
    def tokens(self) -> int:
        return (self.input_tokens or 0) + (self.output_tokens or 0)


class CallMeter:
    """One call's records, kept in memory until the call ends."""

    def __init__(self, call_uuid: str):
        self.call_uuid = call_uuid
        self.uses: list[Use] = []
        self.voice_chars = 0
        self.closed = False

    def take(self) -> list[Use]:
        """Close the meter and hand over its records: a request that ends later is written on its own."""
        self.closed = True
        uses, self.uses = self.uses, []
        return uses


_CALL: ContextVar[CallMeter | None] = ContextVar("metering_call", default=None)
_SCOPE: ContextVar[tuple[str | None, int | None]] = ContextVar("metering_scope", default=(None, None))
_open: dict[str, CallMeter] = {}


def call_meter(call_uuid: str) -> CallMeter:
    """The call's meter, made on first use (a phone call's greeting is made before the call connects)."""
    meter = _open.get(call_uuid)
    if meter is None:
        while len(_open) >= MAX_OPEN_CALLS:
            _open.pop(next(iter(_open)))
        meter = _open[call_uuid] = CallMeter(call_uuid)
    return meter


def for_call(call_uuid: str) -> CallMeter:
    """This task, and every task it starts from now on, works for this call."""
    meter = call_meter(call_uuid)
    _CALL.set(meter)
    return meter


def attach(meter: CallMeter) -> None:
    """The same for a call whose meter is at hand (its speech events arrive in a task the call didn't start)."""
    _CALL.set(meter)


def end_call(call_uuid: str) -> CallMeter | None:
    return _open.pop(call_uuid, None)


def open_meters() -> list[CallMeter]:
    """The meters of the calls not written yet (the monthly spending limit counts them: services/spend_caps.py)."""
    return list(_open.values())


@contextlib.contextmanager
def scope(*, call_uuid: str | None = None, review_run_id: int | None = None) -> Iterator[None]:
    """Requests made inside are this call's (the after-call analysis) or this review run's, written at once."""
    call_token, scope_token = _CALL.set(None), _SCOPE.set((call_uuid, review_run_id))
    try:
        yield
    finally:
        _SCOPE.reset(scope_token)
        _CALL.reset(call_token)


def add_voice(chars: int) -> None:
    """Characters sent to the voice (what Sarvam charges for) on this task's call."""
    meter = _CALL.get()
    if meter is not None and chars > 0:
        meter.voice_chars += chars


# ------------------------------------------------------------------------------------------------ reading a request
def _get(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _count(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def tokens_of(usage: Any) -> tuple[int | None, int | None, int | None, int | None]:
    """(input, cached, output, thinking) tokens from OpenAI's usage (an SDK object or a dict); None where not given."""
    if usage is None:
        return None, None, None, None
    inp, out = _count(_get(usage, "prompt_tokens")), _count(_get(usage, "completion_tokens"))
    cached = _count(_get(_get(usage, "prompt_tokens_details"), "cached_tokens"))
    thinking = _count(_get(_get(usage, "completion_tokens_details"), "reasoning_tokens"))
    return (inp, (cached or 0) if inp is not None else None, out, (thinking or 0) if out is not None else None)


def status_of(e: BaseException) -> str:
    if isinstance(e, (asyncio.CancelledError, TimeoutError)) or "Timeout" in type(e).__name__:
        return "stopped"
    return "failed"


def why(e: BaseException) -> str:
    """The kind of failure, never its text (which may quote what was sent)."""
    if isinstance(e, asyncio.CancelledError):
        return "cancelled"
    if isinstance(e, TimeoutError):
        return "timeout"
    code = getattr(e, "status_code", None)
    return f"{type(e).__name__} {code}" if isinstance(code, int) else type(e).__name__


def record(kind: str, model: str | None, usage: Any = None, *, status: str = "ok", error: str | None = None,
           started: float | None = None) -> Use:
    """One request's record, with the call or run it belongs to."""
    meter = _CALL.get()
    scope_call, run_id = _SCOPE.get()
    inp, cached, out, thinking = tokens_of(usage)
    return Use(kind=kind, model=str(model or ""), status=status if status in STATUSES else "failed",
               input_tokens=inp, cached_tokens=cached, output_tokens=out, reasoning_tokens=thinking,
               ms=int((time.monotonic() - started) * 1000) if started is not None else None,
               error=(error or None) and str(error)[:200],
               call_uuid=scope_call or (meter.call_uuid if meter is not None else None), review_run_id=run_id)


def _hold(use: Use) -> bool:
    """Into this task's call meter, written when the call ends; False when no open call is metering here."""
    meter = _CALL.get()
    if meter is None or meter.closed:
        return False
    meter.uses.append(use)
    return True


async def keep(use: Use) -> None:
    """Kept for the call, or written now. Never raises: a record must never cost a request its answer."""
    if _hold(use):
        return
    from .repo import run_db

    try:
        await run_db(save, [use])
    except Exception as e:  # noqa: BLE001
        log.warning("AI usage not written (%s): %s %s", type(e).__name__, use.kind, use.status)


def keep_soon(use: Use) -> None:
    """keep() where nothing may be awaited (a stream that stopped, a cancelled request)."""
    if _hold(use):
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:  # no event loop any more
        log.warning("AI usage not written (no event loop): %s %s", use.kind, use.status)
        return
    from .events import spawn

    spawn(keep(use))


async def metered(kind: str, request: dict[str, Any], timeout: float | None = None, *, client: Any = None) -> Any:
    """client.chat.completions.create(**request) (default: the app's OpenAI client), recorded whatever happens:
    answered, failed, or stopped (timeout / cancelled). Exceptions go on to the caller unchanged."""
    if client is None:
        from .llm import client as openai_client

        client = openai_client()
    started = time.monotonic()
    try:
        pending = client.chat.completions.create(**request)
        reply = await (asyncio.wait_for(pending, timeout) if timeout is not None else pending)
    except BaseException as e:
        use = record(kind, request.get("model"), status=status_of(e), error=why(e), started=started)
        if isinstance(e, asyncio.CancelledError):
            keep_soon(use)
        else:
            await keep(use)
        raise
    await keep(record(kind, request.get("model"), getattr(reply, "usage", None), started=started))
    return reply


# ------------------------------------------------------------------------------------------------ the database
def save(uses: list[Use]) -> None:
    if not uses:
        return
    from ..db import SessionLocal
    from ..models import AiUsage

    with SessionLocal() as db:
        db.add_all([AiUsage(at=u.at, kind=u.kind[:30], model=u.model[:80], status=u.status, error=u.error,
                            input_tokens=u.input_tokens, cached_tokens=u.cached_tokens, output_tokens=u.output_tokens,
                            reasoning_tokens=u.reasoning_tokens, ms=u.ms, cost_usd=u.cost_usd, call_uuid=u.call_uuid,
                            review_run_id=u.review_run_id) for u in uses])
        db.commit()


def summary(uses: list[Any], *, voice_chars: int | None = None, stt_sec: float | None = None) -> dict[str, Any]:
    """What a call (or a run) used, for its page: requests, tokens and the AI cost (Use objects or AiUsage rows)."""
    costs = [u.cost_usd for u in uses]
    out: dict[str, Any] = {
        "ai_requests": len(uses),
        "ai_failed": sum(1 for u in uses if u.status == "failed"),
        "ai_stopped": sum(1 for u in uses if u.status == "stopped"),
        "input_tokens": sum(u.input_tokens or 0 for u in uses),
        "cached_tokens": sum(u.cached_tokens or 0 for u in uses),
        "output_tokens": sum(u.output_tokens or 0 for u in uses),
        "reasoning_tokens": sum(u.reasoning_tokens or 0 for u in uses),
        "ai_usd": round(sum(c for c in costs if c is not None), 6),
        # answered, but its model has no price: the cost above leaves it out
        "ai_unpriced": sum(1 for u, c in zip(uses, costs) if c is None and u.status == "ok"),
        "by_kind": dict(Counter(u.kind for u in uses)),
        "models": sorted({u.model for u in uses if u.model}),
    }
    if voice_chars is not None:
        out["voice_chars"] = voice_chars
    if stt_sec is not None:
        out["stt_sec"] = round(stt_sec, 1)
    return out
