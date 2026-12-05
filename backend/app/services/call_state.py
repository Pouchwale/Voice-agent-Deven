"""One typed record of what a call knows (roadmap D1), built in SHADOW: it changes nothing the call does.

Today the call's knowledge is spread over many session attributes. This module reads them into one typed CallState:
- messages: every customer line (roadmap B1's lines, discarded ones too) with a stable id (its line number; across
  calls "<call uuid>:<n>"), its text, when it began, what happened to it, and what the readers made of it;
- facts: each topic the call has learnt (the call notes, plus what the plan settled from the order reader or by her
  asking often enough), with its status, value, the line it came from and its source;
- flags: "don't call", a deletion request, the language, the mood, and whether they are busy;
- her questions per topic, her last answer the customer cut off, and how many lines nobody answered.

The session builds it after every reply (`project`, read-only: it never changes the session and never raises into the
call) and compares its settled topics with the plan the call really used; a difference is recorded, never acted on.
The final state is written once when the call ends, to the additive table call_states (switch: CALL_STATE_V1). The
same line number is on the transcript rows (transcript_turns.line_n) and on every guard event ("line"), so the
transcript, the guard and the review all name the same message.

Roadmap D2 (one owner): `Owner` is now the ONE place the call keeps what it knows: the flags with the line and the
reason that set each one, the call notes, her cut answer and the readers' results. The session's old attribute names
(no_calls, notes, mood, ...) still work: they read and write the owner. Do-Not-Call has one decision for the lead
(`mark_do_not_call`), taken when the call ends and again when the analysis has read the whole call. What earlier calls
learnt (`earlier_facts`, from their saved states) reaches the call notes when "Remember earlier calls" is on, so the
plan never has her ask it again.
"""
from __future__ import annotations

import logging
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

log = logging.getLogger("call_state")

STATE_VERSION = "v1"
MAX_MESSAGES = 300  # a very long call keeps its first 300 lines here (the counts cover all of them)


@dataclass(frozen=True)
class Message:
    id: int                 # the customer's line number in this call (roadmap B1), stable for the whole call
    text: str
    at_ms: int | None       # when their speech began, ms into the call
    status: str             # what happened to it (B1's dispositions), "open" while the call still decides
    into: int | None = None  # a line joined into a later one: that line (one reply answered both)
    reading: dict[str, Any] = field(default_factory=dict)  # what the readers made of it (only what they said)


@dataclass(frozen=True)
class Fact:
    topic: str
    value: str          # in their words (the notes keep at most 8 words copied from the line), "" when none
    status: str         # told | unsure (asked, and they don't know) | settled (the plan settled it otherwise)
    line: int | None    # the message it came from (B1 line id), None when not known
    source: str         # call_notes | plan (the order reader, or settled because she asked often enough)


@dataclass(frozen=True)
class Flags:
    no_calls: bool
    deletion: bool
    language: str | None
    mood: str | None
    busy: bool


@dataclass(frozen=True)
class Why:
    """What set a flag to its value: the customer line it came from, how, and at which of their turns."""
    line: int | None
    source: str   # words (their words matched) | ai_reading (a reader read it) | asked | auto (language) | set (other code)
    turn: int


FLAGS = ("no_calls", "deletion", "language", "mood")


