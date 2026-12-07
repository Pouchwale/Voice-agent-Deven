"""What a returning customer takes back of an earlier call ("Remember earlier calls", roadmap D2).

An earlier call's facts settle her questions on this call (call_state.earlier_facts -> call_memory.plan). The plan
already lets this call win wherever its own readers understand the new value (a new quantity, a new pouch type, "अब हम
chips बेचते हैं"). It did not notice a customer who only takes the earlier value back: after "standup pouch नहीं चाहिए इस
बार" or "namkeen नहीं, इस बार मसाले के लिए" her notes still said "from an earlier call: ..., settled, never ask for it
again" (found 7 Dec 2026 by tests/test_returning_customer.py).

Two narrow readings, both about the earlier VALUE itself (no list of ways to say "I changed my mind"):
- the pouch type: order_size.types_refused, the reader the call already uses for a type they turn down;
- the product: the earlier product's own words with a no right beside them, in a short clause of its own.
Everything else (a new company name, a size or a quantity taken back without a new one) is left to this call's own
notes, which replace an earlier fact as soon as they have the new one. Whether a line corrects an earlier one is what
the message reading (roadmap C, off until it is measured) is for; this is the safety net until then.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

from .order_size import types_named, types_refused

VALUE_TOPICS = frozenset({"product"})  # topics whose earlier value is a name they can say "no" to
MAX_CLAUSE_WORDS = 6                   # "namkeen वाला नहीं चाहिए अब"; a long sentence that holds both words proves nothing
_NO_AFTER = frozenset({"नहीं", "नही", "मत", "ना", "nahi", "nahin"})  # Hindi: the no follows what it is about
_NO_BEFORE = frozenset({"not", "no"})                                # English: it comes first
_JOINS = frozenset({"वाला", "वाले", "वाली", "wala", "wale", "wali"})
_CLAUSE = re.compile(r"[,;:।.!?\n]|\s(?:और|लेकिन|मगर|पर|but|and)\s")
# Devanagari letters and digits by number (U+0900-0963, 0966-096F, 0971-097F): never the full stop "।" (U+0964)
_WORD = re.compile(f"[a-z0-9]+|[{chr(0x900)}-{chr(0x963)}{chr(0x966)}-{chr(0x96F)}{chr(0x971)}-{chr(0x97F)}]+")


def _words(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFC", str(text or "")).lower())


def _takes_back(said: str, value: str) -> bool:
    """`said` says the earlier value with a no right beside it, in a short clause of its own: "namkeen नहीं", "namkeen
    वाला नहीं चाहिए अब", "not namkeen this time". Not "namkeen का rate नहीं बताया" (the no is about the rate), "नहीं,
    namkeen ही चाहिए" (the no is another clause) or a long sentence that happens to hold both."""
    mine = {w for w in _words(value) if len(w) >= 3}
    if not mine:
        return False
    for clause in _CLAUSE.split(unicodedata.normalize("NFC", str(said or ""))):
        tokens = _words(clause)
        if not tokens or len(tokens) > MAX_CLAUSE_WORDS:
            continue
        for i, token in enumerate(tokens):
            if token not in mine:
                continue
            if i and tokens[i - 1] in _NO_BEFORE:
                return True
            rest = tokens[i + 1:]
            while rest and (rest[0] in mine or rest[0] in _JOINS):  # "dry fruits", "namkeen वाला"
                rest = rest[1:]
            if rest and rest[0] in _NO_AFTER:
                return True
    return False


def taken_back(theirs: Iterable[str], earlier: Iterable[Any]) -> tuple[frozenset[str], frozenset[str]]:
    """(every topic of an earlier call that this call's customer has taken back, the ones their newest line took back).
    `theirs`: the customer's lines of this call, oldest first; `earlier`: call_memory.Earlier items."""
    lines = list(theirs)
    gone: set[str] = set()
    now: set[str] = set()
    for e in earlier:
        for n, said in enumerate(lines, 1):
            if e.topic == "type":
                hit = bool(types_named(e.value) & types_refused(said))
            else:
                hit = e.topic in VALUE_TOPICS and _takes_back(said, e.value)
            if hit:
                gone.add(e.topic)
                if n == len(lines):
                    now.add(e.topic)
    return frozenset(gone), frozenset(now)
