"""Sales results (roadmap H-B): what really happened with each lead after the calls, in an append-only ledger.

Stages: contacted, interested, quote sent, sample sent, won, lost. Each result has the day it happened (India time),
an optional value in rupees (a quote, an order), a lost reason, a note and the name of whoever entered it. A result
is never edited or deleted: a correction is a new row that names the one it replaces, and "withdrawn" takes back one
entered by mistake. A lead's result is its newest result that nothing corrected. Results go only with their lead
(deleting a lead deletes them: privacy).

Each result is tied to the conversation it followed: the lead's newest phone call in which the customer spoke, on or
before the result's day. That call's stamp (roadmap H-C) names the versions that made it.

A sheet import (CSV: phone, stage, date, and optionally value, lost reason, note, by) is previewed, then committed all
or nothing. It never creates a lead: a phone that matches no lead is an error. Each row's fingerprint is kept, so
importing the same sheet again adds nothing.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from ..models import Call, Lead, Outcome, TranscriptTurn
from ..schemas import iso
from .compliance import IST
from .lead_csv import COLUMN_ALIASES as LEAD_COLUMNS, decode, map_columns
from .phone import normalize_phone

STAGES = ("contacted", "interested", "quote_sent", "sample_sent", "won", "lost")
WITHDRAWN = "withdrawn"  # a correction only: the result it names was entered by mistake
LABELS = {"contacted": "Contacted", "interested": "Interested", "quote_sent": "Quote sent", "sample_sent": "Sample sent",
          "won": "Won", "lost": "Lost", WITHDRAWN: "Withdrawn"}
# what a sheet may call each stage (compared without case, spaces, dashes or underscores)
STAGE_WORDS = {
    "contacted": ("contacted", "contact", "called", "spoke", "connected"),
    "interested": ("interested", "interest", "hot", "warm", "followup", "follow up", "follow-up"),
    "quote_sent": ("quote sent", "quote", "quoted", "quotation", "quotation sent", "price sent", "rate sent"),
    "sample_sent": ("sample sent", "sample", "samples", "sample kit", "kit sent", "sample dispatched"),
    "won": ("won", "win", "order", "ordered", "order received", "order placed", "closed won", "converted", "sale",
            "sold", "deal", "deal closed"),
    "lost": ("lost", "closed lost", "not interested", "rejected", "dead", "dropped", "no deal"),
}
SHEET_COLUMNS = {
    "phone": LEAD_COLUMNS["phone"],
    "stage": ("stage", "status", "result", "outcome", "sales stage", "sales result", "deal stage"),
    "date": ("date", "day", "on", "when", "result date", "stage date", "date of result"),
    "value": ("value", "amount", "order value", "quote value", "deal value", "price", "rs", "inr", "rupees", "₹"),
    "lost_reason": ("lost reason", "reason", "why lost", "loss reason", "reason lost"),
    "note": ("note", "notes", "remark", "remarks", "comment", "comments"),
    "by": ("by", "entered by", "recorded by", "salesperson", "sales person", "owner", "rep", "executive"),
    "name": LEAD_COLUMNS["name"],
}
MAX_VALUE = 100_000_000  # ₹10 crore: larger is a typo
EARLIEST = date(2020, 1, 1)
NAME_MIN, NAME_MAX, NOTE_MAX, REASON_MAX = 2, 60, 1000, 200
MAX_ROWS = 5000
_DAY_FIRST = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%d.%m.%y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y",
              "%d-%b-%Y", "%d-%b-%y", "%d %b %y")


class OutcomeError(ValueError):
    """A result that can't be saved, in words for the person entering it."""


def today_ist() -> date:
    return datetime.now(IST).date()


def _key(text: str) -> str:
    return re.sub(r"[\s_\-./]+", " ", str(text or "").strip().lower()).strip()


_STAGE_BY_WORD = {_key(w): stage for stage, words in STAGE_WORDS.items() for w in (stage, LABELS[stage], *words)}


def parse_stage(raw: Any, *, withdrawn_ok: bool = False) -> str:
    stage = _STAGE_BY_WORD.get(_key(raw))
    if stage is None and withdrawn_ok and _key(raw) == WITHDRAWN:
        return WITHDRAWN
    if stage is None:
        raise OutcomeError(f"stage '{str(raw or '').strip()[:40]}' not understood: use one of "
                           f"{', '.join(LABELS[s] for s in STAGES)}")
    return stage