class Owner:
    """Roadmap D2: the one place a call keeps what it knows. The session's old attribute names delegate to it (session.py,
    `_owned`), so every reader and writer of a flag, the notes or a reading goes through here, and a flag remembers the
    line that set it."""

    def __init__(self, notes: Any = None) -> None:
        from .call_memory import EMPTY

        self.no_calls = False      # they said "don't call me": no call-back offers; the lead becomes Do-Not-Call
        self.deletion = False      # they asked us to delete their recording / number (a person decides)
        self.language: str | None = None   # "english" / "hindi" once the customer asks for one (or keeps speaking it)
        self.mood: str | None = None       # irritated / busy / friendly / brief, from their words
        self.why: dict[str, Why] = {}      # flag -> what set it to its present value
        self.notes = notes if notes is not None else EMPTY  # call_memory.Memory: what they told us on this call
        self.newer_notes: Any = None       # newer notes, not in use until the next reply
        self.cut_answer: str | None = None  # her last answer the customer cut off (until one plays out)
        self.meant: dict = {}              # what a line wants of the call (line_reader)
        self.ask_reads: dict = {}          # lines that ask for the rate, a date or a number (_check_asks)
        self.end_reads: dict = {}          # lines that may turn us down, as the AI read them (_check_refusal)
        self.order_reads: dict = {}        # lines whose number was read twice (_check_order)
        # roadmap C (switch MESSAGE_READING): each message's checked AI reading and where it differs from the word rules,
        # by message id: {"reading": MessageReading dict or None (no usable answer), "differs": {...}}
        self.readings: dict[int, dict] = {}

    def put(self, field_name: str, value: Any, *, line: int | None = None, turn: int = 0, source: str = "set") -> None:
        """Set one field; a flag that changes remembers why."""
        if field_name in FLAGS and getattr(self, field_name) != value:
            self.why[field_name] = Why(line, source, int(turn or 0))
        setattr(self, field_name, value)


def wants_no_calls(metrics: dict[str, Any] | None, analysis_says: bool = False) -> bool:
    """Roadmap D2: the ONE Do-Not-Call decision for a call. The call heard it (its flag: their words, or a reader that
    read it), or the analysis read it in the whole call. Either is enough: the team's rule (30 Nov) is that "don't call me"
    means we never call them again; a wrong mark is undone in the lead's form, a missed one calls them again."""
    return bool((metrics or {}).get("no_calls")) or bool(analysis_says)


def mark_do_not_call(db: Any, lead: Any, call: Any, *, by: str) -> bool:
    """The lead becomes Do-Not-Call, once, with the activity log saying why (by: "the call" | "the analysis"). Phone calls
    only: a browser rehearsal never changes a lead. One call marks a lead at most once: when a person has changed it
    back since, a later analysis of the same call leaves their choice alone. -> whether it was marked now."""
    if lead is None or getattr(call, "channel", None) != "phone" or lead.status == "dnc":
        return False
    from sqlalchemy import select

    from ..models import ActivityLog
    from . import audit

    marked = db.scalars(select(ActivityLog.details).where(
        ActivityLog.action == "lead.dnc", ActivityLog.target_type == "lead", ActivityLog.target_id == str(lead.id))).all()
    if any(isinstance(d, dict) and d.get("call_uuid") == call.uuid for d in marked):
        return False

    lead.status = "dnc"
    who = f"{lead.name} ({lead.phone})" if lead.name else lead.phone
    why = ((call.metrics or {}).get("flags_why") or {}).get("no_calls") if isinstance(call.metrics, dict) else None
    audit.record(db, area="leads", action="lead.dnc", actor="",
                 summary=f"Marked lead {who} Do-Not-Call: they asked not to be called on the call",
                 target_type="lead", target_id=lead.id,
                 details={"call_uuid": call.uuid, "decided_by": by, **({"heard": why} if why else {})})
    log.info("lead %s marked Do-Not-Call by %s: the customer asked not to be called (call %s)", lead.id, by, call.uuid)
    return True


def earlier_facts(db: Any, calls: list[Any]) -> tuple[Any, ...]:
    """What the customer told on earlier calls (`calls`: their conversations, newest first), from those calls' saved
    states: every "told" fact of their own call notes; the newest call wins a topic. -> call_memory.Earlier items."""
    from sqlalchemy import select

    from ..models import CallStateRecord
    from .call_memory import Earlier

    ids = [c.id for c in calls]
    if not ids:
        return ()
    records = {r.call_id: r for r in db.scalars(select(CallStateRecord).where(CallStateRecord.call_id.in_(ids))).all()}
    out: dict[str, Earlier] = {}
    for c in calls:
        record = records.get(c.id)
        facts = (record.data or {}).get("facts") if record is not None and isinstance(record.data, dict) else None
        for f in facts if isinstance(facts, list) else []:
            if (isinstance(f, dict) and f.get("status") == "told" and f.get("source") == "call_notes"
                    and isinstance(f.get("topic"), str) and f["topic"] not in out):
                out[f["topic"]] = Earlier(f["topic"], str(f.get("value") or ""), str(c.uuid),
                                          f.get("line") if isinstance(f.get("line"), int) else None)
    return tuple(out[t] for t in sorted(out))


