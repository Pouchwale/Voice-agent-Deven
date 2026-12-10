"""Numbers the way people say them on an Indian phone call (audio only; transcripts keep the digits).

Read as digits, "10,000 pouches", "2 मिनट" or "3:30 बजे" sound machine-made in a Hindi sentence. Here they
become "दस हज़ार pouches", "दो मिनट", "साढ़े तीन बजे". Long digit strings (phone numbers, GST, order ids) are
never read out at all: the agent says "इसी number पर" instead (see prompts.py and session.py).
"""
from __future__ import annotations

import re

_UNITS = (
    "शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस "
    "इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस "
    "सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास "
    "इक्यावन बावन तिरेपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरेसठ चौंसठ पैंसठ छियासठ सड़सठ "
    "अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी "
    "बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे "
    "सत्तानवे अट्ठानवे निन्यानवे"
).split()
assert len(_UNITS) == 100

LONG_DIGITS = re.compile(r"\+?\d(?:[\s-]?\d){7,}")  # 8+ digits: a phone number, GST, an order id


def hindi_number(n: int) -> str:
    """0 .. 99,99,99,99,999 in Hindi words, Indian grouping (हज़ार, लाख, करोड़)."""
    if n < 100:
        return _UNITS[n]
    parts = []
    for size, name in ((10_000_000, "करोड़"), (100_000, "लाख"), (1000, "हज़ार"), (100, "सौ")):
        if n >= size:
            parts.append(f"{hindi_number(n // size)} {name}")
            n %= size
    if n:
        parts.append(_UNITS[n])
    return " ".join(parts)


def _clock(h: int, m: int) -> str:
    """3:30 -> "साढ़े तीन", 1:30 -> "डेढ़", 2:30 -> "ढाई", 4:15 -> "सवा चार", 4:45 -> "पौने पाँच"."""
    h12 = h % 12 or 12
    if m == 0:
        return hindi_number(h12)
    if m == 30:
        return {1: "डेढ़", 2: "ढाई"}.get(h12, f"साढ़े {hindi_number(h12)}")
    if m == 15:
        return f"सवा {hindi_number(h12)}"
    if m == 45:
        return f"पौने {hindi_number(h12 % 12 + 1)}"
    return f"{hindi_number(h12)} बजकर {hindi_number(m)} मिनट"


def digits_spoken(digits: str, english: bool = False) -> str:
    """A code said digit by digit, the way people read out a PIN code: "384002" -> "तीन आठ चार शून्य शून्य दो" (English:
    "three eight four zero zero two"). Read as one number it would be "तीन लाख चौरासी हज़ार दो"."""
    words = _EN_UNITS if english else _UNITS
    return " ".join(words[int(d)] for d in digits if d.isdigit())


_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
# A PIN code written in digits after its name ("PIN code 384002", "पिन कोड: 384 002"): digit by digit, never as a number.
_PIN = re.compile(r"(?<![\w])((?:pin|पिन)[ \t]*(?:-?[ \t]*code|कोड)?[ \t]*(?:number|नंबर|no\.?)?[ \t]*(?:है|is|:|-|–)?[ \t]*)"
                  r"([1-9](?:[ \t]?\d){5})(?![\d])", re.IGNORECASE)
_DIMENSION = re.compile(r"(?<![\d.])(\d+)\s*[x×X]\s*(\d+)(?![\d.])")
_DECIMAL = re.compile(r"(?<![\d.])(\d+)\.(\d+)(?![\d.])")
_PERCENT = re.compile(r"(?<![\d.])(\d+)\s*%")
_PLAIN = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{2,3})+(?![\w,])|(?<![\w.])\d+(?!\w|\.\d)")  # (also at the end: "1000.")
_DIGITS_IN_WORD = re.compile(r"(?<=\d)-(?=[^\W\d_])|(?<=[^\W\d_])-(?=\d)")  # "3-side" -> "3 side"


def _n(s: str) -> str:
    value = int(s.replace(",", ""))
    return hindi_number(value) if value < 10**11 else s


