"""Checking the review agent before anyone acts on it (roadmap F4).

- A frozen set: rehearsal calls (their transcripts copied as they were) plus the 30 written transcripts (10 clean, 20
  with one planted mistake each, validation_transcripts.py), shuffled so a labeller can't tell them apart by order.
- Blind labelling: two people mark, for every agent reply, the mistakes they see. The page never shows the reviewer's
  findings, another person's labels, or where a mistake was planted.
- Runs: the review agent's own judge (the same prompt and the same proof checks as a real review) over the whole set.
  "primary", a "retest" of the same model, and a blind "second" model. Paid: only a person starts one, from the page,
  after its estimate; every request goes through the review spending limits (roadmap F2).
- Agree / disagree on the findings of real reviews (FindingFeedback): the reviewer's precision as the team sees it.
- validation_metrics.report: precision and recall per category, kappa, test-retest, planted found, clean calls.
"""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

from sqlalchemy import exists, select

from ...db import SessionLocal, utcnow
from ...models import (Call, FindingFeedback, ReviewCallReport, TranscriptTurn, ValidationItem, ValidationLabel,
                       ValidationRun, ValidationSet)
from ...schemas import iso
from .. import agent_config, audit, spend_caps
from ..ai_prices import PRICES, cost
from ..events import spawn
from ..knowledge import sample_kit_text
from ..metering import scope
from ..repo import run_db
from ..shipping_price import kit_shipping_amount
from . import validation_metrics as vm
from .evidence import build_evidence
from .prompts import ISSUE_CATEGORIES, call_review_messages
from .validation_transcripts import written_items
from .. import redact

log = logging.getLogger("review.validation")

ROLES = ("primary", "retest", "second")
MAX_CALLS = 60
CATEGORIES = tuple(c for c in ISSUE_CATEGORIES if c != "other")
# One judged transcript, from the 2 Dec runs: about 20K input and 3K output tokens with the full rules (roadmap F3)
EST_INPUT, EST_OUTPUT = 20_000, 3_000


class ValidationError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _name(by: str) -> str:
    name = (by or "").strip()[:60]
    if len(name) < 2:
        raise ValidationError("Type your name first.", 422)
    return name


def _agent_turns(turns: list[dict[str, Any]]) -> list[str]:
    return [f"T{i}" for i, t in enumerate(turns, start=1) if t.get("role") == "agent"]


# ---------------------------------------------------------------------- sets
def rehearsal_calls(limit: int = 30) -> list[int]:
    """Finished phone calls in which the customer spoke, newest first (all calls so far are team rehearsals)."""
    spoke = exists(select(TranscriptTurn.id).where(TranscriptTurn.call_id == Call.id, TranscriptTurn.role == "user"))
    with SessionLocal() as db:
        return list(db.scalars(select(Call.id).where(Call.channel == "phone", Call.status == "completed", spoke)
                               .order_by(Call.created_at.desc()).limit(limit)).all())


def create_set(name: str, by: str, call_ids: list[int] | None = None, written: bool = True,
               seed: int | None = None) -> dict[str, Any]:
    """Freeze a new set: copies of the calls' transcripts, plus the written ones; shuffled once, for good."""
    who = _name(by)
    ids = rehearsal_calls() if call_ids is None else list(call_ids)[:MAX_CALLS]
    rows: list[dict[str, Any]] = []
    with SessionLocal() as db:
        for cid in ids:
            c = db.get(Call, cid)
            if c is None:
                continue
            turns = [{"role": t.role, "text": t.text} for t in db.scalars(
                select(TranscriptTurn).where(TranscriptTurn.call_id == cid).order_by(TranscriptTurn.id)).all()
                if t.role in ("agent", "user") and (t.text or "").strip()]
            if any(t["role"] == "user" for t in turns):
                rows.append({"source": "call", "call_uuid": c.uuid, "turns": turns, "planted": []})
    if written:
        rows += written_items()
    if not rows:
        raise ValidationError("No calls to put in the set.", 422)
    random.Random(seed).shuffle(rows)
    with SessionLocal() as db:
        s = ValidationSet(name=(name or "").strip()[:120] or f"Set of {utcnow():%d %b %Y}", created_by=who)
        db.add(s)
        db.flush()
        for pos, r in enumerate(rows, start=1):
            db.add(ValidationItem(set_id=s.id, position=pos, source=r["source"], call_uuid=r.get("call_uuid"),
                                  turns=r["turns"], planted=r["planted"]))
        audit.record(db, area="review", action="validation.set_created", actor=who,
                     summary=f"Validation set \"{s.name}\" frozen: {len(rows)} transcripts", target_type="validation_set",
                     target_id=s.id)
        db.commit()
        return {"id": s.id, "name": s.name, "items": len(rows)}