@dataclass(frozen=True)
class CallState:
    version: str
    turn: int
    messages: tuple[Message, ...]
    facts: tuple[Fact, ...]
    plan_settled: tuple[str, ...]   # the topics the plan settled at the last turn (what the call really used)
    next_topic: str | None          # the topic she was to ask next
    flags: Flags
    questions: dict[str, int]       # her questions per topic so far
    cut_answer: str | None          # her last answer the customer cut off
    line_counts: dict[str, int]     # messages by status
    unanswered: int                 # messages nobody answered (status unanswered or no_final)
    why: dict[str, dict[str, Any]] = field(default_factory=dict)  # flag -> the line, source and turn that set it (D2)
    # roadmap E: every question of theirs and what became of it (question_ledger), and how many are in each status
    ledger: tuple[dict[str, Any], ...] = ()
    ledger_counts: dict[str, int] = field(default_factory=dict)
    # SUPER S1-1: the topics the plan settled only because she asked them often enough (nothing was learnt), and the
    # sales profile built from this state (sales_profile.build; measurement only)
    plan_capped: tuple[str, ...] = ()
    sales: dict[str, Any] = field(default_factory=dict)

    @property
    def settled(self) -> frozenset[str]:
        """The topics the state counts as settled: told (on this call or an earlier one), or settled by the plan."""
        return frozenset(f.topic for f in self.facts if f.status in ("told", "settled", "earlier"))

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["messages"] = out["messages"][:MAX_MESSAGES]
        return out


def _history_lines(session: Any) -> dict[int, int]:
    """The call notes number their lines by the customer's messages in the history (1 = the first); each such message
    answers one or more B1 lines. -> {notes line: B1 line id}, taken from the trace of every reply (its lines)."""
    out: dict[int, int] = {}
    k = 0
    for entry in getattr(session, "speech_trace", []) or []:
        lines = [n for n in entry.get("lines") or [] if isinstance(n, int)]
        if lines:
            k += 1
            out[k] = lines[-1]
    return out


def _reading(session: Any, text: str, n: int | None = None) -> dict[str, Any]:
    """What the readers made of one line (only what exists); with roadmap C, its whole message reading too."""
    reading: dict[str, Any] = {}
    whole = (getattr(getattr(session, "owned", None), "readings", None) or {}).get(n)
    if whole:
        reading["message"] = whole
    # line_reader keeps what a line wants by (the line, her line before it): the newest reading of this line
    meant = next((v for k, v in reversed(list((getattr(session, "meant", None) or {}).items()))
                  if k == text or (isinstance(k, tuple) and k and k[0] == text)), None)
    if meant:
        reading["wants"] = str(meant)[:80]
    asks = (getattr(session, "ask_reads", None) or {}).get(text)
    if asks:
        reading["asks"] = sorted(asks)
    ends = [v for (line, _), v in (getattr(session, "end_reads", None) or {}).items() if line == text]
    if ends:
        reading["turns_us_down"] = bool(ends[-1])
    return reading