def parse_day(raw: Any, today: date | None = None) -> date:
    """A day, day first (04/12/2026 is 4 December), or YYYY-MM-DD; never in the future, never before 2020."""
    today = today or today_ist()
    if isinstance(raw, date) and not isinstance(raw, datetime):
        day = raw
    else:
        text = re.sub(r"\s+", " ", str(raw or "").strip())
        text = re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2})?$", "", text)  # a time after the day (a spreadsheet's date cell)
        day = None
        for fmt in _DAY_FIRST:
            try:
                day = datetime.strptime(text, fmt).date()
                break
            except ValueError:
                continue
        if day is None:
            raise OutcomeError(f"date '{text[:40]}' not understood: write the day first, like 04/12/2026")
    if day > today:
        raise OutcomeError(f"date {day:%d/%m/%Y} is in the future")
    if day < EARLIEST:
        raise OutcomeError(f"date {day:%d/%m/%Y} is before 2020")
    return day


def parse_value(raw: Any) -> int | None:
    """Rupees as a whole number: "₹12,500", "Rs. 12500/-", "12500.00" -> 12500; empty -> None."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        number = float(raw)
    else:
        text = re.sub(r"(?i)^(₹|rs\.?|inr)\s*|/-$|\s", "", str(raw).strip()).replace(",", "")
        try:
            number = float(text)
        except ValueError:
            raise OutcomeError(f"value '{str(raw).strip()[:40]}' is not an amount in rupees") from None
    if not 0 <= number <= MAX_VALUE:
        raise OutcomeError(f"value {number:,.0f} is out of range (0 to {MAX_VALUE:,})")
    return int(round(number))


def clean_name(raw: Any) -> str:
    """The name of whoever entered it: control characters dropped, single spaces, at most 60 characters."""
    out = []
    for ch in str(raw or ""):
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Zl", "Zp", "Cs", "Co", "Cn"):
            out.append(" ")
        elif cat == "Cf" and ch not in "‌‍":
            continue
        else:
            out.append(ch)
    name = " ".join("".join(out).split())[:NAME_MAX]
    if len(name) < NAME_MIN:
        raise OutcomeError("say who is entering it (your name, at least 2 letters)")
    return name


def _text(raw: Any, cap: int) -> str | None:
    text = " ".join(str(raw or "").split())
    return text[:cap] or None


# ------------------------------------------------------------------------------------------------ the ledger
def _superseded(rows: list[Outcome]) -> set[int]:
    return {r.corrects_id for r in rows if r.corrects_id is not None}


def _row_out(r: Outcome, superseded: set[int], calls: dict[int, Call]) -> dict[str, Any]:
    call = calls.get(r.call_id) if r.call_id else None
    stamp = call.stamp if call is not None and isinstance(call.stamp, dict) else {}
    return {"id": r.id, "stage": r.stage, "label": LABELS.get(r.stage, r.stage),
            "happened_on": r.happened_on.isoformat(), "value_inr": r.value_inr, "lost_reason": r.lost_reason,
            "note": r.note, "entered_by": r.entered_by, "source": r.source, "corrects_id": r.corrects_id,
            "corrected": r.id in superseded, "created_at": iso(r.created_at),
            "call": None if call is None else {"uuid": call.uuid, "at": iso(call.created_at),
                                               "release": stamp.get("release"),
                                               "settings_rev": stamp.get("settings_rev")}}


def current(rows: list[Outcome]) -> Outcome | None:
    """The lead's result: its newest row (by day, then entry) that no correction replaced and that is no withdrawal."""
    superseded = _superseded(rows)
    live = [r for r in rows if r.id not in superseded and r.stage != WITHDRAWN]
    return max(live, key=lambda r: (r.happened_on, r.id)) if live else None


def lead_results(db: Session, lead_id: int) -> dict[str, Any]:
    rows = list(db.scalars(select(Outcome).where(Outcome.lead_id == lead_id)).all())
    superseded = _superseded(rows)
    ids = {r.call_id for r in rows if r.call_id}
    calls = {c.id: c for c in db.scalars(select(Call).where(Call.id.in_(ids))).all()} if ids else {}
    items = [_row_out(r, superseded, calls) for r in sorted(rows, key=lambda r: (r.happened_on, r.id), reverse=True)]
    now = current(rows)
    return {"lead_id": lead_id, "current": None if now is None else _row_out(now, superseded, calls), "items": items,
            "stages": [{"value": s, "label": LABELS[s]} for s in STAGES]}


def conversation_before(db: Session, lead_id: int, day: date) -> int | None:
    """The lead's newest phone call in which the customer spoke, made on or before `day` (India time)."""
    end = datetime.combine(day + timedelta(days=1), time(0), IST)
    spoke = exists(select(TranscriptTurn.id).where(TranscriptTurn.call_id == Call.id, TranscriptTurn.role == "user"))
    return db.scalar(select(Call.id).where(Call.lead_id == lead_id, Call.channel == "phone", Call.created_at < end,
                                           spoke).order_by(Call.created_at.desc()).limit(1))


