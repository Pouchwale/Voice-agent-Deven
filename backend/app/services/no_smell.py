"""Tara never talks about smell (the user, 2026-11-30: "remove the aroma").

"Aroma" was never in the Knowledge base. It was one of the reasons for a pouch in her built-in instructions, and she said
it in 16 lines of 10 real calls ("freshness और aroma को बनाए रखता है", call 99). Now:

- her instructions don't have it, and say that a question about smell goes to our expert;
- about_smell(): a customer's line about smell and their pack ("चाय की खुशबू बाहर तो नहीं जाएगी?") gets a note that our expert
  explains that (session._turn_notes). Not a product with a fragrance ("दो fragrance हैं", "खुशबू वाला phenyl");
- without_smell(): the last check, on every sentence of hers (reply_guard). "Aroma" and "खुशबू" are never said, and the
  other words for smell not in a claim about the pack. It takes out as little as possible: one word of a list ("moisture
  और aroma से बचाता है" -> "moisture से बचाता है"), the part with it ("airtight होता है और aroma को बाहर जाने नहीं देता" ->
  "airtight होता है"), or else the sentence becomes "our expert will explain it". When they asked about smell, it always
  becomes that (a trimmed answer would still be an answer).

Everything here is pure (text in, text out).
"""
from __future__ import annotations

import re
import unicodedata

_DEV = r"ऀ-ॣ०-ॿ"
_B, _E = rf"(?<![\w{_DEV}])", rf"(?![\w{_DEV}])"
SAFE = ("इसके बारे में हमारे expert आपको अच्छे से समझा देंगे।", "Our expert will explain that to you.")


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


_NEVER = r"(?:aroma\w*|अरोमा|एरोमा|ऐरोमा|(?:ख़|ख)ुश्?ब[ूु][ऀ-ॣ]*|khush?boo|khushbu)"            # never said at all
_SMELL = r"(?:smell(?:s|y|ing)?|स्मेल|odou?rs?|fragran(?:ces?|t)|फ्रेगरेंस|scents?|सुगंध[ऀ-ॣ]*|महक[ऀ-ॣ]*|गंध|बदबू)"  # not in a claim
_ANY = rf"(?:{_NEVER}|{_SMELL})"
# what a pack does to a smell, in her claim or in the customer's question about it
_DOES = (r"(?:बाहर|निकल\S*|उड़\S*|बचा\S*|बच\s+\S+|रोक\S*|बनाए|बनी|बना\s+रह\S*|सुरक्षित|सेफ|safe|लॉक|lock\S*|protect\S*|keep\S*|kept|barrier|"
         r"preserv\S*|retain\S*|escap\S*|leak\S*|seal(?:s|ed)?\s+in|stay\S*|last\S*|fade\S*|proof|trap\S*|hold\S*|"
         r"(?:जाए|जाएग|जात|जान|रहेग|रहत|रहन|रहे|आएग|आत|आन|टिक)[ऀ-ॣ]*)")
_CLAIM = _rx(rf"{_B}{_SMELL}{_E}.*{_DOES}|{_DOES}.*{_B}{_SMELL}{_E}")
# the same in a customer's line, without "खुशबू आती है" (how their product smells) ...
_WILL_DO = _DOES.replace("आएग|आत|आन|टिक", "आएग|आन|टिक")
# what else a pack is good for, so that one word can leave a list
_GOOD = (r"(?:freshness|fresh|moisture|oxygen|light|uv|air|dust|oil|taste|flavou?rs?|quality|crispness|texture|nutrition|"
         r"shelf\s+life|ताज़गी|ताजगी|नमी|हवा|धूप|स्वाद|फ्लेवर|करारापन|क्वालिटी|फ़्रेशनेस|फ्रेशनेस|मॉइस्चर|ऑक्सीजन)")
_AND = r"(?:और|and|या|or|&|तथा)"
_JOIN = (rf"(?:{_AND}|साथ\s+ही|साथ\s+में|जिससे|जिसमें|जो|ताकि|क्योंकि|क्यूंकि|क्यूँकि|because|so\s+that|that|which|while|since|"
         r"as\s+it)")


# ---------------------------------------------------------------- the customer's line
_ASKED_FOR = r"(?:के\s+लिए\s+(?:\S+\s+)?(?:कौन|कैसा|कैसी|best|क्या)|का\s+क्या|कैसे|कैसी)"
_ABOUT = _rx(rf"{_B}{_ANY}{_E}(?!\s+वाल)(?:\s+(?!{_AND}\s)[^\s,।.?!]+){{0,4}}?\s+(?:{_WILL_DO}|{_ASKED_FOR})|"
             rf"\b{_DOES}(?:\s+\w+){{0,4}}?\s+{_B}{_ANY}{_E}|\bfor\s+(?:the\s+)?{_ANY}{_E}|"
             # ... but a smell of the pouch itself counts ("pouch से smell आती है क्या?")
             rf"(?:pouch\S*|पाउच\S*|packets?|पैकेट|packaging|पैकेजिंग|plastic|प्लास्टिक|print\S*|ink|इंक)\s+(?:\S+\s+)?(?:से|में|की|का)\s+"
             rf"(?:\S+\s+){{0,2}}?{_ANY}{_E}")