def list_sets() -> list[dict[str, Any]]:
    with SessionLocal() as db:
        out = []
        for s in db.scalars(select(ValidationSet).order_by(ValidationSet.id.desc())).all():
            items = db.scalars(select(ValidationItem.id).where(ValidationItem.set_id == s.id)).all()
            labellers = sorted({lb for lb in db.scalars(select(ValidationLabel.labeller)
                                                       .where(ValidationLabel.item_id.in_(items)))})
            out.append({"id": s.id, "name": s.name, "created_by": s.created_by, "created_at": iso(s.created_at),
                        "items": len(items), "labellers": labellers})
        return out


def _items(db, set_id: int) -> list[ValidationItem]:
    if db.get(ValidationSet, set_id) is None:
        raise ValidationError("Validation set not found.", 404)
    return list(db.scalars(select(ValidationItem).where(ValidationItem.set_id == set_id)
                           .order_by(ValidationItem.position)).all())


# ---------------------------------------------------------------------- blind labelling
def labelling_view(set_id: int, labeller: str) -> dict[str, Any]:
    """What a labeller sees: every transcript in the set's order, with THEIR labels only. Never the source (call,
    planted or clean), the planted mistakes, the reviewer's findings or another person's labels."""
    who = _name(labeller)
    with SessionLocal() as db:
        items = _items(db, set_id)
        mine = {lb.item_id: lb.moments for lb in db.scalars(
            select(ValidationLabel).where(ValidationLabel.item_id.in_([i.id for i in items]),
                                          ValidationLabel.labeller == who))}
        return {"set_id": set_id, "labeller": who, "categories": list(CATEGORIES), "items": [
            {"id": i.id, "position": i.position,
             "turns": [{"id": f"T{n}", "role": "agent" if t["role"] == "agent" else "customer", "text": t["text"]}
                       for n, t in enumerate(i.turns or [], start=1)],
             "labels": mine.get(i.id)} for i in items]}


def save_label(item_id: int, labeller: str, moments: dict[str, Any]) -> dict[str, Any]:
    """One person's labels for one transcript: {agent turn: [categories]} (an empty list = that reply is fine)."""
    who = _name(labeller)
    with SessionLocal() as db:
        item = db.get(ValidationItem, item_id)
        if item is None:
            raise ValidationError("Transcript not found.", 404)
        agent = set(_agent_turns(item.turns or []))
        clean: dict[str, list[str]] = {}
        for turn, cats in (moments or {}).items():
            if turn not in agent:
                raise ValidationError(f"{turn} is not an agent reply of this transcript.", 422)
            bad = [c for c in cats or [] if c not in CATEGORIES]
            if bad:
                raise ValidationError(f"Unknown mistake: {bad[0]}.", 422)
            clean[turn] = sorted(set(cats or []))
        missing = sorted(agent - set(clean), key=lambda t: int(t[1:]))
        if missing:
            raise ValidationError(f"Label every agent reply (missing: {', '.join(missing)}).", 422)
        row = db.scalars(select(ValidationLabel).where(ValidationLabel.item_id == item_id,
                                                       ValidationLabel.labeller == who)).first()
        if row is None:
            row = ValidationLabel(item_id=item_id, labeller=who, moments=clean)
            db.add(row)
        else:
            row.moments, row.updated_at = clean, utcnow()
        db.commit()
        return {"item_id": item_id, "labeller": who, "moments": clean}


# ---------------------------------------------------------------------- the reviewer over the set (paid)
def estimate(set_id: int, model: str) -> dict[str, Any]:
    """What one run over the set costs at most: requests, tokens and US$ at the model's price (shown before it starts)."""
    with SessionLocal() as db:
        n = len(_items(db, set_id))
    usd = cost(model, n * EST_INPUT, 0, n * EST_OUTPUT) if model in PRICES else None
    return {"requests": n, "tokens": n * (EST_INPUT + EST_OUTPUT), "usd": round(usd, 2) if usd is not None else None,
            "model": model}


