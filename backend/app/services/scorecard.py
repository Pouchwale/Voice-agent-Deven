"""Call quality scorecard (SUPER S3-1): how well each call and each release went, from stored data only.

Free and read-only: nothing is sent anywhere and nothing a call does depends on it. Sources, all written when a call
ends: the call row (status, end reason, error, analysis status, test mark), its metrics (B1 line dispositions and
speech trace, the question-ledger counts, the counters of barge-ins, held replies and false starts, AI usage, the phone
line's drops), its transcript rows (each reply's wait), its saved call state (the ledger, and CHAT_1's sales profile
once it exists), its version stamp (the release) and the ai_usage rows.

A number that no stored record supports is NOT_MEASURED, never 0 and never a guess: a call from before B1 has no line
records, so its "lines lost" is NOT MEASURED, not "none lost". Every aggregate says how many calls it rests on.

Test calls (marked on their own, made with a test lead, or browser rehearsals) are kept apart from real ones: each
release has a "real" and a "test" group, and nothing from one is mixed into the other.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

NM = "NOT MEASURED"
NO_RELEASE = "before stamps"  # a call from before the version stamp (roadmap H-C) names no release
SETTLED = ("answered", "handed_over", "clarified")  # question_ledger statuses that close a question
LOST_LINES = ("no_final", "unanswered")  # B1: they spoke and were never answered (noise, reactions etc. are not lost)
QUANTILES = (("p50", 0.50), ("p95", 0.95), ("p99", 0.99))

# What each number means and where it comes from: the page and the CLI print these, so nobody has to guess.
METRICS: dict[str, dict[str, tuple[str, str]]] = {
    "turn_taking": {
        "lines": ("customer lines", "metrics.line_counts (B1)"),
        "lines_lost": ("lines they spoke that were never answered (no transcript came, or no reply)",
                       "metrics.line_counts: no_final + unanswered (B1)"),
        "false_interruptions": ("her reply was cut by a short sound and started again", "metrics.false_starts"),
        "missed_interruptions": ("they spoke over her and she did not stop", "not recorded by any release yet"),
        "held_replies": ("a reply taken back because they went on talking", "metrics.replies_held"),
        "barge_ins": ("they cut her off and she stopped", "metrics.barge_ins"),
    },
    "conversation": {
        "questions": ("questions they asked", "metrics.questions (question ledger, E)"),
        "answered": ("answered, handed to the expert or clarified", "metrics.questions"),
        "still_open": ("still waiting for an answer when the call ended", "metrics.questions.pending"),
        "repeated_asks": ("times they had to ask the same thing again", "call_states.data.ledger[].asks - 1"),
        "corrections": ("questions they corrected", "call_states.data.ledger[].corrects"),
        "corrections_followed": ("corrected questions that were then answered", "ledger: corrects + settled status"),
    },
    "sales": {
        "profile_fields_filled": ("sales profile fields known by the end", "call_states.data.sales_profile (CHAT_1)"),
        "next_action_present": ("the lead engine named a next action", "call_states.data lead engine (CHAT_1)"),
    },
    "latency": {
        "heard_ms": ("their voice ended -> her answer starts playing (what they wait)",
                     "metrics.speech_trace[].heard_ms, else transcript_turns.heard_ms"),
        "sent_ms": ("speech recognition's end of speech -> her first audio sent",
                    "transcript_turns.latency_ms (older calls have only this)"),
    },
    "reliability": {
        "ended_by_error": ("a connected call ended by a failure", "calls.end_reason = error after the session ran"),
        "dial_failed": ("the call could not be placed or connected", "calls.status = failed before the session ran"),
        "ai_failed": ("AI requests that failed", "ai_usage.status = failed, else metrics.usage.ai_failed"),
        "ai_stopped": ("AI requests stopped before the answer", "ai_usage.status = stopped, else metrics.usage"),
        "stt_failures": ("speech recognition failures", "not recorded per call yet (session.failure is not saved)"),
        "tts_failures": ("voice failures", "not recorded per call yet (session.failure is not saved)"),
        "line_drops": ("the phone stream went down during the call", "metrics.line_drops"),
        "retries": ("outside requests retried", "not recorded yet"),
        "analysis_failed": ("the after-call analysis failed", "calls.analysis_status = failed"),
    },
    "cost": {
        "ai_usd": ("AI cost in US dollars", "ai_usage.cost_usd, else metrics.usage.ai_usd"),
        "ai_requests": ("AI requests", "ai_usage rows, else metrics.usage.ai_requests"),
        "voice_chars": ("characters sent to the voice", "metrics.usage.voice_chars"),
        "stt_sec": ("seconds of sound sent to speech recognition", "metrics.usage.stt_sec"),
    },
}
SUM_SECTIONS = ("turn_taking", "conversation", "sales", "reliability", "cost")


def quantile(values: list[int], q: float) -> int | None:
    """Nearest rank, the method of the analytics report and the call metrics (reporting._pct, session.nearest_rank)."""
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]


def _num(value: Any) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _count(metrics: dict[str, Any], key: str) -> int | str:
    value = _num(metrics.get(key))
    return NM if value is None else int(value)


def _session_ran(metrics: Any) -> bool:
    """A connected call: its session wrote the metrics (a busy / unanswered / failed dial has none)."""
    return isinstance(metrics, dict) and "turns" in metrics


def _turn_taking(m: dict[str, Any]) -> dict[str, Any]:
    counts = m.get("line_counts")
    lines = lost = NM
    if isinstance(counts, dict):
        lines = sum(int(v) for v in counts.values() if _num(v) is not None)
        lost = sum(int(counts.get(k) or 0) for k in LOST_LINES)
    return {"lines": lines, "lines_lost": lost, "false_interruptions": _count(m, "false_starts"),
            "missed_interruptions": NM, "held_replies": _count(m, "replies_held"), "barge_ins": _count(m, "barge_ins")}


def _ledger(state: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    rows = (state or {}).get("ledger")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else None


def _conversation(m: dict[str, Any], state: dict[str, Any] | None) -> dict[str, Any]:
    q = m.get("questions")
    out: dict[str, Any] = {k: NM for k in METRICS["conversation"]}
    if isinstance(q, dict):
        out["questions"] = sum(int(v) for v in q.values() if _num(v) is not None)
        out["answered"] = sum(int(q.get(s) or 0) for s in SETTLED)
        out["still_open"] = int(q.get("pending") or 0)
    ledger = _ledger(state)
    if ledger is not None:
        if out["questions"] == NM:  # (the counts and the ledger are written together; either is enough)
            out["questions"] = len(ledger)
            out["answered"] = sum(r.get("status") in SETTLED for r in ledger)
            out["still_open"] = sum(r.get("status") == "pending" for r in ledger)
        if all("asks" in r for r in ledger):
            out["repeated_asks"] = sum(max(0, int(r.get("asks") or 1) - 1) for r in ledger)
        corrected = [r for r in ledger if r.get("corrects") is not None]
        out["corrections"] = len(corrected)
        out["corrections_followed"] = sum(r.get("status") in SETTLED for r in corrected)
    return out


def _filled(value: Any) -> bool:
    if isinstance(value, dict):
        value = value.get("value")
    return value not in (None, "", [], {})


def _sales(state: dict[str, Any] | None) -> dict[str, Any]:
    """CHAT_1's sales profile and lead engine, once their call state carries them (until then: NOT MEASURED). Read
    defensively: a profile is a mapping of field -> value (or {"value": ..., "status": ...}); the next action is the
    lead engine's "next_action" (or "next_best_action")."""
    out: dict[str, Any] = {"profile_fields_filled": NM, "next_action_present": NM}
    profile = (state or {}).get("sales_profile")
    if isinstance(profile, dict):
        fields = profile.get("fields") if isinstance(profile.get("fields"), dict) else profile
        out["profile_fields_filled"] = sum(_filled(v) for v in fields.values())
    engine = (state or {}).get("lead_engine")
    if isinstance(engine, dict):
        out["next_action_present"] = int(bool(engine.get("next_action") or engine.get("next_best_action")))
    return out


