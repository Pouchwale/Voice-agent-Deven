"""The data-request list for management (roadmap F3): facts customers asked for that Heer's knowledge doesn't have.

Every review run adds its proven gaps: the knowledge gaps (the customer's words quoted from the call) and the findings
whose checked cause is a missing fact. A gap whose words are all on one line of what she was told is not added (she
had it). The same fact is one row however it is worded ("price of spice pouches" and "spice pouch price" share a key)
and however often it is asked; each call counts once. Management marks a request answered (the fact is now in the
Knowledge base) or dismissed; an answered request that customers ask for again on a later call opens again.
Nothing here changes what Heer says: facts are added by a person on the Knowledge base page.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select

from ...db import SessionLocal, utcnow
from ...models import DataRequest
from ...schemas import iso
from .. import audit
from .causes import terms
from .evidence import norm_text

STATUSES = ("open", "answered", "dismissed")
MAX_EXAMPLES = 5
MAX_CALLS = 50


class DataRequestError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def topic_key(topic: str) -> str:
    """The dedupe key: the topic's meaning words, sorted (word order, case, punctuation and filler don't count)."""
    words = sorted(terms(topic))
    return " ".join(words)[:200] if words else norm_text(topic)[:200]


def gaps_of_run(calls: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The run's proven gaps, one per (fact, call): {key, topic, call_uuid, lead, call_at, quote, at}."""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for it in calls.values():
        ev = it.get("evaluation") or {}
        found = [(g["topic"], g["quote"], g.get("at")) for g in ev.get("knowledge_gaps") or [] if not g.get("in_told")]
        texts = {t["id"]: t["text"] for t in (it.get("pack") or {}).get("turns", [])}
        for i in ev.get("issues") or []:
            if i.get("cause") == "missing_fact" and i.get("missing"):
                asked = i.get("earlier_text") or texts.get(i.get("earlier") or "") or ""
                found.append((i["missing"], asked[:200], i.get("at")))
        for topic, quote, at in found:
            key = topic_key(topic)
            if key and (key, it["uuid"]) not in out:
                out[(key, it["uuid"])] = {"key": key, "topic": topic[:200], "call_uuid": it["uuid"],
                                          "lead": it.get("lead") or "", "call_at": it.get("created_at"),
                                          "quote": quote, "at": at}
    return list(out.values())


def _when(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def add_from_run(run_id: int, calls: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Add a finished run's gaps to the list. Returns {"new": n, "updated": n, "reopened": n}."""
    counts = {"new": 0, "updated": 0, "reopened": 0}
    gaps = gaps_of_run(calls)
    if not gaps:
        return counts
    with SessionLocal() as db:
        rows = {r.key: r for r in db.scalars(select(DataRequest).where(DataRequest.key.in_({g["key"] for g in gaps})))}
        for g in gaps:
            row = rows.get(g["key"])
            if row is None:
                row = DataRequest(key=g["key"], topic=g["topic"], status="open", asks=0, calls=[], examples=[])
                db.add(row)
                rows[g["key"]] = row
                counts["new"] += 1
            seen = list(row.calls or [])
            if g["call_uuid"] in seen:
                continue  # (a call reviewed again doesn't ask twice)
            if row.id is not None:
                counts["updated"] += 1
            row.calls = (seen + [g["call_uuid"]])[-MAX_CALLS:]
            row.asks = int(row.asks or 0) + 1
            examples = list(row.examples or [])
            if len(examples) < MAX_EXAMPLES:
                row.examples = examples + [{"call_uuid": g["call_uuid"], "lead": g["lead"], "quote": g["quote"],
                                            "at": g["at"], "run_id": run_id}]
            row.last_run_id, row.updated_at = run_id, utcnow()
            asked_at = _when(g["call_at"])
            decided = _when(row.decided_at)
            if row.status == "answered" and asked_at and decided and _naive(asked_at) > _naive(decided):
                row.status = "open"
                row.note = f"Asked again on a call after it was marked answered (review #{run_id})."
                counts["reopened"] += 1
        db.commit()
    return counts


def _naive(d: datetime) -> datetime:
    return d.replace(tzinfo=None) if d.tzinfo else d


def _out(r: DataRequest) -> dict[str, Any]:
    return {"id": r.id, "topic": r.topic, "status": r.status, "asks": r.asks, "calls": list(r.calls or []),
            "examples": list(r.examples or []), "last_run_id": r.last_run_id, "note": r.note,
            "decided_by": r.decided_by, "decided_at": iso(r.decided_at), "created_at": iso(r.created_at),
            "updated_at": iso(r.updated_at)}


def list_requests(status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """Most-asked first."""
    with SessionLocal() as db:
        q = select(DataRequest)
        if status:
            q = q.where(DataRequest.status == status)
        rows = db.scalars(q.order_by(DataRequest.asks.desc(), DataRequest.updated_at.desc()).limit(limit)).all()
        return [_out(r) for r in rows]


def set_status(request_id: int, status: str, by: str, note: str | None = None) -> dict[str, Any]:
    """Mark a request answered, dismissed or open again: a named person, recorded in the activity log."""
    if status not in STATUSES:
        raise DataRequestError(f"Unknown status: {status}.", 422)
    name = (by or "").strip()[:60]
    if not name:
        raise DataRequestError("Type your name first.", 422)
    with SessionLocal() as db:
        row = db.get(DataRequest, request_id)
        if row is None:
            raise DataRequestError("Data request not found.", 404)
        before = row.status
        row.status, row.decided_by, row.decided_at = status, name, utcnow()
        row.note = (note or "").strip()[:500] or None
        row.updated_at = utcnow()
        audit.record(db, area="review", action=f"data_request.{status}", actor=name,
                     summary=f"Data request \"{row.topic[:120]}\": {before} -> {status}",
                     target_type="data_request", target_id=row.id, details={"before": before, "note": row.note})
        db.commit()
        return _out(row)