def check(db: Session, lead_id: int, data: dict[str, Any], *, today: date | None = None) -> dict[str, Any]:
    """A result to add, checked: {stage, happened_on, value_inr, lost_reason, note, entered_by, corrects_id}."""
    corrects = data.get("corrects_id")
    corrects = int(corrects) if corrects not in (None, "", 0, "0") else None
    stage = parse_stage(data.get("stage"), withdrawn_ok=corrects is not None)
    lost_reason = _text(data.get("lost_reason"), REASON_MAX)
    if lost_reason and stage != "lost":
        raise OutcomeError("a lost reason goes with the stage Lost")
    out = {"stage": stage, "happened_on": parse_day(data.get("happened_on"), today),
           "value_inr": parse_value(data.get("value_inr")), "lost_reason": lost_reason,
           "note": _text(data.get("note"), NOTE_MAX), "entered_by": clean_name(data.get("entered_by")),
           "corrects_id": corrects}
    if corrects is not None:
        old = db.get(Outcome, corrects)
        if old is None or old.lead_id != lead_id:
            raise OutcomeError("the result to correct is not one of this lead's")
        if db.scalar(select(Outcome.id).where(Outcome.corrects_id == corrects).limit(1)) is not None:
            raise OutcomeError("that result was already corrected: correct the newer one")
    return out


def add(db: Session, lead_id: int, data: dict[str, Any], *, source: str = "manual", import_key: str | None = None,
        today: date | None = None) -> Outcome:
    """Adds one checked result in the caller's transaction (OutcomeError: nothing added)."""
    if db.get(Lead, lead_id) is None:
        raise OutcomeError("lead not found")
    clean = check(db, lead_id, data, today=today)
    row = Outcome(lead_id=lead_id, source=source, import_key=import_key,
                  call_id=conversation_before(db, lead_id, clean["happened_on"]), **clean)
    db.add(row)
    db.flush()
    return row


def for_call(db: Session, call_id: int) -> list[dict[str, Any]]:
    """The results that followed this call (the call page)."""
    rows = list(db.scalars(select(Outcome).where(Outcome.call_id == call_id)).all())
    if not rows:
        return []
    everyone = list(db.scalars(select(Outcome).where(Outcome.lead_id == rows[0].lead_id)).all())
    superseded = _superseded(everyone)
    return [{"stage": r.stage, "label": LABELS.get(r.stage, r.stage), "happened_on": r.happened_on.isoformat(),
             "value_inr": r.value_inr, "corrected": r.id in superseded}
            for r in sorted(rows, key=lambda r: (r.happened_on, r.id))]


def describe(row: Outcome, lead: Lead) -> str:
    """The activity log's sentence for a result."""
    who = f"{lead.name} ({lead.phone})" if lead.name else lead.phone
    what = LABELS.get(row.stage, row.stage) + (f", ₹{row.value_inr:,}" if row.value_inr is not None else "")
    verb = "Corrected a sales result" if row.corrects_id else "Recorded a sales result"
    return f"{verb} for {who}: {what} on {row.happened_on:%d/%m/%Y} (by {row.entered_by})"


# ------------------------------------------------------------------------------------------------ sheet import
TEMPLATE_CSV = ("phone,stage,date,value,lost reason,note,by\n"
                "9876543210,Quote sent,04/12/2026,45000,,500 stand-up pouches,Rahul\n"
                "9876543211,Lost,03/12/2026,,Price too high,,Rahul\n")


def _fingerprint(lead_id: int, clean: dict[str, Any], by: str | None) -> str:
    parts = [str(lead_id), clean["stage"], clean["happened_on"].isoformat(), str(clean["value_inr"] or ""),
             clean["lost_reason"] or "", clean["note"] or "", by or ""]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def read_sheet(raw: bytes) -> tuple[list[tuple[int, dict[str, Any]]], dict[str, str]]:
    text = decode(raw)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    headers = reader.fieldnames or []
    mapping = map_columns(headers, SHEET_COLUMNS)
    missing = [c for c in ("phone", "stage", "date") if c not in mapping]
    if missing:
        raise OutcomeError(f"the sheet needs the columns phone, stage and date (missing: {', '.join(missing)}; "
                           f"columns seen: {', '.join(h for h in headers if h) or 'none'})")
    rows: list[tuple[int, dict[str, Any]]] = []
    line = 1
    try:
        for line, row in enumerate(reader, start=2):
            if any(str(v or "").strip() for v in row.values()):
                rows.append((line, row))
    except csv.Error as e:
        raise OutcomeError(f"the file is malformed near row {line + 1}: {e}") from None
    if len(rows) > MAX_ROWS:
        raise OutcomeError(f"the sheet has {len(rows):,} rows: at most {MAX_ROWS:,} at a time")
    return rows, mapping


