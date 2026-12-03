"""Which facts a change to a Knowledge base section would change (roadmap G1).

The review agent may only reword the Knowledge base. Until G1 only a section's length was checked, and the audit's
probe changed "1,000" to "300" and was accepted. A rewording keeps every number, unit, date and product, as often as
before, and every "not": "we make spout pouches" and "we don't make spout pouches" are different facts. Anything else
is a new fact, and facts are changed by a person on the Knowledge base page (with their name and CONFIRM).
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from ..knowledge import section_text

_DIGITS = re.compile(r"\d+(?:[.,]\d+)*")
# Latin and Devanagari words with their vowel signs; not the danda "।" (U+0964/5) or Devanagari digits (U+0966-0970)
_WORDS = re.compile(r"[a-zऀ-ॣॱ-ॿ]+")
_SYMBOLS = ("₹", "%", "/-")

NUMBER_WORDS = frozenset({
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "fifteen", "twenty", "thirty", "forty", "fifty", "hundred", "thousand", "lakh", "lakhs", "million", "crore",
    "half", "double", "dozen",
    "एक", "दो", "तीन", "चार", "पाँच", "पांच", "छह", "सात", "आठ", "नौ", "दस", "बीस", "पचास", "सौ", "हज़ार",
    "हजार", "लाख", "करोड़", "आधा", "डेढ़", "ढाई", "दोगुना", "दुगना",
})
UNIT_WORDS = frozenset({  # what a number counts ("15 days" and "15 weeks" are different facts)
    "day", "days", "week", "weeks", "month", "months", "year", "years", "hour", "hours", "minute", "minutes",
    "piece", "pieces", "pcs", "pc", "kg", "kgs", "g", "gm", "gms", "gram", "grams", "ml", "litre", "liter",
    "micron", "microns", "mm", "cm", "inch", "inches", "rs", "inr", "rupee", "rupees", "percent",
    "दिन", "हफ्ते", "हफ़्ते", "हफ्ता", "सप्ताह", "महीने", "महीना", "साल", "घंटे", "घंटा", "मिनट", "पीस",
    "किलो", "ग्राम", "रुपये", "रुपए", "रुपया", "प्रतिशत", "परसेंट",
})
DATE_WORDS = frozenset({  # ("may" is left out: far more often "we may" than the month)
    "january", "february", "march", "april", "june", "july", "august", "september", "october", "november",
    "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "today", "tomorrow", "weekend",
    "जनवरी", "फ़रवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर",
    "दिसंबर", "सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार", "आज", "कल", "परसों",
})
NEGATIONS = frozenset({"not", "no", "never", "dont", "doesnt", "cant", "cannot", "wont", "isnt", "arent", "without",
                       "नहीं", "ना", "न", "मत", "बिना"})
_PRODUCT_LINE = re.compile(r"(?im)^[ \t]*(?:#+[ \t]*)?product[ \t]*:[ \t]*(\S[^\n]*?)[ \t\r]*$")
_BULLET = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+(.+)$")


def _plain(text: str) -> str:
    """Lower case words and numbers with one space between them: apostrophes out ("don't" -> "dont"), hyphens and
    punctuation as spaces ("Stand-up pouch," -> "stand up pouch")."""
    low = str(text or "").lower().replace("’", "").replace("'", "")
    return " ".join(re.findall(r"[a-z0-9ऀ-ॣ०-९ॱ-ॿ]+", low))


def _facts(text: str) -> Counter:
    low = str(text or "").lower().replace("’", "").replace("'", "")
    out: Counter = Counter("#" + d.replace(",", "") for d in _DIGITS.findall(low))
    for word in _WORDS.findall(low):
        if word in NUMBER_WORDS:
            out["#" + word] += 1
        elif word in UNIT_WORDS:
            out["unit " + word] += 1
        elif word in DATE_WORDS:
            out["date " + word] += 1
        elif word in NEGATIONS:
            out["not " + word] += 1
    for symbol in _SYMBOLS:
        out["unit " + symbol] += low.count(symbol)
    return +out  # (drops the zero counts)


def product_terms(cfg: dict[str, Any]) -> set[str]:
    """The products the Knowledge base names: each "Product: ..." line of Product details, and the start of each item
    of the Products list ("- Stand-up pouch: ..." -> "stand up pouch")."""
    terms = {_plain(m.group(1)) for m in _PRODUCT_LINE.finditer(section_text(cfg, "kb_product_details"))}
    for line in section_text(cfg, "kb_products").splitlines():
        m = _BULLET.match(line)
        if m:
            head = re.split(r"[:(]| [-–—] ", m.group(1), maxsplit=1)[0]
            if 1 <= len(head.split()) <= 5:
                terms.add(_plain(head))
    return {t for t in terms if len(t) >= 3}


def _counted(counter: Counter) -> str:
    return ", ".join(f'"{key.split(" ", 1)[-1].lstrip("#")}"' + (f" x{n}" if n > 1 else "")
                     for key, n in sorted(counter.items()))


def fact_change(before: str, after: str, products: set[str] | frozenset[str] = frozenset()) -> str | None:
    """What fact the new text changes, in a few words, or None for a rewording (roadmap G1)."""
    old, new = _facts(before), _facts(after)
    if old != new:
        gone, added = old - new, new - old
        parts = ([f"takes out {_counted(gone)}"] if gone else []) + ([f"adds {_counted(added)}"] if added else [])
        return " and ".join(parts)
    plain_old, plain_new = f" {_plain(before)} ", f" {_plain(after)} "
    for term in sorted(products):
        a, b = plain_old.count(f" {term} "), plain_new.count(f" {term} ")
        if a != b:
            return f'it {"takes out" if b < a else "adds"} the product "{term}"'
    return None