def _told(cfg: dict[str, Any]) -> tuple[str, str, int | None]:
    from .agent import agent_brief
    return agent_brief(cfg, "outbound"), str(cfg.get("interest_rules") or ""), kit_shipping_amount(sample_kit_text(cfg))


async def start_run(set_id: int, model: str, role: str, by: str, confirmed: bool) -> dict[str, Any]:
    """Start a paid run over the set. `confirmed`: the person saw the estimate and said yes (the page asks)."""
    who = _name(by)
    if role not in ROLES:
        raise ValidationError(f"Unknown run kind: {role}.", 422)
    if model not in PRICES:
        raise ValidationError("Only a model with a price can be used (Settings > Review agent).", 422)
    if not confirmed:
        raise ValidationError("Confirm the cost first.", 422)
    cfg = agent_config.load_agent_settings()
    blocked = await run_db(spend_caps.review_blocker, cfg, model)
    if blocked:
        raise ValidationError(blocked, 409)

    def create() -> int:
        with SessionLocal() as db:
            _items(db, set_id)
            if db.scalars(select(ValidationRun).where(ValidationRun.status == "running")).first():
                raise ValidationError("A validation run is already running.", 409)
            run = ValidationRun(set_id=set_id, model=model, role=role, started_by=who, results={})
            db.add(run)
            db.flush()
            audit.record(db, area="review", action="validation.run_started", actor=who,
                         summary=f"Validation run #{run.id} ({role}, {model}) on set #{set_id}",
                         target_type="validation_run", target_id=run.id)
            db.commit()
            return run.id

    run_id = await run_db(create)
    spawn(_execute(run_id, set_id, model, cfg))
    return {"id": run_id, "status": "running"}


async def _execute(run_id: int, set_id: int, model: str, cfg: dict[str, Any]) -> None:
    from . import agent as review  # (the judge, its request and its proof checks: the same as a real review)
    token = review._GUARD.set(spend_caps.RunGuard(run_id, spend_caps.Caps.of(cfg)))
    results: dict[str, list[dict[str, Any]]] = {}
    tokens, error = 0, None
    try:
        with scope():
            def load() -> list[tuple[int, list[dict[str, Any]]]]:
                with SessionLocal() as db:
                    return [(i.id, list(i.turns or [])) for i in _items(db, set_id)]
            items = await run_db(load)
            told, scoring, kit = _told(cfg)
            rubric = str(cfg.get("review_rubric") or "")
            company = str(cfg.get("company_name") or "our company")
            effort = str(cfg.get("review_reasoning_effort") or "")
            sem = asyncio.Semaphore(review.CALL_CONCURRENCY)

            async def one(item_id: int, turns: list[dict[str, Any]]) -> None:
                nonlocal tokens
                pack = build_evidence({"direction": "outbound"}, [{"role": t["role"], "text": t["text"],
                                                                   "offset_ms": None} for t in turns], None)
                async with sem:
                    raw, used = await review._ask_json(model, call_review_messages(rubric, company, told, pack), 4000,
                                                       effort=effort)
                tokens += used
                ev = review.validate_call_review(raw, pack, told, scoring, kit)
                results[str(item_id)] = [{"turn": i["turn"], "category": i["category"], "severity": i["severity"],
                                          "cause": i.get("cause")} for i in ev["issues"]]

            outcomes = await asyncio.gather(*(one(i, t) for i, t in items), return_exceptions=True)
            failures = [o for o in outcomes if isinstance(o, BaseException)]
            if failures:
                error = f"{len(failures)} of {len(items)} transcripts couldn't be judged: {redact.error_text(failures[0], 300)}"[:1000]
    except Exception as e:  # noqa: BLE001
        log.exception("validation run #%d failed", run_id)
        error = redact.error_text(e, 1000)
    finally:
        guard = review._GUARD.get()
        if guard is not None and guard.stopped:
            error = guard.stopped
        review._GUARD.reset(token)

    def finish() -> None:
        with SessionLocal() as db:
            run = db.get(ValidationRun, run_id)
            if run is None:
                return
            run.results, run.tokens, run.finished_at = results, tokens, utcnow()
            run.status = "failed" if error and not results else "done"
            run.error = error
            db.commit()
    await run_db(finish)


