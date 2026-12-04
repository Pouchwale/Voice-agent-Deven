"""Roadmap E: every customer question is an entry that stays open until it is answered, handed over, clarified or
superseded (built in SHADOW first: it is recorded and saved, and changes what she says only with LEDGER_POLICY on).

Before: customer questions were never recorded and "answered" was assumed. Only the after-call review noticed an ignored
question (20 "ignored question" findings in 50 reviewed calls); a correction ("नहीं, मैं spices के लिए नहीं पूछ रहा") was
linked to nothing, and repeated asks were counted only for the rate, the date and where to send.

The ledger is a pure reading of what the call already records (roadmap B1/D1): every customer line with what happened to
it, and every reply with the lines it answered, whether it was cut off and what she said. So it can be rebuilt for any
turn, and for old calls from their transcript.

- A question: a line that asks us for something (session.asks_for_info), or plainly asks for what only our expert can
  give (pressing.asked_for: the rate, the date, where to send). Its kind: "expert" (the rate, the date, where to send),
  "about_us" (who we are, where we are), "clarify" (what she meant) or "own" (she answers it herself).
- Status: pending until a reply to its line plays out. Then "handed_over" when that reply passes it to our expert or
  team, "clarified" for a clarify question, else "answered". The code can't judge yet whether the reply really answered
  it (roadmap C's reading will), so `judged` says "code: reply heard"; a reply that also asked one of her list questions
  is marked (her_question), the pattern the review found.
- A question whose line was lost (noise, near-silence, no transcript) or whose reply was cut off stays pending.
- Asked again (the same expert topic, or the same words): the entry's ask count goes up and it is open again.
- "I asked you something" reopens the newest answered question; a correction ("नहीं, मैं X के लिए नहीं पूछ रहा", "I meant")
  supersedes the newest question and the new line takes its place (corrects = the old one's id).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Iterable

LEDGER_VERSION = "v1"
KINDS = ("own", "expert", "about_us", "clarify")
STATUSES = ("pending", "answered", "handed_over", "clarified", "superseded")
LOST = frozenset({"near_silent", "no_voice", "false_start", "empty", "no_final", "unanswered", "after_end", "over_greeting"})
MAX_KEPT = 100


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


# "मतलब?", "क्या मतलब है", "design library मतलब?", "what do you mean": what she meant, not a new subject. Not "मतलब" as a
# filler in the middle of a question of their own ("material कौन सा use करते हैं आप in मतलब cord से ...", call 101)
_CLARIFY = _rx(r"(?:^|\s)(?:क्या\s+)?(?:मतलब|matlab)\s*(?:क्या\s+(?:है|हुआ)\s*)?[?？।.]*\s*$|क्या\s+मतलब|"
               r"what\s+do\s+you\s+mean|what\s+does\s+(?:that|it)\s+mean|explain|समझाइए|समझा\s+(?:दीजिए|दो)")
# "नहीं, मैं spices के लिए नहीं पूछ रहा", "मेरा मतलब ...", "I meant ...", "मैं ये नहीं पूछ रहा": the newest question was taken wrongly
_CORRECTS = _rx(r"(?:नहीं|नही|no)\W+(?:\S+\s+){0,6}?(?:नहीं|नही)\s+पूछ\s*(?:रहा|रही|रहे)|मेरा\s+(?:मतलब|सवाल)\s+(?:था|है|ये|यह)|"
                r"\bi\s+(?:mean|meant)\b|that'?s\s+not\s+what\s+i\s+(?:asked|meant)|ये\s+नहीं\s+पूछा|यह\s+नहीं\s+पूछा")
# "मैंने आपसे 1 सवाल किया, मैं उसके जवाब की प्रतीक्षा कर रहा हूँ", "answer my question": an answered one wasn't
_STILL_WAITING = _rx(r"(?:सवाल|question|पूछा).{0,40}(?:जवाब|answer|प्रतीक्षा|wait)|जवाब\s+(?:नहीं\s+(?:दिया|मिला)|दीजिए|दो)|"
                     r"answer\s+(?:my|the)\s+question|आपने\s+(?:बताया|जवाब)\s+(?:ही\s+)?नहीं")


@dataclass(frozen=True)
class Question:
    id: int                      # the customer line it was asked in (roadmap B1/D1 message id)
    text: str
    topic: str                   # rate | date | send (expert), about_us, or "" (her own: no fixed subject)
    kind: str                    # own | expert | about_us | clarify
    status: str                  # pending | answered | handed_over | clarified | superseded
    asks: int = 1                # how often they asked it
    answered_by: int | None = None  # the reply (its turn) that settled it
    judged: str = ""             # what settled it: "code: reply heard" (C's reading will judge it later)
    her_question: bool = False   # the reply that settled it also asked one of her list questions
    lost: str = ""               # why it is still open: the line's outcome (noise, no transcript...) or "cut" (reply cut off)
    corrects: int | None = None  # the question this one corrects (superseded by it)
    asked_again: tuple[int, ...] = field(default_factory=tuple)  # the later lines that asked it again
    read_by: str = "rules"       # what found it: "rules" (the word patterns) or "reading" (roadmap C's AI reading)


@dataclass(frozen=True)
class Reply:
    turn: int
    lines: tuple[int, ...]  # the customer lines it answered (the last one; the others were joined into it)
    cut: bool               # the customer cut it off
    said: str               # what she said (heard, if cut)


def kind_of(text: str) -> tuple[str, str] | None:
    """(topic, kind) when a line of theirs asks us something, else None."""
    from .pressing import asked_for
    from .session import asks_about_us, asks_for_info, asks_who_we_are

    expert = sorted(asked_for(text))
    if expert:
        return expert[0], "expert"
    if not asks_for_info(text):
        return None
    if asks_who_we_are(text) or asks_about_us(text):
        return "about_us", "about_us"
    if _CLARIFY.search(text):
        return "", "clarify"
    return "", "own"


EXPERT_TOPICS = ("rate", "date", "send")  # the expert topics the word rules know (pressing); the reading may name others


def from_reading(reading: dict[str, Any]) -> tuple[str, str] | None:
    """(topic, kind) from a message's checked AI reading (roadmap C), else None: it asks nothing."""
    questions = [q for q in reading.get("questions") or [] if isinstance(q, dict)]
    for q in questions:
        if q.get("topic") in EXPERT_TOPICS:
            return q["topic"], "expert"
    if questions:
        q = questions[0]
        kind = q.get("kind") if q.get("kind") in KINDS else "own"
        return ("about_us" if kind == "about_us" else str(q.get("topic") or "") if kind == "expert" else ""), kind
    return ("", "own") if "ask" in (reading.get("intents") or ()) else None


