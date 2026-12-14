"""The team's labels (SUPER wave 3, W3-2.1): what a person says is right, so the switched-off features can be judged on
the team's answers instead of a chat's guesses.

On the labelling page (frontend /review/labels) a team member opens a call and, for each customer line:
- writes what was really said, when speech recognition got it wrong (word error rate);
- ticks what the line does: asks us something, tells us something, "I already told you", can't hear her, only checks
  the line, "don't call me", the pushback it raises (message_reading.OBJECTION_KINDS), whether it speaks of a budget,
  and the speaker's part in the decision (message_reading.ROLES); on a line with pushback, whether her reply (shown
  under the line) handled it: yes / no / can't tell ("reply_ok", scored by services/objection_scoring.py);
and for the whole call gives the right lead priority (lead_engine.PRIORITIES) and the real outcome when known
(outcomes.STAGES). The 40 lines of the STT benchmark (SUPER S2-3) are the first transcript task.

Rules:
- Every save is a new row (models.TeamLabel). A person's newest row for an item is their label; nobody's save ever
  changes another person's rows. Two people may label the same item: agreement is counted, never averaged away.
- The page never shows another person's label, the lead engine's priority or the AI's reading (blind labelling).
- Calls the rules were built on (calls 95-105, the registered set calls-95-105-replays) are "seen"; every other call is
  "held out": tools/eval_labels.py freeze writes them to separate files and registers them in
  backend/datasets/manifest.json (held-out sets: "used for tuning: no").
- Recordings and transcripts stay on this PC: nothing here sends anything anywhere.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Call, Lead, Outcome, TeamLabel, TranscriptTurn
from . import lead_engine, outcomes
from .message_reading import OBJECTION_KINDS, ROLES

KINDS = ("transcript", "reading", "lead", "stt")
# what a line does (each a yes / no tick); "asks", "told", "cant_hear", "no_calls" and "line_check" are the decisions a
# READING_* switch can hand to the AI reading (message_reading.decision), "tells" is the reading's "tell" intent
# Phase 3 (14 Dec 2026): what the understanding is judged on, the user's list: asking, telling, correcting, buying
# interest, urgency, a call at another time, can't talk now, never call again, ending the conversation. A label saved
# before these were offered has no value for them (labels_version 1): it is never counted as "no".
TICKS = ("asks", "tells", "corrects", "told", "interest", "urgent", "callback", "busy_now", "no_calls", "ending",
         "cant_hear", "line_check", "budget")
TICK_LABELS = {"asks": "Asks us something", "tells": "Tells us something", "corrects": "Corrects something said earlier",
               "told": "\"I already told you\"", "interest": "Shows buying interest (price, sample, order, next step)",
               "urgent": "Needs it quickly", "callback": "Wants a call at another time (\"call me tomorrow\")",
               "busy_now": "Can't talk right now", "no_calls": "Never call again (stop calling me)",
               "ending": "Ends the conversation (bye, hanging up)", "cant_hear": "Can't hear her",
               "line_check": "Only checks the line (\"hello?\")", "budget": "Speaks of a budget or price they can pay"}
LABELS_VERSION = 2
OBJECTION_LABELS = {"price": "Price", "moq": "Minimum order", "existing_supplier": "Has a supplier",
                    "timeline": "Timeline", "quality": "Quality", "trust": "Trust (doubts about us)",
                    "not_interested": "Not interested", "need_details": "Wants details first"}
ROLE_LABELS = {"decides": "Decides", "advises": "Advises / passes it on", "unknown": "Can't tell"}
OUTCOMES = (*outcomes.STAGES, "unknown")
SEEN_CALL_IDS = frozenset(range(95, 106))  # the registered set calls-95-105-replays: every roadmap item was built on them
STT_SET = "stt-bench-lines-2026-12-05"     # the 40 STT benchmark lines (registered by SUPER S3-7)
NAME_MIN, NAME_MAX, TEXT_MAX = 2, 60, 1000
MANIFEST = Path(__file__).resolve().parents[2] / "datasets" / "manifest.json"


class LabelError(ValueError):
    """A label that can't be saved, in words for the person."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def clean_name(raw: Any) -> str:
    name = " ".join(str(raw or "").split())
    if not NAME_MIN <= len(name) <= NAME_MAX:
        raise LabelError(f"Type your name first ({NAME_MIN}-{NAME_MAX} letters): every label carries it.")
    return name