def recover_on_startup() -> int:
    """Runs still "running" from a previous process can't finish."""
    with SessionLocal() as db:
        n = 0
        for run in db.scalars(select(ValidationRun).where(ValidationRun.status == "running")).all():
            run.status, run.error, run.finished_at = "failed", "Interrupted by a backend restart.", utcnow()
            n += 1
        db.commit()
        return n


# ---------------------------------------------------------------------- the numbers
def set_report(set_id: int, precision_bar: float = vm.BARS["precision"]) -> dict[str, Any]:
    with SessionLocal() as db:
        items = _items(db, set_id)
        by_item: dict[int, dict[str, dict[str, list[str]]]] = {}
        for lb in db.scalars(select(ValidationLabel).where(ValidationLabel.item_id.in_([i.id for i in items]))
                             .order_by(ValidationLabel.id)):
            by_item.setdefault(lb.item_id, {})[lb.labeller] = lb.moments or {}
        runs = [{"id": r.id, "role": r.role, "model": r.model, "status": r.status, "results": r.results or {},
                 "created_at": iso(r.created_at), "tokens": r.tokens, "error": r.error}
                for r in db.scalars(select(ValidationRun).where(ValidationRun.set_id == set_id)
                                    .order_by(ValidationRun.id.desc()))]
    meta = [{"id": i.id, "source": i.source, "agent_turns": _agent_turns(i.turns or []), "planted": i.planted or []}
            for i in items]
    done = [r for r in runs if r["status"] == "done"]
    latest: list[dict[str, Any]] = []
    for role in ROLES:  # the newest finished run of each kind
        r = next((x for x in done if x["role"] == role), None)
        if r:
            latest.append(r)
    out = vm.report(meta, by_item, latest, CATEGORIES, precision_bar)
    out["set_id"] = set_id
    out["items"] = {"total": len(items), **{s: sum(1 for i in items if i.source == s) for s in ("call", "planted",
                                                                                               "clean")}}
    out["labelled"] = {name: sum(1 for by in by_item.values() if name in by)
                       for name in sorted({n for by in by_item.values() for n in by})}
    out["all_runs"] = [{k: v for k, v in r.items() if k != "results"} for r in runs]
    return out


# ---------------------------------------------------------------------- agree / disagree on real reviews
def give_feedback(report_id: int, turn: str, category: str, verdict: str, by: str,
                  note: str | None = None) -> dict[str, Any]:
    who = _name(by)
    if verdict not in ("agree", "disagree"):
        raise ValidationError("Agree or disagree.", 422)
    with SessionLocal() as db:
        rep = db.get(ReviewCallReport, report_id)
        if rep is None:
            raise ValidationError("Review not found.", 404)
        if not any(i.get("turn") == turn and i.get("category") == category
                   for i in (rep.evaluation or {}).get("issues") or []):
            raise ValidationError("That finding isn't in this review.", 404)
        row = db.scalars(select(FindingFeedback).where(FindingFeedback.report_id == report_id,
                                                       FindingFeedback.turn == turn,
                                                       FindingFeedback.category == category,
                                                       FindingFeedback.by == who)).first()
        if row is None:
            row = FindingFeedback(report_id=report_id, turn=turn, category=category, verdict=verdict, by=who)
            db.add(row)
        row.verdict, row.note = verdict, (note or "").strip()[:500] or None
        db.commit()
        return {"report_id": report_id, "turn": turn, "category": category, "verdict": verdict, "by": who}


def feedback_summary() -> dict[str, Any]:
    """Agreement with the reviewer's findings on real reviews, per category (a finding counts once: the majority of
    the people who judged it; a tie counts as disagree)."""
    with SessionLocal() as db:
        votes: dict[tuple[int, str, str], list[str]] = {}
        for f in db.scalars(select(FindingFeedback)):
            votes.setdefault((f.report_id, f.turn, f.category), []).append(f.verdict)
    per: dict[str, dict[str, int]] = {}
    for (_, _, cat), vs in votes.items():
        ok = vs.count("agree") > vs.count("disagree")
        for key in (cat, "all"):
            d = per.setdefault(key, {"agree": 0, "disagree": 0})
            d["agree" if ok else "disagree"] += 1
    return {cat: {**d, "precision": round(d["agree"] / (d["agree"] + d["disagree"]), 3),
                  "range": vm.wilson(d["agree"], d["agree"] + d["disagree"])} for cat, d in per.items()}