def _waits(m: dict[str, Any], turns: Iterable[Any]) -> dict[str, list[int]]:
    """Every reply's wait in ms. The speech trace (B1) is preferred for what they heard; older calls have only the
    transcript rows. A reply with no number contributes nothing (it is not a zero)."""
    turns = [t for t in turns if getattr(t, "role", None) == "agent"]
    trace = m.get("speech_trace")
    heard = [int(e["heard_ms"]) for e in trace if isinstance(e, dict) and _num(e.get("heard_ms")) is not None] \
        if isinstance(trace, list) and trace else []
    if not heard:
        heard = [int(t.heard_ms) for t in turns if _num(getattr(t, "heard_ms", None)) is not None]
    sent = [int(t.latency_ms) for t in turns if _num(getattr(t, "latency_ms", None)) is not None]
    return {"heard_ms": heard, "sent_ms": sent}


def _latency(waits: dict[str, list[int]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, values in waits.items():
        out[name] = {"n": len(values), **{label: (quantile(values, q) if values else NM) for label, q in QUANTILES}}
    return out


def _usage_from_rows(rows: list[Any]) -> dict[str, Any] | None:
    if not rows:
        return None
    costs = [r.cost_usd for r in rows if _num(r.cost_usd) is not None]
    return {"ai_requests": len(rows), "ai_failed": sum(r.status == "failed" for r in rows),
            "ai_stopped": sum(r.status == "stopped" for r in rows), "ai_usd": round(sum(costs), 6) if costs else NM}


def _reliability_and_cost(call: Any, m: Any, usage_rows: list[Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    ran = _session_ran(m)
    m = m if isinstance(m, dict) else {}
    rows = _usage_from_rows(usage_rows)
    stored = m.get("usage") if isinstance(m.get("usage"), dict) else None
    usage = rows or ({"ai_requests": _count(stored, "ai_requests"), "ai_failed": _count(stored, "ai_failed"),
                      "ai_stopped": _count(stored, "ai_stopped"),
                      "ai_usd": NM if _num(stored.get("ai_usd")) is None else stored["ai_usd"]} if stored else None)
    rel = {
        "ended_by_error": int(ran and call.end_reason == "error"),
        "dial_failed": int(not ran and call.status == "failed"),
        "ai_failed": usage["ai_failed"] if usage else NM,
        "ai_stopped": usage["ai_stopped"] if usage else NM,
        "stt_failures": NM, "tts_failures": NM,
        "line_drops": _count(m, "line_drops") if ran else NM,
        "retries": NM,
        "analysis_failed": int(call.analysis_status == "failed"),
    }
    cost = {
        "ai_usd": usage["ai_usd"] if usage else NM,
        "ai_requests": usage["ai_requests"] if usage else NM,
        "voice_chars": _count(stored, "voice_chars") if stored else NM,
        "stt_sec": (stored["stt_sec"] if stored and _num(stored.get("stt_sec")) is not None else NM),
    }
    return rel, cost


def release_of(call: Any) -> str:
    stamp = getattr(call, "stamp", None)
    return str(stamp.get("release")) if isinstance(stamp, dict) and stamp.get("release") else NO_RELEASE


def is_test(call: Any) -> bool:
    """A team test (H-A: marked, or a test lead's call) or a browser rehearsal: never mixed with real calls."""
    lead = getattr(call, "lead", None)
    return bool(getattr(call, "is_test", False)) or bool(lead is not None and getattr(lead, "is_test", False)) \
        or getattr(call, "channel", "phone") == "browser"


def call_card(call: Any, *, turns: Iterable[Any] = (), state: dict[str, Any] | None = None,
              usage_rows: Iterable[Any] = ()) -> dict[str, Any]:
    """One call's scorecard. A call whose session never ran (busy, no answer, failed dial) is scored on reliability
    only; every other section is NOT MEASURED for it."""
    m = call.metrics if isinstance(call.metrics, dict) else {}
    ran = _session_ran(call.metrics)
    rel, cost = _reliability_and_cost(call, call.metrics, list(usage_rows))
    blank = {k: NM for k in METRICS["turn_taking"]}
    waits = _waits(m, turns) if ran else {"heard_ms": [], "sent_ms": []}
    return {
        "call_id": call.id, "uuid": call.uuid, "release": release_of(call), "test": is_test(call), "connected": ran,
        "turn_taking": _turn_taking(m) if ran else blank,
        "conversation": _conversation(m, state) if ran else {k: NM for k in METRICS["conversation"]},
        "sales": _sales(state) if ran else {k: NM for k in METRICS["sales"]},
        "latency": _latency(waits), "waits": waits,
        "reliability": rel, "cost": cost,
    }


def _sum(cards: list[dict[str, Any]], section: str, key: str) -> dict[str, Any]:
    values = [c[section][key] for c in cards if c[section][key] != NM]
    if not values:
        return {"value": NM, "calls": 0}
    total = sum(values)
    return {"value": round(total, 6) if isinstance(total, float) else total, "calls": len(values)}


def aggregate(cards: list[dict[str, Any]]) -> dict[str, Any]:
    """One group's totals (each with the number of calls it rests on) and its reply waits pooled over every reply."""
    out: dict[str, Any] = {"calls": len(cards), "connected": sum(c["connected"] for c in cards)}
    for section in SUM_SECTIONS:
        out[section] = {key: _sum(cards, section, key) for key in METRICS[section]}
    pooled = {name: [w for c in cards for w in c["waits"][name]] for name in METRICS["latency"]}
    out["latency"] = _latency(pooled)
    lines, lost = out["turn_taking"]["lines"], out["turn_taking"]["lines_lost"]
    out["rates"] = {
        "lines_lost_share": (round(lost["value"] / lines["value"], 4) if lines["value"] not in (NM, 0) else NM),
        "ai_usd_per_connected_call": (round(out["cost"]["ai_usd"]["value"] / out["cost"]["ai_usd"]["calls"], 6)
                                      if out["cost"]["ai_usd"]["calls"] else NM),
    }
    return out


def scorecard(cards: list[dict[str, Any]]) -> dict[str, Any]:
    """Per release, real and test calls apart. Releases in the order their first call appears."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for card in sorted(cards, key=lambda c: c["call_id"]):
        groups.setdefault((card["release"], "test" if card["test"] else "real"), []).append(card)
    return {"not_measured": NM, "metrics": {s: {k: {"means": d[0], "source": d[1]} for k, d in v.items()}
                                            for s, v in METRICS.items()},
            "groups": [{"release": rel, "kind": kind, **aggregate(group)} for (rel, kind), group in groups.items()]}


def build(db: Any, calls: list[Any], keep_waits: bool = False) -> dict[str, Any]:
    """Score these calls from the database (their turns, saved states and AI usage rows), then group them. keep_waits:
    each card keeps its reply waits (the launch gate pools them)."""
    from sqlalchemy import select

    from ..models import AiUsage, CallStateRecord, TranscriptTurn

    ids = [c.id for c in calls]
    uuids = [c.uuid for c in calls]
    turns: dict[int, list[Any]] = {}
    states: dict[int, dict[str, Any]] = {}
    usage: dict[str, list[Any]] = {}
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        for t in db.scalars(select(TranscriptTurn).where(TranscriptTurn.call_id.in_(part)).order_by(TranscriptTurn.id)):
            turns.setdefault(t.call_id, []).append(t)
        for s in db.scalars(select(CallStateRecord).where(CallStateRecord.call_id.in_(part))
                            .order_by(CallStateRecord.id)):
            if isinstance(s.data, dict):
                states[s.call_id] = s.data  # (the newest wins)
        for u in db.scalars(select(AiUsage).where(AiUsage.call_uuid.in_(uuids[chunk:chunk + 500]))):
            usage.setdefault(u.call_uuid, []).append(u)
    cards = [call_card(c, turns=turns.get(c.id, ()), state=states.get(c.id), usage_rows=usage.get(c.uuid, ()))
             for c in calls]
    out = scorecard(cards)
    out["cards"] = cards if keep_waits else [{k: v for k, v in c.items() if k != "waits"} for c in cards]
    return out
