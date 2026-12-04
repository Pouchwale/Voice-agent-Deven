"""Roadmap B2: does the final transcript say what the early reply was written for, whatever the script?

The early reply (session._maybe_prefetch) is written from the newest partial transcript; the final transcript decides
whether it is used. Speech recognition often writes the same words in another script in the two: the partial
"मिल्क पाउडर के रिगार्डिंग चाहिए", the final "milk powder के regarding चाहिए". Before B2 such a reply was thrown away
("words differ"; 84 of the 151 logged drops up to 4 Dec were only a script switch) and written again from the start.

Here two transcripts are the same when, word by word (reactions, hesitations and repeats left out, as content_words
does):
- a word in one script and a word in the other sound alike: both reduced to their consonants ("milk" / "मिल्क" ->
  "mlk"), equal, or one letter apart for longer words;
- two words in the same script are equal (spelling variants already folded by _turn_key), never "sound alike":
  inside Hindi a vowel is grammar ("करो" / "करे");
- numbers and negations match EXACTLY: a number is its digits ("दो" = "2" = "two"), a negation is one of NEGATIONS,
  and a negation is never matched to anything but a negation.
"""
from __future__ import annotations

import re

_DEVANAGARI = re.compile(r"[ऀ-ॣ]")  # (to ॣ: not the full stop "।", tests/test_full_stop.py)
_LATIN = re.compile(r"[a-z]")

# a Devanagari letter -> its consonant class (vowels, signs and ह: "", aspiration folded: ख = क)
_DEV = {
    # (_turn_key has taken the nukta off: ज़ is ज, फ़ is फ, ड़ is ड)
    **dict.fromkeys("कख", "k"), **dict.fromkeys("गघ", "g"), **dict.fromkeys("चछ", "c"),
    **dict.fromkeys("जझ", "j"), **dict.fromkeys("टठतथ", "t"), **dict.fromkeys("डढदध", "d"),
    **dict.fromkeys("णनङञंँ", "n"), "प": "p", "फ": "f",
    **dict.fromkeys("बभ", "b"), "म": "m", "र": "r", "ल": "l", "व": "v", **dict.fromkeys("शषस", "s"),
}
# English spellings -> the same classes (order matters: longer first)
_LATIN_RULES = [
    ("tion", "sn"), ("gn", "n"), ("ch", "C"), ("sh", "s"), ("ph", "f"), ("wh", "v"), ("th", "t"), ("dh", "d"), ("kh", "k"),
    ("gh", "g"), ("bh", "b"), ("ck", "k"), ("q", "k"), ("x", "ks"), ("z", "j"),
]
_VOWELS = set("aeiou")

NEGATIONS = {"नहीं", "नही", "ना", "न", "मत", "नो", "नॉट", "no", "not", "nahi", "nahin", "nahi.", "never", "dont",
             "don't", "nope", "नेवर", "डोंट"}
_ENGLISH_NUMBERS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
                    "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "fifteen": "15",
                    "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50", "hundred": "100",
                    "वन": "1", "टू": "2", "थ्री": "3", "फोर": "4", "फाइव": "5", "सिक्स": "6", "सेवन": "7",
                    "एट": "8", "नाइन": "9", "टेन": "10", "ट्वेंटी": "20", "हंड्रेड": "100"}


# a number word after a number multiplies it ("1 लाख" = "100000", "3 थाउजेंड" = "3000")
_TIMES = {"लाख": 100000, "lakh": 100000, "lac": 100000, "लैक": 100000, "हजार": 1000, "हज़ार": 1000,
          "thousand": 1000, "थाउजेंड": 1000, "थाउज़ेंड": 1000, "हंड्रेड": 100, "hundred": 100, "सौ": 100,
          "करोड़": 10000000, "करोड": 10000000, "crore": 10000000}
_GROUPED = re.compile(r"(?<=\d),(?=\d\d)")  # 1,00,000 (a decimal "1.50" stays as it is)


def script(word: str) -> str:
    if _DEVANAGARI.search(word):
        return "dev"
    return "lat" if _LATIN.search(word) else ""


def sound(word: str) -> str:
    """The word reduced to its consonants, the same for both scripts ("powder" / "पाउडर" -> "pdr")."""
    if script(word) == "dev":
        out = [_DEV.get(ch, "") for ch in word]
    else:
        w = word.lower()
        for a, b in _LATIN_RULES:
            w = w.replace(a, b)
        out = []
        for i, ch in enumerate(w):
            nxt = w[i + 1] if i + 1 < len(w) else ""
            prev = w[i - 1] if i else ""
            if ch == "C":
                out.append("c")
            elif ch == "c":
                out.append("s" if nxt in ("e", "i", "y") else "k")
            elif ch == "w":
                out.append("" if prev in _VOWELS or nxt not in _VOWELS else "v")
            elif ch in _VOWELS or ch in "hy" or not ch.isalpha():
                out.append("")
            else:
                out.append(ch)
    s = "".join(out)
    return re.sub(r"(.)\1+", r"\1", s)  # double letters are one sound


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def _tokens(text: str) -> list[str]:
    """The words that carry meaning: numbers as digits, negations as one mark, reactions / hesitations / repeats out."""
    from . import session as s  # (session imports this module)

    out: list[str] = []
    for w in s._turn_key(_GROUPED.sub("", text)).split():
        if w in _TIMES and out and out[-1].isdigit():
            out[-1] = str(int(out[-1]) * _TIMES[w])
            continue
        w = s._NUMBER_WORDS.get(w, _ENGLISH_NUMBERS.get(w, w))
        if w in NEGATIONS:
            w = "¬"
        elif (w in s._SINGLE_REACTIONS or w in s._HESITATIONS or s.WORDS.get(w) in s._SINGLE_REACTIONS
              or s.WORDS.get(w) in s._HESITATIONS):
            continue
        if out and out[-1] == w:
            continue
        out.append(w)
    return out


def _alike(a: str, b: str) -> bool:
    from . import session as s

    if a == b:
        return True
    if a == "¬" or b == "¬" or a.isdigit() or b.isdigit():
        return False  # numbers and negations: exactly
    if s.WORDS.get(a, a) == s.WORDS.get(b, b):
        return True  # the spelling this codebase already folds ("okay" -> "ओके")
    if {script(a), script(b)} != {"dev", "lat"}:
        return False  # same script: equal only
    # (an English s between vowels is a z: "use" / "यूज", "design" / "डिजाइन")
    x, y = sound(a).replace("j", "s"), sound(b).replace("j", "s")
    if not x or not y:
        return False
    return x == y or (min(len(x), len(y)) >= 4 and _distance(x, y) <= 1)


def same_words(partial: str, final: str) -> bool:
    """The final transcript says what the early reply was written for (see the module text)."""
    a, b = _tokens(partial), _tokens(final)
    return len(a) == len(b) and all(_alike(x, y) for x, y in zip(a, b))