_ONLY = _rx(rf"^\s*(?:(?:और|अच्छा|तो|and|what\s+about|the|about)\s+)*{_ANY}\s*(?:का|की|\S+)?\s*[?？]")


def about_smell(text: str) -> bool:
    """Their line is about smell and the pack ("खुशबू बनी रहेगी?", "smell नहीं आनी चाहिए"), not about a fragrance they sell."""
    s = _clean(text)
    return bool(_ABOUT.search(s) or _ONLY.search(s))


# ---------------------------------------------------------------- her sentence
def _rules(w: str) -> list[tuple[re.Pattern, str]]:
    """Each way to take one word of smell (w) out of a list, longest first."""
    return [(_rx(p), put) for p, put in (
        (rf"(?P<a>{_B}{_GOOD})\s*,\s*(?P<b>{_GOOD})\s*,?\s+(?P<and>{_AND})\s+{w}{_E}(?:\s+(?:तीनों|दोनों))?", r"\g<a> \g<and> \g<b>"),
        (rf"(?P<a>{_B}{_GOOD})\s+{_AND}\s+(?:the\s+)?{w}{_E}(?:\s+दोनों)?", r"\g<a>"),
        (rf"{_B}{w}\s+{_AND}\s+(?:the\s+)?(?P<b>{_GOOD}{_E})(?:\s+दोनों)?", r"\g<b>"),
        (rf"{_B}{w}\s*,\s*(?={_GOOD})", ""),
        (rf"\s*,\s*{w}(?=\s*,|\s+{_AND}\s)", ""),
        (rf"{_B}{w}\s+के\s+बारे\s+में", "इसके बारे में"),
        (rf"\babout\s+(?:the\s+|its\s+)?{w}{_E}", "about that"),
        # "aroma बनाए रखने के लिए quad seal bag best है", "To keep the aroma in, a quad seal bag works best"
        (rf"^(?P<a>(?:(?:जी|अच्छा|हाँ)\s*,?\s*)*)(?:[^\s,।.?!]+\s+){{0,5}}?{w}(?:\s+(?!{_JOIN}\s)[^\s,।.?!]+){{0,6}}?\s+के\s+लिए\s*,?\s+"
         r"(?=\S+\s+\S+)", r"\g<a>"),
        (rf"^(?:to|for)\s+[^,]*{w}[^,]*,\s+(?=\S+\s+\S+)", ""),
    )]


_RULES = {w: _rules(w) for w in (_NEVER, _ANY)}
_WORDS = {w: _rx(rf"{_B}{w}") for w in (_NEVER, _ANY)}
_TO_THE_END = {w: _rx(rf"\s*,?\s*{_B}{_JOIN}\s+(?:(?!{_JOIN}\s)[^\s।.?!]+\s+){{0,14}}?{w}.*$") for w in (_NEVER, _ANY)}
_WORD = re.compile(rf"[\w{_DEV}]+")


def mentions_smell(text: str) -> bool:
    """Any word for smell (the fact check and the tests look for one in her replies)."""
    return bool(_WORDS[_ANY].search(_clean(text)))


def without_smell(sentence: str, english: bool = False, begun: bool = False, asked: bool = False) -> str:
    """Her sentence without any smell in it (unchanged when it has none). begun: it goes on a sentence she has started.
    asked: the customer had just asked about smell."""
    s = _clean(sentence)
    w = _ANY if asked or _CLAIM.search(s) else _NEVER
    if not _WORDS[w].search(s):
        return sentence
    if asked:
        return SAFE[1 if english else 0]
    end = "." if english or not re.search(rf"[{_DEV}]", s) else "।"
    out = s
    for rx, put in _RULES[w]:
        out = rx.sub(put, out)
    if not _WORDS[w].search(out):
        return out[:1].upper() + out[1:] if english and out else out
    cut = _TO_THE_END[w].search(out)
    kept = out[:cut.start()].rstrip(" ,") if cut else ""
    if len(_WORD.findall(kept)) >= 3 and not _WORDS[w].search(kept):
        return f"{kept}{end}"
    if out.endswith(("?", "？")) or (begun and cut and not kept):
        return ""  # a question about it isn't asked; "क्योंकि ये aroma बचाता है" only went on with a finished part
    return SAFE[1 if english else 0]