def _decimal(m: re.Match) -> str:
    """1.5 -> डेढ़, 2.5 -> ढाई, 4.5 -> साढ़े चार (as people say it); other decimals digit by digit."""
    whole, frac = m.group(1), m.group(2)
    if frac == "5" and int(whole) < 10**11:
        return {"1": "डेढ़", "2": "ढाई"}.get(whole, f"साढ़े {_n(whole)}")
    return f"{_n(whole)} point {' '.join(_UNITS[int(d)] for d in frac)}"


# ---------------------------------------------------------------- reading a spoken quantity ("दो सौ", "साढ़े सात सौ")
_WORD_VALUE: dict[str, int] = {w: i for i, w in enumerate(_UNITS)}
_WORD_VALUE.update({"पांच": 5, "छः": 6, "छे": 6, "पन्द्रह": 15, "अठ्ठाईस": 28, "अडतीस": 38, "अडतालीस": 48, "सडसठ": 67,
                    "अडसठ": 68, "उनासी": 79, "इक्यानबे": 91, "बानबे": 92, "तिरानबे": 93, "चौरानबे": 94, "पचानबे": 95,
                    "पंचानवे": 95, "छियानबे": 96, "सत्तानबे": 97, "अट्ठानबे": 98, "निन्यानबे": 99, "निन्यान्वे": 99})
_EN_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
             "seventeen eighteen nineteen").split()
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_WORD_VALUE.update({w: i for i, w in enumerate(_EN_UNITS)})
_WORD_VALUE.update(_EN_TENS)
_MULTIPLIER = {"सौ": 100, "hundred": 100, "हज़ार": 1000, "हजार": 1000, "thousand": 1000, "लाख": 100_000,
               "lakh": 100_000, "lakhs": 100_000}
_FRACTION = {"डेढ़": 1.5, "डेढ": 1.5, "ढाई": 2.5, "आधा": 0.5, "आधे": 0.5, "half": 0.5}
_PLUS_HALF, _PLUS_QUARTER, _MINUS_QUARTER = {"साढ़े", "साढे"}, {"सवा"}, {"पौने"}


def spoken_values(words: list[str]) -> list[float] | None:
    """The numbers in a run of number words / digits, as people say quantities on a call. One number: "दो सौ" 200,
    "साढ़े सात सौ" 750, "डेढ़ हज़ार" 1500, "बारह सौ" 1200, "1,200", "2k". Spoken ranges give both ends: "दो तीन सौ" 200 and
    300 (not 500), "पाँच सौ छह सौ" 500 and 600, "डेढ़ दो हज़ार" 1500 and 2000. None when a word is no number."""
    found: list[float] = []
    waiting: list[float] = []  # said just before the number that takes the multiplier: the "दो" of "दो तीन सौ"
    total, unit, small, half, prev = 0.0, None, None, 0.0, ""  # unit: the last multiplier (सौ, हज़ार) of this number
    for raw in words:
        w = raw.lower().strip(",.")
        if not w or w in ("and", "a"):
            continue
        if re.fullmatch(r"\d+(?:,\d+)*(?:\.\d+)?k?", w):
            value = float(w.rstrip("k").replace(",", "")) * (1000 if w.endswith("k") else 1)
        elif w in _FRACTION:
            value = _FRACTION[w]
        elif w in _WORD_VALUE:
            value = float(_WORD_VALUE[w])
        elif w in _PLUS_HALF | _PLUS_QUARTER | _MINUS_QUARTER:
            if small is not None:
                waiting.append(small + half)
                small = None
            half = 0.5 if w in _PLUS_HALF else 0.25 if w in _PLUS_QUARTER else -0.25
            prev = w
            continue
        elif w in _MULTIPLIER:
            size = _MULTIPLIER[w]
            if small is None and not half and prev == "hundred" and w in ("thousand", "lakh", "lakhs"):
                total, unit, prev = total * size, size, w  # "two hundred thousand"
                continue
            value = ((1 if small is None else small) + half) * size
            if unit is not None and value >= unit:  # "पाँच सौ छह सौ", "हज़ार पंद्रह सौ": the next number, not a sum
                found.append(total)
                total = 0.0
            elif unit is not None and waiting:
                return None
            found += [n * size if n < 100 else n for n in waiting]
            waiting = []
            total, unit, small, half, prev = total + value, size, None, 0.0, w
            continue
        else:
            return None
        if small is not None:
            if prev in _EN_TENS and 0 < value < 10 and w in _EN_UNITS:
                small, prev = small + value, w  # "twenty five"
                continue
            if unit is not None:
                return None
            if not (prev == "एक" and value >= 3):  # "एक पाँच सौ", "एक 20000": about 500, about 20,000
                waiting.append(small + half)
            half = 0.0
        small, prev = value, w
    found += waiting
    if small is not None:
        if unit is not None and small >= unit:
            found.append(total)
            total = 0.0
        total += small + half
    if small is not None or unit is not None:
        found.append(total)
    return found or None