def plan(db: Session, raw: bytes, entered_by: str, *, today: date | None = None,
         allow_international: bool = False) -> dict[str, Any]:
    """What importing this sheet would add: every row as new, already imported, or an error (never a write). The
    importer's name is needed only to add rows that have no "by" of their own (commit)."""
    importer = clean_name(entered_by) if str(entered_by or "").strip() else None
    rows, mapping = read_sheet(raw)
    leads = {}
    phones = [normalize_phone(r.get(mapping["phone"]), allow_international=allow_international) for _, r in rows]
    wanted = {p for p in phones if p}
    if wanted:
        leads = {lead.phone: lead for lead in db.scalars(select(Lead).where(Lead.phone.in_(list(wanted)))).all()}
    keys_seen: set[str] = set()
    out_rows, adds = [], []
    for (line, row), phone in zip(rows, phones):
        cell = {k: (row.get(col) or "").strip() for k, col in mapping.items()}
        item: dict[str, Any] = {"line": line, "phone": cell.get("phone", ""), "stage": cell.get("stage", ""),
                                "date": cell.get("date", ""), "status": "new", "problems": [], "warnings": []}
        lead = leads.get(phone) if phone else None
        if lead is None:
            item["problems"].append("no lead has this phone number (an import never creates leads)" if phone
                                    else "phone number not understood")
        try:
            reason = _text(cell.get("lost_reason"), REASON_MAX)
            stage = parse_stage(cell.get("stage"))
            note = _text(cell.get("note"), NOTE_MAX)
            if reason and stage != "lost":  # a reason on another stage is kept, as part of the note
                note = _text(f"{note} (reason: {reason})" if note else f"Reason: {reason}", NOTE_MAX)
                item["warnings"].append("a lost reason on a stage other than Lost: kept in the note")
                reason = None
            by = clean_name(cell["by"]) if cell.get("by") else None
            clean = {"stage": stage, "happened_on": parse_day(cell.get("date"), today),
                     "value_inr": parse_value(cell.get("value")), "lost_reason": reason, "note": note,
                     "entered_by": by or importer, "corrects_id": None}
        except OutcomeError as e:
            item["problems"].append(str(e))
            clean, by = None, None
        if lead is not None and clean is not None:
            item.update(lead_id=lead.id, lead=lead.name or lead.phone, stage_label=LABELS[clean["stage"]],
                        happened_on=clean["happened_on"].isoformat(), value_inr=clean["value_inr"])
            sheet_name = cell.get("name")
            if sheet_name and lead.name and _key(sheet_name).split(" ")[0] != _key(lead.name).split(" ")[0]:
                item["warnings"].append(f"the sheet says '{sheet_name[:40]}', the lead is '{lead.name[:40]}'")
            key = _fingerprint(lead.id, clean, by)
            if key in keys_seen or db.scalar(select(Outcome.id).where(Outcome.import_key == key)) is not None:
                item["status"] = "already"
            else:
                keys_seen.add(key)
                adds.append((lead.id, clean, key))
        if item["problems"]:
            item["status"] = "error"
        out_rows.append(item)
    counts = {s: sum(1 for r in out_rows if r["status"] == s) for s in ("new", "already", "error")}
    return {"rows": out_rows, "counts": counts, "entered_by": importer, "_adds": adds}


def commit(db: Session, raw: bytes, entered_by: str, *, today: date | None = None,
           allow_international: bool = False) -> dict[str, Any]:
    """Adds every new row of the sheet in the caller's transaction, or none: a sheet with an error adds nothing."""
    result = plan(db, raw, entered_by, today=today, allow_international=allow_international)
    if any(clean["entered_by"] is None for _, clean, _ in result["_adds"]):
        raise OutcomeError("say who is importing the sheet (your name), or give the sheet a 'by' column")
    if result["counts"]["error"]:
        raise OutcomeError(f"{result['counts']['error']} row(s) have problems: nothing was added. Fix them and "
                           f"import the sheet again (rows already added are never added twice).")
    added = []
    for lead_id, clean, key in result.pop("_adds"):
        row = Outcome(lead_id=lead_id, source="import", import_key=key,
                      call_id=conversation_before(db, lead_id, clean["happened_on"]), **clean)
        db.add(row)
        added.append(row)
    db.flush()
    result["added"] = len(added)
    return result