def _same(a: str, b: str) -> bool:
    words = lambda s: re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFC", s).lower()).split()  # noqa: E731
    return words(a) == words(b) and bool(words(a))


def _settled_by(q: Question, reply: Reply) -> Question:
    from .call_memory import topics_asked
    from .pressing import passes_on

    sentences = [s for s in re.split(r"(?<=[।.!?？])\s+", reply.said) if s.strip()]
    handed = q.kind == "expert" and any(passes_on(s) for s in sentences)
    status = "handed_over" if handed else "clarified" if q.kind == "clarify" else "answered"
    return replace(q, status=status, answered_by=reply.turn, judged="code: reply heard", lost="",
                   her_question=bool(topics_asked(reply.said)))


def build(lines: Iterable[dict[str, Any]], replies: Iterable[Reply],
          readings: dict[int, dict[str, Any]] | None = None) -> tuple[Question, ...]:
    """The ledger after these lines (B1's: n, text, what, into) and replies, in the order they happened. `readings`:
    message id -> its checked AI reading (roadmap C); where a message has one, it decides whether the message asks,
    what, and which question a correction corrects, instead of the word patterns."""
    lines = sorted((dict(line) for line in lines if isinstance(line.get("n"), int)), key=lambda line: line["n"])
    by_line: dict[int, Reply] = {}
    for reply in replies:
        for n in reply.lines:
            by_line[n] = reply  # (a line answered again later keeps the newest reply)
    into = {line["n"]: line.get("into") for line in lines}
    book: dict[int, Question] = {}
    for line in lines:
        n, text, what = line["n"], str(line.get("text") or ""), line.get("what")
        reading = ((readings or {}).get(n) or {}).get("reading")
        by = "reading" if reading else "rules"
        open_ones = [q for q in book.values() if q.status != "superseded"]
        newest = max(open_ones, key=_last_asked) if open_ones else None  # (the one they asked most recently)
        corrected = newest
        if reading:  # the reading names the message it corrects: the question asked in (or again in) that message
            named = reading.get("corrects")
            corrected = next((q for q in open_ones if named in (q.id, *q.asked_again)), newest)
        if corrected is not None and text and (
                ("correction" in (reading.get("intents") or ())) if reading else bool(_CORRECTS.search(text))):
            book[corrected.id] = replace(corrected, status="superseded")
            found = (from_reading(reading) if reading else kind_of(text))
            topic, kind = found if found is not None else (corrected.topic, corrected.kind)
            book[n] = Question(n, text, topic, kind, "pending", corrects=corrected.id, read_by=by)
        elif text and _STILL_WAITING.search(text) and any(q.status == "answered" for q in open_ones):
            last = max((q for q in open_ones if q.status == "answered"), key=_last_asked)
            book[last.id] = replace(last, status="pending", asks=last.asks + 1, answered_by=None, judged="",
                                    asked_again=(*last.asked_again, n))
            continue  # (this line is their complaint about it, not a question of its own)
        else:
            found = (from_reading(reading) if reading else kind_of(text)) if text else None
            if found is None:
                continue
            topic, kind = found
            again = next((q for q in reversed(open_ones) if (topic and q.topic == topic)
                          or (not topic and _same(q.text, text))), None)
            if again is not None:  # asked again: open again with one more ask; the reply to THIS line settles it
                reopened = replace(again, status="pending", asks=again.asks + 1, answered_by=None, judged="", lost="",
                                   asked_again=(*again.asked_again, n))
                book[again.id] = _apply(reopened, n, what, into, by_line)
                continue
            book[n] = Question(n, text, topic, kind, "pending", read_by=by)
        if n in book:
            book[n] = _apply(book[n], n, what, into, by_line)
    return tuple(sorted(book.values(), key=lambda q: q.id))


