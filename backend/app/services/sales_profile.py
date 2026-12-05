"""What the call learnt for the sales team (SUPER S1-1): one typed sales profile per call, every value with its evidence.

Today the sales picture of a call exists only as the after-call AI's opinion (analysis.py: qualification answers, a
free-text next action, objection tags). Nothing ties it to the customer's own line, so a BDE can't check it, and a wrong
guess looks the same as a fact. This module builds the profile from what the call itself proved, from the saved call
state (call_state.CallState.to_dict()), so it can be rebuilt for any saved call:

- the topics the call settled (call notes, the plan, earlier calls), mapped to sales fields;
- numbers read by code, never by an AI: the quantity is the newest line order_size reads pieces in;
- a regular volume ("हर महीने 300 pouches लगते हैं": order_size.says_regular_volume);
- what a line wants of the call (line_reader, and roadmap C's reading when it ran): call back later, not interested;
- the customer's questions from the ledger (roadmap E): price, delivery, minimum and where to send a design are buying
  signals;
- the flags: Do-Not-Call.

Every slot says how it is known (told / unsure / settled / earlier / mentioned), the customer line it came from and their
words. A field nobody could fill is listed as missing, never guessed. Budget, the customer's role in the decision and
pushback such as price, MOQ or a supplier (SUPER S1-4) come only from roadmap C's checked reading, which is off until its
paid evaluation: until then they stay missing. The business stage comes from the call notes. The profile changes
nothing the call does: it is measurement, saved with the call state and read by the lead engine (S1-2).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

# field -> label, in the order a BDE reads them
FIELDS: dict[str, str] = {
    "product": "Product",
    "business_stage": "Business stage",
    "packaging_now": "Uses packaging now",
    "supplier": "Current supplier",
    "pouch_type": "Pouch type",
    "quantity": "Quantity (pieces)",
    "designs": "Designs / variants",
    "size": "Size",
    "extras": "Add-ons / finish",
    "regular_volume": "Regular volume",
    "need_by": "Needed by",
    "design_ready": "Design ready",
    "design_when": "Design ready by",
    "sample": "Sample kit",
    "callback": "Call back",
    "budget": "Budget",
    "decision_role": "Role in the decision",
}
# call_memory's topics -> sales fields (company is left out: a name is never kept, and it says nothing about the sale)
TOPIC_FIELD: dict[str, str] = {
    "product": "product", "situation": "business_stage", "packaging_now": "packaging_now", "supplier": "supplier",
    "type": "pouch_type", "pieces": "quantity", "designs": "designs", "size": "size", "extras": "extras",
    "date": "need_by", "design": "design_ready", "design_when": "design_when",
}
NEVER_SHOWN = frozenset({"supplier"})  # its name is never kept: the profile says only that they named one
# the ledger's question topics that show buying intent (question_ledger / pressing: rate, date, send)
SIGNAL_TOPICS = {"rate": "asked the price", "date": "asked the delivery time", "send": "asked where to send a design"}
# the after-call analysis's objection vocabulary (prompts.OBJECTION_TAGS): the same words, so the two can be compared
WANTS_OBJECTION = {"no": "not_interested", "later": "call_later"}
MAX_QUOTE = 120
ROLE_TEXT = {"decides": "they decide", "advises": "someone else decides"}  # (message_reading.ROLES)

_SAID = re.compile(r'they said "(.+)"')
_PLAN_PIECES = re.compile(r"(\d[\d,]*)(?:to(\d[\d,]*))?")


@dataclass(frozen=True)
class Slot:
    field: str
    value: str          # in their words or as code read it; "" when known but not shown (a name), or not known
    status: str         # told | unsure | settled | earlier | mentioned | corrected
    line: int | None    # the customer line (call_state message id) it came from, None when no single line proves it
    quote: str          # their words on that line ("" when no line)
    source: str         # call_notes | plan | earlier_call | order_size | line_reader | reading | ledger
    low: int | None = None   # a number read by code (quantity): low and high of what they said
    high: int | None = None


@dataclass(frozen=True)
class Note:
    """An objection or a buying signal, with the line that shows it."""
    kind: str
    line: int | None
    quote: str
    source: str


@dataclass(frozen=True)
class SalesProfile:
    slots: tuple[Slot, ...]
    objections: tuple[Note, ...]
    signals: tuple[Note, ...]
    do_not_call: bool
    missing: tuple[str, ...]          # fields with no value yet, in FIELDS order
    open_questions: tuple[dict[str, Any], ...] = field(default_factory=tuple)  # their questions still pending (ledger)

    def get(self, name: str) -> Slot | None:
        return next((s for s in self.slots if s.field == name), None)

    def known(self, name: str) -> bool:
        """The field has an answer: told, read by code, or carried from an earlier call. Not "unsure" (they don't know),
        not "corrected" (a later line of theirs corrected the line it came from)."""
        s = self.get(name)
        return s is not None and s.status in ("told", "settled", "earlier", "mentioned")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def _quote(text: str) -> str:
    text = _clean(text)
    return text if len(text) <= MAX_QUOTE else text[:MAX_QUOTE - 1].rstrip() + "…"


def _messages(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The customer's lines with words, in order (discarded noise has none worth reading)."""
    out = [m for m in state.get("messages") or () if isinstance(m, dict) and _clean(str(m.get("text") or ""))]
    return sorted(out, key=lambda m: int(m.get("id") or 0))


def _whole(message: dict[str, Any]) -> dict[str, Any]:
    """Roadmap C's checked reading of the line, {} when it has none."""
    entry = (message.get("reading") or {}).get("message")
    reading = entry.get("reading") if isinstance(entry, dict) else None
    return reading if isinstance(reading, dict) else {}


def _wants(message: dict[str, Any]) -> str:
    """What the line wants of the call: roadmap C's checked reading first, else the line reader's."""
    reading = message.get("reading") or {}
    whole = (reading.get("message") or {}).get("reading") if isinstance(reading.get("message"), dict) else None
    if isinstance(whole, dict) and whole.get("wants"):
        return str(whole["wants"])
    return str(reading.get("wants") or "")


def _text_of(messages: list[dict[str, Any]], line: int | None) -> str:
    for m in messages:
        if m.get("id") == line:
            return str(m.get("text") or "")
    return ""


def _fact_slots(state: dict[str, Any], messages: list[dict[str, Any]]) -> dict[str, Slot]:
    capped = set(state.get("plan_capped") or ())
    out: dict[str, Slot] = {}
    for f in state.get("facts") or ():
        if not isinstance(f, dict):
            continue
        name = TOPIC_FIELD.get(str(f.get("topic")))
        status = str(f.get("status") or "")
        if name is None or status == "earlier_dated":  # (an earlier call's date may be stale: she asks again)
            continue
        if f.get("topic") in capped and status == "settled":
            continue  # settled only because she asked it twice without an answer: nothing was learnt
        source = str(f.get("source") or "")
        line = f.get("line") if isinstance(f.get("line"), int) else None
        value = _clean(str(f.get("value") or ""))
        said = _SAID.fullmatch(value)
        if said:  # the plan shows their answer as 'they said "..."': that is their line, word for word
            value = said.group(1)
            if line is None:
                line = next((m.get("id") for m in reversed(messages) if _clean(str(m.get("text") or "")) == value), None)
            if line is not None and status == "settled":
                status = "told"
        if name in NEVER_SHOWN:  # a name is never kept: only whether they named one
            value = "named one (name not kept)" if value or status == "told" else "none named"
        out[name] = Slot(name, value, "earlier" if status == "earlier" else status, line,
                         _quote(_text_of(messages, line)) if not source.startswith("earlier_call") else "",
                         "earlier_call" if source.startswith("earlier_call") else source)
    return out


def _corrected(messages: list[dict[str, Any]]) -> set[int]:
    """The lines a later line corrects (roadmap C's reading: "corrects")."""
    out: set[int] = set()
    for m in messages:
        whole = ((m.get("reading") or {}).get("message") or {})
        reading = whole.get("reading") if isinstance(whole, dict) else None
        if isinstance(reading, dict) and isinstance(reading.get("corrects"), int):
            out.add(reading["corrects"])
    return out


def build(state: dict[str, Any]) -> SalesProfile:
    """The sales profile of a call, from its state (call_state.CallState.to_dict(), live or saved). Never raises on odd
    data: a part it can't read is left out."""
    from .call_memory import _KIT  # (the plan's own words for the sample kit: one list, not two)
    from .order_size import pieces_said, says_regular_volume

    messages = _messages(state)
    slots = _fact_slots(state, messages)
    corrected = _corrected(messages)

    # numbers stay with code: the newest line order_size reads pieces in (newest wins, so a correction replaces it)
    for m in reversed(messages):
        got = pieces_said(str(m.get("text") or ""))
        if got is not None:
            value = f"{got.low:,}" if got.low == got.high else f"{got.low:,}-{got.high:,}"
            slots["quantity"] = Slot("quantity", value, "told", m.get("id"), _quote(m["text"]), "order_size",
                                     got.low, got.high)
            break
    qty = slots.get("quantity")
    if qty is not None and qty.source != "order_size":
        got = _PLAN_PIECES.fullmatch(qty.value.replace(" ", ""))
        if got:  # the plan's own reading ("2,000" / "2,000 to 3,000"): order_so_far read it with her question before it
            low, high = (int(g.replace(",", "")) for g in (got.group(1), got.group(2) or got.group(1)))
            slots["quantity"] = Slot("quantity", qty.value, qty.status, qty.line, qty.quote, qty.source, low, high)
        elif not re.search(r"\d", qty.value):  # her question was answered without a number ("डाल के आऊंगा..."):
            slots["quantity"] = Slot("quantity", "", "unsure", qty.line, qty.quote, qty.source)  # not a quantity
    for m in reversed(messages):
        if says_regular_volume(str(m.get("text") or "")):
            slots["regular_volume"] = Slot("regular_volume", "they buy regularly", "told", m.get("id"),
                                           _quote(m["text"]), "order_size")
            break

    objections: list[Note] = []
    signals: list[Note] = []
    for m in messages:
        wants = _wants(m)
        line, quote = m.get("id"), _quote(str(m.get("text") or ""))
        source = "reading" if ((m.get("reading") or {}).get("message")) else "line_reader"
        if wants in WANTS_OBJECTION:
            objections.append(Note(WANTS_OBJECTION[wants], line, quote, source))
        if wants == "later":
            slots["callback"] = Slot("callback", "asked to be called later", "told", line, quote, source)
        whole = _whole(m)  # SUPER S1-4: the reading's pushback, budget and role, each with their words (checked)
        for o in whole.get("objections") or ():
            if isinstance(o, dict) and o.get("kind") and all(x.kind != o["kind"] for x in objections):
                objections.append(Note(str(o["kind"]), line, _quote(str(o.get("quote") or "")), "reading"))
        if whole.get("budget_words"):
            slots["budget"] = Slot("budget", _quote(str(whole["budget_words"])), "told", line, quote, "reading")
        if whole.get("role") in ROLE_TEXT:
            slots["decision_role"] = Slot("decision_role", ROLE_TEXT[whole["role"]], "told", line,
                                          _quote(str(whole.get("role_words") or "")) or quote, "reading")
        if _KIT.search(str(m.get("text") or "")) and wants not in ("no", "no_calls"):
            slots.setdefault("sample", Slot("sample", "talked about the sample kit", "mentioned", line, quote, "words"))

    flags = state.get("flags") or {}
    do_not_call = bool(flags.get("no_calls")) if isinstance(flags, dict) else False
    if do_not_call:
        why = ((state.get("why") or {}).get("no_calls") or {})
        line = why.get("line") if isinstance(why, dict) else None
        objections.append(Note("do_not_call", line, _quote(_text_of(messages, line)), "flag"))

    open_questions: list[dict[str, Any]] = []
    seen_signals: set[str] = set()
    for q in state.get("ledger") or ():
        if not isinstance(q, dict):
            continue
        kind = SIGNAL_TOPICS.get(str(q.get("topic") or ""))
        if kind and kind not in seen_signals:
            seen_signals.add(kind)
            signals.append(Note(kind, q.get("id"), _quote(str(q.get("text") or "")), "ledger"))
        if q.get("status") == "pending":
            open_questions.append({"line": q.get("id"), "text": _quote(str(q.get("text") or "")),
                                   "topic": q.get("topic") or "", "kind": q.get("kind") or ""})
    for name, label in (("quantity", "gave a quantity"), ("regular_volume", "buys regularly"),
                        ("need_by", "has a date"), ("sample", "talked about the sample kit")):
        s = slots.get(name)
        if s is not None and s.status in ("told", "mentioned"):
            signals.append(Note(label, s.line, s.quote, s.source))
    design = slots.get("design_ready")
    if design is not None and design.status == "told" and design.value.lower() in ("ready", "yes", "हाँ", "है"):
        signals.append(Note("design is ready", design.line, design.quote, design.source))

    ordered = []
    for name in FIELDS:
        s = slots.get(name)
        if s is None:
            continue
        if s.line is not None and s.line in corrected:
            s = Slot(s.field, s.value, "corrected", s.line, s.quote, s.source, s.low, s.high)
        ordered.append(s)
    known = {s.field for s in ordered if s.status not in ("unsure", "corrected")}
    return SalesProfile(slots=tuple(ordered), objections=tuple(objections), signals=tuple(signals),
                        do_not_call=do_not_call, missing=tuple(n for n in FIELDS if n not in known),
                        open_questions=tuple(open_questions))


def summary(profile: SalesProfile) -> dict[str, Any]:
    """The few numbers a call's metrics keep (the full profile is in the saved call state)."""
    return summary_of(profile.to_dict())


def summary_of(profile: dict[str, Any]) -> dict[str, Any]:
    """summary() of a profile in its saved form (SalesProfile.to_dict())."""
    filled = {str(x.get("field")) for x in profile.get("slots") or ()
              if isinstance(x, dict) and x.get("status") not in ("unsure", "corrected")}
    return {"filled": len(filled & set(FIELDS)), "of": len(FIELDS),
            "objections": sorted({str(o.get("kind")) for o in profile.get("objections") or () if isinstance(o, dict)}),
            "signals": len(profile.get("signals") or ()), "open_questions": len(profile.get("open_questions") or ())}


def fields_of(profiles: Iterable[SalesProfile]) -> dict[str, int]:
    """How many profiles have each field (for the replay report)."""
    out = {name: 0 for name in FIELDS}
    for p in profiles:
        for s in p.slots:
            if s.status not in ("unsure", "corrected"):
                out[s.field] += 1
    return out
