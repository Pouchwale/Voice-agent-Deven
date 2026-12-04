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
transcript, the guard and the review all name the same message. Moving decisions onto it is D2, one field at a time.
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

    @property
    def settled(self) -> frozenset[str]:
        """The topics the state counts as settled: told, or settled by the plan."""
        return frozenset(f.topic for f in self.facts if f.status in ("told", "settled"))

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


def _reading(session: Any, text: str) -> dict[str, Any]:
    """What the readers made of one line (only what exists)."""
    reading: dict[str, Any] = {}
    meant = (getattr(session, "meant", None) or {}).get(text)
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
                reading=_reading(session, str(line.get("text") or "")))
        for line in lines)
    notes = getattr(session, "notes", None)
    topics = dict(getattr(notes, "topics", {}) or {})
    to_line = _history_lines(session)
    facts = [Fact(topic=t, value=str(k.value or ""), status=str(k.status), line=to_line.get(int(k.line or 0)),
                  source="call_notes") for t, k in sorted(topics.items())]
    plan = getattr(session, "_plan", None)
    plan_settled = tuple(sorted((getattr(plan, "settled", None) or {}).keys()))
    for topic in plan_settled:
        if topic not in topics or topics[topic].status != "told":
            shown = (getattr(plan, "settled", None) or {}).get(topic) or ""
            facts = [f for f in facts if f.topic != topic]
            facts.append(Fact(topic=topic, value=str(shown), status="settled", line=None, source="plan"))
    counts = Counter(m.status for m in messages)
    from .call_memory import topics_asked  # (her questions, by topic: the same reading the plan counts them with)

    asked: Counter[str] = Counter()
    for m in getattr(session, "history", []) or []:
        if m.get("role") == "assistant":
            asked.update(topics_asked(str(m.get("content") or "")))
    return CallState(
        version=STATE_VERSION, turn=int(getattr(session, "turns", 0) or 0), messages=messages,
        facts=tuple(sorted(facts, key=lambda f: f.topic)), plan_settled=plan_settled,
        next_topic=getattr(plan, "next", None),
        flags=Flags(no_calls=bool(getattr(session, "no_calls", False)),
                    deletion=bool(getattr(session, "deletion_request", False)),
                    language=getattr(session, "language_pref", None), mood=getattr(session, "mood", None),
                    busy=getattr(session, "mood", None) == "busy"),
        questions=dict(sorted(asked.items())), cut_answer=getattr(session, "cut_answer", None),
        line_counts=dict(counts), unanswered=counts.get("unanswered", 0) + counts.get("no_final", 0))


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