def _last_asked(q: Question) -> int:
    return max((q.id, *q.asked_again))


def _apply(q: Question, n: int, what: Any, into: dict[int, Any], by_line: dict[int, Reply]) -> Question:
    """What became of the line `n` that asked (or asked again) question q."""
    target = n
    while into.get(target):  # a line joined into a later one: that line's reply answered both
        target = into[target]
    reply = by_line.get(target)
    if what in LOST and reply is None:
        return replace(q, lost=str(what))
    if reply is None:
        return q
    if reply.cut:
        return replace(q, status="pending", lost="cut")
    return _settled_by(q, reply)


def replies_of(session: Any) -> list[Reply]:
    """The replies of a live call, from its speech trace (roadmap B1)."""
    out = []
    for entry in getattr(session, "speech_trace", []) or []:
        lines = tuple(n for n in entry.get("lines") or [] if isinstance(n, int))
        if lines:
            out.append(Reply(int(entry.get("turn") or 0), lines, bool(entry.get("cut") or entry.get("cut_playing")),
                             str(entry.get("said") or "")))
    return out


def of_session(session: Any) -> tuple[Question, ...]:
    readings = getattr(getattr(session, "owned", None), "readings", None) or {}
    return build(getattr(session, "lines", []) or [], replies_of(session), readings)


def counts(ledger: Iterable[Question]) -> dict[str, int]:
    out = {s: 0 for s in STATUSES}
    for q in ledger:
        out[q.status] += 1
    return out


def oldest_pending(ledger: Iterable[Question], before: int | None = None) -> Question | None:
    """The question she should answer first: the oldest one still open (not the line being answered now)."""
    waiting = [q for q in ledger if q.status == "pending" and (before is None or q.id < before)]
    return min(waiting, key=lambda q: q.id) if waiting else None


def to_dicts(ledger: Iterable[Question]) -> list[dict[str, Any]]:
    return [asdict(q) for q in list(ledger)[:MAX_KEPT]]