def project(session: Any) -> CallState:
    """The call's state now, read from the session (never changes it)."""
    lines = list(getattr(session, "lines", []) or [])
    messages = tuple(
        Message(id=int(line.get("n") or 0), text=str(line.get("text") or ""), at_ms=line.get("at_ms"),
                status=str(line.get("what") or "open"), into=line.get("into"),
                reading=_reading(session, str(line.get("text") or ""), line.get("n")))
        for line in lines)
    notes = getattr(session, "notes", None)
    topics = dict(getattr(notes, "topics", {}) or {})
    to_line = _history_lines(session)
    facts = [Fact(topic=t, value=str(k.value or ""), status=str(k.status), line=to_line.get(int(k.line or 0)),
                  source="call_notes") for t, k in sorted(topics.items())]
    # told on an earlier call (D2; only with "Remember earlier calls" on): its line is a line of THAT call
    earlier = {e.topic: e for e in getattr(notes, "earlier", ()) or () if e.topic not in topics}
    from .call_memory import DAY_RELATIVE  # (a date from an earlier call is kept, but not as settled: she asks again)

    facts += [Fact(topic=e.topic, value=e.value, status="earlier_dated" if e.topic in DAY_RELATIVE else "earlier",
                   line=e.line, source=f"earlier_call:{e.call}") for e in earlier.values()]
    plan = getattr(session, "_plan", None)
    plan_settled = tuple(sorted((getattr(plan, "settled", None) or {}).keys()))
    for topic in plan_settled:
        if topic in earlier and topic not in DAY_RELATIVE:
            continue
        if topic not in topics or topics[topic].status != "told":
            shown = (getattr(plan, "settled", None) or {}).get(topic) or ""
            facts = [f for f in facts if f.topic != topic]
            facts.append(Fact(topic=topic, value=str(shown), status="settled", line=None, source="plan"))
    counts = Counter(m.status for m in messages)
    from .call_memory import topics_asked  # (her questions, by topic: the same reading the plan counts them with)

    from . import question_ledger

    try:
        ledger = question_ledger.of_session(session)
    except Exception:  # noqa: BLE001  (a reading: the rest of the state still stands)
        log.exception("question ledger failed")
        ledger = ()
    asked: Counter[str] = Counter()
    for m in getattr(session, "history", []) or []:
        if m.get("role") == "assistant":
            asked.update(topics_asked(str(m.get("content") or "")))
    state = CallState(
        version=STATE_VERSION, turn=int(getattr(session, "turns", 0) or 0), messages=messages,
        facts=tuple(sorted(facts, key=lambda f: f.topic)), plan_settled=plan_settled,
        next_topic=getattr(plan, "next", None),
        flags=Flags(no_calls=bool(getattr(session, "no_calls", False)),
                    deletion=bool(getattr(session, "deletion_request", False)),
                    language=getattr(session, "language_pref", None), mood=getattr(session, "mood", None),
                    busy=getattr(session, "mood", None) == "busy"),
        questions=dict(sorted(asked.items())), cut_answer=getattr(session, "cut_answer", None),
        line_counts=dict(counts), unanswered=counts.get("unanswered", 0) + counts.get("no_final", 0),
        why={name: asdict(w) for name, w in sorted((getattr(getattr(session, "owned", None), "why", None) or {}).items())},
        ledger=tuple(question_ledger.to_dicts(ledger)), ledger_counts=question_ledger.counts(ledger),
        plan_capped=tuple(sorted((getattr(plan, "capped", None) or {}).keys())))
    return with_sales(state)


def with_sales(state: CallState) -> CallState:
    """The state with its sales profile (SUPER S1-1). A failure leaves the profile empty, never the state."""
    from dataclasses import replace

    from . import sales_profile

    try:
        return replace(state, sales=sales_profile.build(state.to_dict()).to_dict())
    except Exception:  # noqa: BLE001  (measurement: the rest of the state still stands)
        log.exception("sales profile failed")
        return state


def difference(state: CallState) -> dict[str, list[str]] | None:
    """Where the state's settled topics differ from the plan the call used (None: they agree)."""
    plan = set(state.plan_settled)
    mine = set(state.settled)
    if plan == mine:
        return None
    return {"only_plan": sorted(plan - mine), "only_state": sorted(mine - plan)}


def save(call_id: int, state: CallState) -> None:
    """The final state, written once when the call ends (additive table call_states)."""
    from ..db import SessionLocal
    from ..models import CallStateRecord

    with SessionLocal() as db:
        db.add(CallStateRecord(call_id=call_id, version=state.version, data=state.to_dict()))
        db.commit()