def _same(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


def split_of(call_id: int | None) -> str:
    return "seen" if call_id in SEEN_CALL_IDS else "held_out"


def choices() -> dict[str, Any]:
    """What the page offers (from the modules that use the answers, so the two never drift apart)."""
    return {"ticks": [{"value": k, "label": TICK_LABELS[k]} for k in TICKS],
            "objections": [{"value": k, "label": OBJECTION_LABELS.get(k, k)} for k in OBJECTION_KINDS],
            "roles": [{"value": k, "label": ROLE_LABELS.get(k, k)} for k in ROLES],
            "priorities": [{"value": k, "label": lead_engine.LABELS[k]} for k in lead_engine.PRIORITIES],
            "outcomes": [{"value": k, "label": outcomes.LABELS.get(k, "Not known")} for k in OUTCOMES]}


# ------------------------------------------------------------------------------------------------ checking a label
def check_reading(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise LabelError("A line's label must be a set of ticks.")
    if raw.get("skip"):
        return {"skip": True}  # (the line can't be judged: noise, half a word, not the customer)
    out: dict[str, Any] = {k: bool(raw.get(k)) for k in TICKS}
    out["v"] = LABELS_VERSION
    objections = raw.get("objections") or []
    if not isinstance(objections, list) or any(o not in OBJECTION_KINDS for o in objections):
        raise LabelError(f"Unknown pushback: choose from {', '.join(OBJECTION_KINDS)}.")
    out["objections"] = sorted(set(objections))
    role = raw.get("role") or "unknown"
    if role not in ROLES:
        raise LabelError(f"Unknown role: choose from {', '.join(ROLES)}.")
    out["role"] = role
    reply_ok = raw.get("reply_ok")
    if reply_ok is not None and not isinstance(reply_ok, bool):
        raise LabelError("Her reply: yes, no, or leave it as can't tell.")
    if isinstance(reply_ok, bool) and out["objections"]:  # (only a line with pushback has a reply to judge)
        out["reply_ok"] = reply_ok
    return out


def check_transcript(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise LabelError("Send the words that were really said.")
    if raw.get("skip"):
        return {"skip": True}  # (can't make it out)
    text = " ".join(str(raw.get("text") or "").split())
    if not text:
        raise LabelError("Write what was really said, or mark the line \"can't make it out\".")
    if len(text) > TEXT_MAX:
        raise LabelError(f"At most {TEXT_MAX} letters.")
    return {"text": text}


def check_lead(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise LabelError("Choose a priority.")
    if raw.get("priority") not in lead_engine.PRIORITIES:
        raise LabelError(f"Choose a priority: {', '.join(lead_engine.PRIORITIES)}.")
    outcome = raw.get("outcome") or "unknown"
    if outcome not in OUTCOMES:
        raise LabelError(f"Unknown outcome: choose from {', '.join(OUTCOMES)}.")
    return {"priority": raw["priority"], "outcome": outcome}


# ------------------------------------------------------------------------------------------------ reading labels
def _newest(rows: list[TeamLabel]) -> dict[tuple[str, str, str], TeamLabel]:
    """(kind, item, labeller casefolded) -> that person's newest row."""
    out: dict[tuple[str, str, str], TeamLabel] = {}
    for r in sorted(rows, key=lambda r: r.id):
        out[(r.kind, r.item, r.labeller.casefold())] = r
    return out


def current(db: Session, *, kind: str | None = None, call_id: int | None = None) -> list[TeamLabel]:
    """Every person's newest label (optionally of one kind / one call)."""
    q = select(TeamLabel)
    if kind:
        q = q.where(TeamLabel.kind == kind)
    if call_id is not None:
        q = q.where(TeamLabel.call_id == call_id)
    return list(_newest(list(db.scalars(q).all())).values())


def save(db: Session, *, kind: str, item: str, by: str, data: Any, call_id: int | None = None,
         turn_id: int | None = None) -> TeamLabel:
    """A new row: this person's label for the item from now on. Nobody else's row is read or changed."""
    who = clean_name(by)
    checked = {"transcript": check_transcript, "reading": check_reading, "lead": check_lead,
               "stt": check_transcript}[kind](data)
    row = TeamLabel(kind=kind, item=item, call_id=call_id, turn_id=turn_id, labeller=who, data=checked)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# ------------------------------------------------------------------------------------------------ calls
def _customer_turns(db: Session, call_id: int) -> list[TranscriptTurn]:
    return list(db.scalars(select(TranscriptTurn).where(TranscriptTurn.call_id == call_id)
                           .order_by(TranscriptTurn.id)).all())


def list_calls(db: Session, by: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """Finished calls where the customer said something, newest first, with how far their labelling is."""
    lines = dict(db.execute(select(TranscriptTurn.call_id, func.count()).where(TranscriptTurn.role == "user")
                            .group_by(TranscriptTurn.call_id)).all())
    ids = sorted((c for c, n in lines.items() if n), reverse=True)[:limit]
    if not ids:
        return []
    calls = {c.id: c for c in db.scalars(select(Call).where(Call.id.in_(ids))).all()}
    leads = {lead.id: lead for lead in db.scalars(select(Lead).where(
        Lead.id.in_({c.lead_id for c in calls.values() if c.lead_id}))).all()}
    labelled: dict[int, set[str]] = defaultdict(set)
    mine: Counter[int] = Counter()
    lead_done: set[int] = set()
    who = (by or "").strip().casefold()
    for r in current(db):
        if r.call_id is None:
            continue
        labelled[r.call_id].add(r.labeller.casefold())
        if who and r.labeller.casefold() == who:
            if r.kind == "reading":
                mine[r.call_id] += 1
            elif r.kind == "lead":
                lead_done.add(r.call_id)
    out = []
    for cid in ids:
        c = calls.get(cid)
        if c is None or c.status in ("queued", "initiated", "ringing", "in_progress"):
            continue
        lead = leads.get(c.lead_id) if c.lead_id else None
        out.append({"id": c.id, "uuid": c.uuid, "at": c.created_at.isoformat() if c.created_at else None,
                    "lead": lead.name if lead is not None else None, "channel": c.channel, "is_test": bool(c.is_test),
                    "lines": lines[cid], "mine": mine[cid], "lead_labelled": cid in lead_done,
                    "labellers": len(labelled[cid]), "split": split_of(cid),
                    "has_recording": bool(c.recording_path or c.recording_url)})
    return out


def call_task(db: Session, call_id: int, by: str) -> dict[str, Any]:
    """One call for one person: its customer lines with what she said just before and just after each ("after": None
    when the customer spoke again first), and only THIS person's labels (never another's, the engine's priority or
    the AI's reading)."""
    call = db.get(Call, call_id)
    if call is None:
        raise LabelError("Call not found.", 404)
    who = clean_name(by)
    own = {(r.kind, r.item): r.data for r in current(db, call_id=call_id) if _same(r.labeller, who)}
    others = Counter((r.kind, r.item) for r in current(db, call_id=call_id) if not _same(r.labeller, who))
    lines, before, n = [], "", 0
    for t in _customer_turns(db, call_id):
        if t.role == "agent":
            before = t.text
            if lines and not lines[-1]["after"]:  # her first line after the NEWEST customer line: an earlier line
                lines[-1]["after"] = t.text      # the customer followed up on never gets one (it stays None)
            continue
        if t.role != "user":
            continue
        n += 1
        item = f"turn:{t.id}"
        lines.append({"turn_id": t.id, "n": t.line_n or n, "text": t.text, "offset_ms": t.offset_ms, "before": before,
                      "after": None,
                      "transcript": own.get(("transcript", item)), "reading": own.get(("reading", item)),
                      "others": others[("reading", item)]})
    lead = db.get(Lead, call.lead_id) if call.lead_id else None
    return {"call": {"id": call.id, "uuid": call.uuid, "at": call.created_at.isoformat() if call.created_at else None,
                     "lead": lead.name if lead is not None else None, "is_test": bool(call.is_test),
                     "split": split_of(call.id), "has_recording": bool(call.recording_path or call.recording_url)},
            "lines": lines, "lead": own.get(("lead", f"call:{call.id}")), "lead_others": others[("lead", f"call:{call.id}")],
            "recorded_outcome": real_outcome(db, call.id), "choices": choices()}


def save_line(db: Session, call_id: int, turn_id: int, by: str, *, transcript: Any = None,
              reading: Any = None) -> dict[str, Any]:
    turn = db.get(TranscriptTurn, turn_id)
    if turn is None or turn.call_id != call_id or turn.role != "user":
        raise LabelError("That line is not a customer line of this call.", 404)
    if transcript is None and reading is None:
        raise LabelError("Nothing to save.")
    saved = {}
    if transcript is not None:
        saved["transcript"] = save(db, kind="transcript", item=f"turn:{turn_id}", by=by, data=transcript,
                                   call_id=call_id, turn_id=turn_id).data
    if reading is not None:
        saved["reading"] = save(db, kind="reading", item=f"turn:{turn_id}", by=by, data=reading, call_id=call_id,
                                turn_id=turn_id).data
    return {"turn_id": turn_id, **saved}


def save_lead(db: Session, call_id: int, by: str, data: Any) -> dict[str, Any]:
    if db.get(Call, call_id) is None:
        raise LabelError("Call not found.", 404)
    return save(db, kind="lead", item=f"call:{call_id}", by=by, data=data, call_id=call_id).data


def real_outcome(db: Session, call_id: int) -> str | None:
    """The sales result recorded after this call (roadmap H-B ledger): its newest row no correction replaced."""
    rows = list(db.scalars(select(Outcome).where(Outcome.call_id == call_id)).all())
    if not rows:
        return None
    everyone = list(db.scalars(select(Outcome).where(Outcome.lead_id == rows[0].lead_id)).all())
    gone = {r.corrects_id for r in everyone if r.corrects_id is not None}
    live = [r for r in rows if r.id not in gone and r.stage != outcomes.WITHDRAWN]
    return max(live, key=lambda r: (r.happened_on, r.id)).stage if live else None


# ------------------------------------------------------------------------------------------------ the STT bench lines
def stt_dir() -> Path | None:
    """The private STT bench folder: LABELS_STT_BENCH_DIR, else the folder of its registered set."""
    configured = get_settings().labels_stt_bench_dir.strip()
    if configured:
        return Path(configured)
    try:
        sets = json.loads(MANIFEST.read_text(encoding="utf-8"))["sets"]
    except (OSError, ValueError, KeyError):
        return None
    entry = next((s for s in sets if s.get("name") == STT_SET), None)
    return Path(entry["path"]).parent if entry and entry.get("path") else None


def _stt_lines() -> list[dict[str, Any]]:
    folder = stt_dir()
    f = folder / "lines.json" if folder else None
    if f is None or not f.exists():
        return []
    data = json.loads(f.read_text(encoding="utf-8"))
    return list(data.get("lines") or [])


def stt_task(db: Session, by: str) -> dict[str, Any]:
    who = clean_name(by)
    own = {r.item: r.data for r in current(db, kind="stt") if _same(r.labeller, who)}
    lines = [{"n": str(x["n"]), "heard": x.get("heard_live") or "", "sec": x.get("sec"),
              "label": own.get(f"stt:{x['n']}")} for x in _stt_lines()]
    return {"available": bool(lines), "lines": lines}


def stt_clip(n: str) -> Path:
    line = next((x for x in _stt_lines() if str(x["n"]) == str(n)), None)
    folder = stt_dir()
    if line is None or folder is None:
        raise LabelError("No such line.", 404)
    clip = (folder / "clips" / Path(str(line["clip"])).name)
    if not clip.exists():
        raise LabelError("The clip is not on this PC.", 404)
    return clip


def save_stt(db: Session, n: str, by: str, data: Any) -> dict[str, Any]:
    if not any(str(x["n"]) == str(n) for x in _stt_lines()):
        raise LabelError("No such line.", 404)
    return save(db, kind="stt", item=f"stt:{n}", by=by, data=data).data


# ------------------------------------------------------------------------------------------------ progress
def summary(db: Session) -> dict[str, Any]:
    """Per kind: items labelled, by how many people, and where two people agree (no label's content is shown)."""
    rows = current(db)
    out: dict[str, Any] = {}
    for kind in KINDS:
        by_item: dict[str, list[TeamLabel]] = defaultdict(list)
        for r in rows:
            if r.kind == kind:
                by_item[r.item].append(r)
        both = [v for v in by_item.values() if len(v) >= 2]
        agree = sum(1 for v in both if all(_comparable(x.data) == _comparable(v[0].data) for x in v[1:]))
        out[kind] = {"items": len(by_item), "labellers": len({r.labeller.casefold() for r in rows if r.kind == kind}),
                     "two_or_more": len(both), "agree": agree,
                     "held_out": sum(1 for v in by_item.values() if split_of(v[0].call_id) == "held_out")
                     if kind != "stt" else 0}
    return out


def _comparable(data: Any) -> str:
    if isinstance(data, dict) and "text" in data:
        return " ".join(str(data["text"]).casefold().split())
    return json.dumps(data, sort_keys=True)


# ------------------------------------------------------------------------------------------------ frozen sets
def agreed(rows: list[TeamLabel]) -> tuple[dict[str, Any] | None, list[str]]:
    """One item's labels from several people: the fields they all agree on (a disagreement leaves that field out) and
    the fields they disagree on. Skips: an item someone couldn't judge is left out when everyone skipped it."""
    datas = [r.data for r in rows if not (isinstance(r.data, dict) and r.data.get("skip"))]
    if not datas:
        return None, []
    keys = sorted({k for d in datas for k in d})
    out, disagree = {}, []
    for k in keys:
        values = [json.dumps(d.get(k), sort_keys=True) if k != "text" else " ".join(str(d.get(k)).split())
                  for d in datas]
        if len(set(values)) == 1:
            out[k] = datas[0].get(k)
        else:
            disagree.append(k)
    return out, disagree


def export(db: Session) -> dict[str, Any]:
    """Every agreed label in the form its evaluator reads, split seen / held out:
    reading    -> message_reading_eval.py --lines: [{"text", "before": [{role, content}], "labels": {...}}]
    transcript -> [{"call", "turn_id", "heard", "said"}]
    lead       -> [{"call", "uuid", "priority", "outcome", "recorded_outcome"}]
    stt        -> stt_bench.py score --labels: {"n": "what was said"}"""
    rows = current(db)
    groups: dict[tuple[str, str], list[TeamLabel]] = defaultdict(list)
    for r in rows:
        groups[(r.kind, r.item)].append(r)
    out: dict[str, Any] = {k: {"seen": [], "held_out": []} for k in ("reading", "transcript", "lead")}
    out["stt"] = {}
    disagreements: Counter[str] = Counter()
    histories: dict[int, list[TranscriptTurn]] = {}
    for (kind, item), rs in sorted(groups.items()):
        data, disagree = agreed(rs)
        disagreements.update(f"{kind}.{k}" for k in disagree)
        if data is None or not data:
            continue
        by = sorted({r.labeller for r in rs})
        if kind == "stt":
            if "text" in data:
                out["stt"][item.split(":", 1)[1]] = data["text"]
            continue
        call_id = rs[0].call_id
        split = split_of(call_id)
        if kind == "lead":
            call = db.get(Call, call_id)
            out["lead"][split].append({"call": call_id, "uuid": call.uuid if call else None, **data,
                                       "recorded_outcome": real_outcome(db, call_id), "labelled_by": by})
            continue
        turns = histories.setdefault(call_id, _customer_turns(db, call_id))
        turn_id = rs[0].turn_id
        before, text = [], None
        for t in turns:
            if t.id == turn_id:
                text = t.text
                break
            if t.role in ("agent", "user") and (t.text or "").strip():
                before.append({"role": "user" if t.role == "user" else "assistant", "content": " ".join(t.text.split())})
        if text is None:
            continue
        if kind == "reading":
            out["reading"][split].append({"call": call_id, "turn_id": turn_id, "text": " ".join(text.split()),
                                          "before": before, "labels": data, "labelled_by": by})
        elif "text" in data:
            out["transcript"][split].append({"call": call_id, "turn_id": turn_id, "heard": text, "said": data["text"],
                                             "labelled_by": by})
    out["disagreements"] = dict(disagreements)
    return out