def spoken_numbers(words: list[str]) -> list[int] | None:
    """spoken_values as whole numbers (before rounding, the "ढाई" of "ढाई से तीन लाख" is still 2.5)."""
    found = spoken_values(words)
    return [int(round(n)) for n in found] if found else None


def parse_spoken_number(words: list[str]) -> int | None:
    """The one whole number the words say (see spoken_numbers), or None when they are none or a range."""
    found = spoken_numbers(words)
    return found[0] if found and len(found) == 1 else None


# One number as said ("2,000", "2k", "साढ़े सात सौ"), for patterns in other modules: whole words only (the "k" of "pack",
# the "दो" of "दोनों" and the "2" of "2nd" are no numbers; "।" ends a word)
_NUMBER_WORDS = sorted({*_WORD_VALUE, *_MULTIPLIER, *_FRACTION, *_PLUS_HALF, *_PLUS_QUARTER, *_MINUS_QUARTER},
                       key=len, reverse=True)
_ONE_WORD = (r"(?:\d+(?:,\d+)*(?:\.\d+)?k?(?![A-Za-z0-9])|(?:" + "|".join(map(re.escape, _NUMBER_WORDS))
             + r")(?![\wऀ-ॣ०-ॿ]))")
SPOKEN_NUMBER = rf"(?:{_ONE_WORD}(?:[\s-]+(?:and\s+|a\s+)?{_ONE_WORD})*)"
_SPOKEN_NUMBER_RX = re.compile(rf"(?<![\wऀ-ॣ०-ॿ]){SPOKEN_NUMBER}", re.IGNORECASE)  # (the "चार" of "अचार" is none)
# "120gsm" -> "120 gsm", "6x9" -> "6 x 9", "ISO9001" -> "ISO 9001" (the "k" of "2k" stays: it is part of the number)
_GLUED = re.compile(r"(?<=\d)(?=[^\W\d_])(?!k(?![^\W\d_]))|(?<=[^\W\d_])(?=\d)")


def unglue(text: str) -> str:
    """Digits and letters written together are split ("120gsm", "6x9"), so each number is found on its own."""
    return _GLUED.sub(" ", text)


def numbers_in(text: str) -> set[float]:
    """Every number in a text as a value, however it is written: digits, "1,000", "2k", Hindi or English words, "साढ़े
    तीन", spoken ranges ("दो तीन सौ" gives 200 and 300). The reply guard compares a number she claims with these
    (reply_guard.untraceable_claim), so "हज़ार" and "1,000" are the same number on both sides."""
    out: set[float] = set()
    for m in _SPOKEN_NUMBER_RX.finditer(unglue(text)):
        found = spoken_values([w for w in re.split(r"[\s-]+", m.group(0).strip()) if w])
        if found:
            out.update(found)
    return out


def speak_numbers_hindi(text: str) -> str:
    """Digits in a Hindi / Hinglish sentence -> the words a person would say."""
    text = LONG_DIGITS.sub("", text)  # never read out a phone number (the prompt avoids them; this is a net)
    text = _PIN.sub(lambda m: m.group(1) + digits_spoken(m.group(2)), text)  # our PIN code, when a note gave it to her
    text = _TIME.sub(lambda m: _clock(int(m.group(1)), int(m.group(2))) if int(m.group(1)) < 24 and int(m.group(2)) < 60
                     else m.group(0), text)
    text = _DIMENSION.sub(lambda m: f"{_n(m.group(1))} बाय {_n(m.group(2))}", text)
    text = _PERCENT.sub(lambda m: f"{_n(m.group(1))} percent", text)
    text = _DECIMAL.sub(_decimal, text)
    text = _DIGITS_IN_WORD.sub(" ", text)
    text = _PLAIN.sub(lambda m: _n(m.group(0)), text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()
