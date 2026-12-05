"""The launch gate (SUPER S3-6): each go-live criterion with its live value, from stored data only.

Values come from the scorecard (services/scorecard.py) over the finished calls of the period, test and real calls
together (until real customers are called every call is a rehearsal; the count of each is shown), the alerts table,
the newest call's version stamp, the evaluation-set registry and the sign-offs in ops/launch-gate.json. A criterion no
record supports is NOT MEASURED, which is never "met". Read-only: nothing here changes what Heer does.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..config import get_settings
from ..models import Alert, Call
from . import scorecard

NM = scorecard.NM
REPO = Path(__file__).resolve().parents[3]
SIGNOFFS = REPO / "ops" / "launch-gate.json"
MANIFEST = REPO / "backend" / "datasets" / "manifest.json"
# OpenAI's published shutdown of the model Heer used on 1 Dec 2026 (memory: A4, "OpenAI model shutdown").
RETIRING = {"gpt-4.1-mini": date(2027, 1, 14)}
# The brief's goals (SUPER S3-6), in ms: speech end -> first audio
P50_GOAL_MS, P95_GOAL_MS = 1000, 1800
settings = get_settings()


def _status(value: Any, ok: bool | None) -> str:
    if value == NM or ok is None:
        return NM
    return "met" if ok else "not met"


def _item(key: str, name: str, target: str, value: Any, ok: bool | None, source: str) -> dict[str, Any]:
    return {"key": key, "name": name, "target": target, "value": value, "status": _status(value, ok), "source": source}


def _wait(group: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """What the customer waited: "heard" (their voice ended -> her voice plays) where calls recorded it, else the older
    "sent" measure (end of speech -> first audio sent), named so nobody mistakes one for the other."""
    heard = group["latency"]["heard_ms"]
    return (heard, "heard_ms") if heard["n"] else (group["latency"]["sent_ms"], "sent_ms")


def _signoffs() -> dict[str, Any]:
    try:
        return json.loads(SIGNOFFS.read_text(encoding="utf-8")).get("signoffs", {})
    except (OSError, ValueError):
        return {}


def _held_out() -> list[dict[str, Any]]:
    try:
        return [s for s in json.loads(MANIFEST.read_text(encoding="utf-8"))["sets"] if s["status"] == "held_out"]
    except (OSError, ValueError, KeyError):
        return []


def compute(db: Any, calls: list[Any], today: date | None = None, since: datetime | None = None) -> dict[str, Any]:
    """since: the period's start (an alert from before it does not show that alerts reach the team now)."""
    today = today or datetime.now(timezone.utc).date()
    cards = scorecard.build(db, calls, keep_waits=True)
    pooled = scorecard.aggregate(cards["cards"]) if calls else None
    items: list[dict[str, Any]] = []
    if pooled is None:
        wait, which = {"n": 0, "p50": NM, "p95": NM}, "heard_ms"
    else:
        wait, which = _wait(pooled)
    measured = (f"{wait['n']} replies, from the moment their voice ended" if which == "heard_ms" else
                f"{wait['n']} replies, from speech recognition's end of their speech (older calls)")
    items.append(_item("latency_p50", "Their speech ends -> her first audio, half of the replies",
                       f"{P50_GOAL_MS / 1000:.1f} s or less", wait["p50"],
                       None if wait["p50"] == NM else wait["p50"] <= P50_GOAL_MS, measured))
    items.append(_item("latency_p95", "Their speech ends -> her first audio, 95 of 100 replies",
                       f"{P95_GOAL_MS / 1000:.1f} s or less", wait["p95"],
                       None if wait["p95"] == NM else wait["p95"] <= P95_GOAL_MS, measured))
    items.append(_item("stale_audio", "Old audio played after they cut her off", "never", NM, None,
                       "no release records this yet; the test calls check it by ear"))
    items.append(_item("duplicate_replies", "The same message answered twice", "never", NM, None,
                       "no release records this yet"))
    connected = [c for c in cards["cards"] if c["connected"]]
    # W3-3.2: a call from before releases were stamped could not record its lines' outcomes (B1 came with the stamps)
    recordable = [c for c in connected if c["release"] != scorecard.NO_RELEASE]
    with_lines = [c for c in recordable if c["turn_taking"]["lines"] != NM]
    share = round(len(with_lines) / len(recordable), 4) if recordable else NM
    items.append(_item("dispositions", "Calls where every customer line has a recorded outcome", "all of them", share,
                       None if share == NM else share >= 1.0,
                       f"{len(with_lines)} of {len(recordable)} connected calls" if recordable else
                       f"none of the {len(connected)} connected calls came from a release that records it"))
    q = pooled["conversation"] if pooled else {}
    asked, answered = (q.get("questions") or {}).get("value", NM), (q.get("answered") or {}).get("value", NM)
    rate = round(answered / asked, 4) if asked not in (NM, 0) and answered != NM else NM
    items.append(_item("questions_answered", "Their questions answered or handed to the expert", "all of them", rate,
                       None if rate == NM else rate >= 1.0, "the question record kept during each call"))
    in_period = [Alert.created_at >= since] if since is not None else []
    delivered = db.scalar(select(Alert.created_at).where(Alert.delivered.is_(True), *in_period)
                          .order_by(Alert.id.desc()).limit(1))
    items.append(_item("alert_delivered", "An alert reached the team (a test alert counts)", "at least one",
                       delivered.isoformat() if delivered else NM, True if delivered else None,
                       "alerts sent in the period; no alert channel is set yet (a decision waiting)"))
    newest = db.scalar(select(Call.stamp).where(Call.stamp.is_not(None)).order_by(Call.id.desc()).limit(1))
    stamped = (newest or {}).get("ai_model") if isinstance(newest, dict) else None
    model = stamped or settings.openai_model
    retires = RETIRING.get(model)
    items.append(_item("model_switched", f"The AI model is not one that retires ({', '.join(RETIRING)} on 14 Jan 2027)",
                       "switched before 14 Jan 2027", model, retires is None,
                       ("the newest call's stamp" if stamped else "this backend's OPENAI_MODEL (no call is stamped yet)")
                       + (f"; {(retires - today).days} days left" if retires else "")))
    held = _held_out()
    items.append(_item("held_out", "Held-out evaluation targets met", "every held-out set at its target",
                       NM if not held else f"{len(held)} held-out sets", None,
                       "no evaluation set is kept aside yet" if not held else "the evaluation sets kept aside"))
    sign = _signoffs().get("compliance")
    items.append(_item("compliance", "Compliance sign-off (TRAI calling rules, DPDP consent and retention)",
                       "signed by a named person", f"signed by {sign['by']} on {sign['on']}" if sign else "NOT SIGNED",
                       bool(sign), "signed in ops/launch-gate.json"))
    counts = {"calls": len(calls), "connected": len(connected), "test": sum(c["test"] for c in cards["cards"])}
    return {"not_measured": NM, "items": items, "calls": counts,
            "ready": all(it["status"] == "met" for it in items)}

