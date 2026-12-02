"""Pouch names the way speech recognition writes them, put right before anything else reads the customer's line.

Why this exists (call 99, 2026-11-30, checked by replaying its recording): the customer said "quad seal" seven times.
With a list of key terms the recogniser swapped it for other terms on that list ("3 side seal pouch", "standup pouch",
"pouch वाले") and wrote terms nobody had said ("अभी कुछ decide नहीं किया" became "अभी कुछ side seal pouch"; on call 97 an
unclear "फेसबुक है वैसे ही" became "sample kit है"). Adding "quad seal" to the list, or sending it alone, turned other types
the customer had refused into "quad seal". Without key terms (SARVAM_STT_KEYTERMS empty) the recogniser writes what it
hears, and what it hears is close: "cord seal", "code seal", "cord fill", "center filled". Those are put right here.

Only clear cases are changed:
- a word that sounds like "quad" / "center" / "3 side" together with "seal" or a word that sounds like it ("cord seal",
  "center filled pouch", "3 side wheel");
- words that are further off ("corduroy pouch", "Godrej pouch") only when that type has already come up on this call. When
  it hasn't, prompts.misheard_note has her ask.
Negations are never touched ("center seal नहीं चाहिए" stays a refusal), and a line with nothing to put right comes back
exactly as it was.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_DEV = r"ऀ-ॣ०-ॿ"
_B, _E = rf"(?<![\w{_DEV}])", rf"(?![\w{_DEV}])"
_POUCH = r"(?:pouch(?:es)?|पाउच(?:ेस|ेज़|ेज)?|bags?|बैग्?स?|packets?|पैकेट्?स?|packaging|पैकेजिंग)"
_SEAL = r"(?:seal(?:ed|s)?|सील(?:्ड)?)"
# heard for "seal", but real words of their own ("center filled chocolate", "card feel"): they count only right before
# a pouch word, "चाहिए", "नहीं" or the end of the sentence
_LIKE_SEAL = r"(?:silk|fill(?:ed)?|fil|field|feel|wheel|ceil|सिल्क|सिल|फिल(?:्ड)?|फ़िल(?:्ड)?|फील(?:्ड)?|फ़ील(?:्ड)?|व्हील)"
_THEN = rf"(?=\s*(?:{_POUCH}{_E}|(?:वाल[ाेी]|ही|भी)\s|चाहिए|चाहिये|नहीं|नही|[।.?!,]|$))"
# "quad" as it was written for these customers; the second group are everyday words, so only "seal" / "fill" may follow
_QUAD = r"(?:quad|quard|quod|squad|cord|chord|क्वाड|क्वॉड|क्वार्ड|कॉर्ड|कोर्ड|कॉड)"
_QUAD_WORD = r"(?:quart|code|coat|court|cot|cod|caught|quote|card|god|कोड|कोर्ट|कॉट|कोट|कार्ड|गॉड)"
_CENTER = r"(?:cent(?:er|re)(?:ed)?|central|सेंटर|सेन्टर|सेंट्रल|सेन्ट्रल|सेंटल)"
_SIDE = r"(?:(?:3|three|free|tree|तीन|थ्री|फ्री|ट्री)[\s-]*(?:side[ds]?|साइड|साईड))"


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


# (what was written, what it is, what is already right and stays as it is)
_CLEAR: tuple[tuple[re.Pattern, str, re.Pattern], ...] = (
    (_rx(rf"{_B}(?:{_QUAD}[\s-]*(?:{_SEAL}{_E}|{_LIKE_SEAL}{_E}{_THEN})"
         rf"|{_QUAD_WORD}[\s-]*(?:{_SEAL}{_E}|(?:fill|फिल|फ़िल){_E}{_THEN}))"),
     "quad seal", _rx(r"(?:quad|क्वाड)[\s-]*(?:seal(?:ed)?|सील)")),
    (_rx(rf"{_B}{_CENTER}[\s-]*(?:{_SEAL}{_E}|{_LIKE_SEAL}{_E}{_THEN})"),
     "center seal", _rx(r"cent(?:er|re)[\s-]*seal(?:ed)?|सेंटर\s*सील")),
    (_rx(rf"{_B}{_SIDE}[\s-]*(?:{_SEAL}{_E}|{_LIKE_SEAL}{_E}{_THEN})"),
     "3 side seal", _rx(r"(?:3|three|तीन|थ्री)[\s-]*(?:side|साइड)[\s-]*(?:seal(?:ed)?|सील)")),
    (_rx(rf"{_B}(?:stand[\s-]*up|स्टैंड\s*अप)\s+(?:field|फील्ड|फ़ील्ड){_E}"), "standup pouch", _rx(r"(?!)")),
    (_rx(rf"{_B}(?:MQ|MOV(?!\s*(?:file|video|format)))(?=\s|[।.?!,]|$)"), "MOQ", _rx(r"(?!)")),
)
# a word right before "pouch" / "bag" that was heard for a type, once that type has come up on this call
FAR_OFF = {
    "quad seal": (rf"(?:corduroy|corded|cordial|cord|chord|godrej|go\s?dress|gold\s?fish|god\s?(?:to\s+)?fe?e?l|cot(?:ton)?\s?fill|"
                  rf"कॉर्डेड|कॉर्डरॉय|कॉर्ड|गोदरेज|गॉडफिल|गॉड\s*(?:टू\s*)?फील|कॉटफिल|कॉटन\s*फिल)\s+(?={_POUCH}{_E})"),
}
_FAR = {name: _rx(_B + words) for name, words in FAR_OFF.items()}


@lru_cache(maxsize=2048)
def put_right(text: str, named: frozenset[str] = frozenset()) -> str:
    """`text` with the pouch names it clearly means, and with letters like "ज़" spelled the one way the rules know (NFC:
    "यूज़" has two spellings that look the same). `named`: the types that have come up on this call (the names
    order_size.types_named uses)."""
    out = unicodedata.normalize("NFC", text or "")
    for pattern, right, fine in _CLEAR:
        out = pattern.sub(lambda m, r=right, ok=fine: m.group(0) if ok.fullmatch(m.group(0)) else r, out)
    for name, pattern in _FAR.items():
        if name in named:
            out = pattern.sub(name + " ", out)
    return out
