"""The last safety net before the agent's voice: claims she may never make are not spoken, whatever the model wrote.

The prompt, the turn notes (session._turn_notes: price questions get the hand-over note) and the Knowledge base keep her
from quoting money or confirming orders, and real-model checks show they work. This guard makes it certain on a live
call, sentence by sentence, before the text reaches the voice:

- money: a rupee or paise amount other than the sample kit's shipping charge (₹199, in digits or in words, per piece
  included). Her own echo of the customer's figure ("तीन रुपये per piece") is replaced too: an echo is how an estimate
  turns into a quote ("लगभग तीन रुपये के आस पास"). Only their own pack, named by its price as they named it, may be said
  back ("एक रुपये वाली छोटी पुड़िया": a practice call answered that with "the exact rate comes from our expert"). The exact
  rate always comes from our team.
- discount: a percentage said together with a discount word ("दस percent discount").
- order: an order claimed as confirmed, booked or placed ("आपका order confirm हो गया"; call 15 said exactly that).
- colour: an exact colour match. The team promises "as close as possible" and nothing more.
- smell: anything about aroma or smell (no_smell.py: the user doesn't want her to talk about it); only that part is
  taken out where it can be.
- moq_reason: a reason for our minimum ("..., क्योंकि print quality अच्छी रहती है", call 99). We weren't given one, so the
  sentence is cut before it and only the minimum is said.

A caught sentence is cut short (moq_reason) or replaced with a short line that is true in every case (or dropped when that line was already
said in this reply), and the call keeps a record of it (session metrics "guard"), which the call-review agent sees.
"""
from __future__ import annotations

import re

from . import no_smell
from .numbers import hindi_number, spoken_numbers
from .shipping_price import _NUM_WORD

# Any amount of money, per piece included ("दो रुपये per piece", "₹2/pc", "पचास पैसे"), lakhs and crores too.
# (ऀ-ॣ ends before "।": with ऀ-ॿ "एक pouch पाँच रुपये।" was no amount, so a made-up price could have been spoken)
_MONEY_WORD = r"(?:रुपये|रुपए|रुपया|रूपये|रूपए|rupees?|rs\.?|inr|पैसे|paise|paisa)(?![\wऀ-ॣ])"
_NUM = rf"(?:\d[\d,.]*|(?:{_NUM_WORD}|लाख|lakhs?|करोड़|करोड|crores?)(?![\wऀ-ॣ]))"
_ANY_AMOUNT = re.compile(rf"₹\s?\d[\d,.]*|(?:rs\.?|inr)\s?\d[\d,.]*|{_NUM}(?:[\s-]+{_NUM})*\s*{_MONEY_WORD}",
                         re.IGNORECASE)
# "एक रुपये वाली छोटी पुड़िया", "5 rupees के packets": a pack named by what it sells for
_OWN_PACK = re.compile(rf"(?:₹\s?(?P<d>\d+)|(?P<n>{_NUM}(?:[\s-]+{_NUM})*)\s*{_MONEY_WORD})\s*(?:वाल[ाीे]|(?:का|के|की)\s+"
                       r"(?:(?:छोट[ाीे]|बड़[ाीे])\s+)?(?:packs?|packets?|पैकेट\S*|पुड़िय\S*|sachets?)(?![a-z]))", re.IGNORECASE)
_PERCENT = r"(?:\d+|एक|दो|तीन|चार|पाँच|पांच|छह|सात|आठ|नौ|दस|बारह|पंद्रह|बीस|पच्चीस|तीस|पचास|five|ten|fifteen|twenty|thirty|fifty)"
_DISCOUNT_WORD = r"(?:discount|डिस्काउंट|छूट|off\b|ऑफ(?![ऀ-ॣ]))"
_DISCOUNT = re.compile(
    rf"{_PERCENT}\s*(?:%|percent|परसेंट|प्रतिशत)(?=.{{0,40}}{_DISCOUNT_WORD})"
    rf"|{_DISCOUNT_WORD}.{{0,40}}(?:\d+\s*%|\d+\s*(?:percent|परसेंट|प्रतिशत)|{_PERCENT}\s+(?:percent|परसेंट|प्रतिशत))",
    re.IGNORECASE)
_ORDER_DONE = re.compile(
    r"(?:order|ऑर्डर|आर्डर)\s+(?:\S+\s+){0,3}?(?:confirm|कन्फर्म|book|बुक|place|प्लेस|(?P<noted>note|नोट))"
    r"\s*(?:\S+\s+)?(?:हो\s*(?:गया|गई|चुका|चुकी)|कर\s*(?:दिया|ली|लिया|दी)|किया\s*(?:है|गया))"
    r"|(?:your|the)\s+order\s+(?:is|has\s+been|was)\s+(?:confirmed|booked|placed)"
    r"|i(?:'ve|\s+have)\s+(?:confirmed|booked|placed)\s+(?:your|the)\s+order", re.IGNORECASE)

_COLOUR = r"(?:colou?rs?|कलर|रंग|shades?|शेड|pantone|पैंटोन)"
_EXACT = (r"(?:exact(?:ly)?|perfect(?:ly)?|identical|guarantee[ds]?|गारंटी|हूबहू|same[\s-]+to[\s-]+same|सेम\s+टू\s+सेम|100\s*%|"
          r"(?:100|hundred)\s+percent|(?:बिल्कुल|बिलकुल|एकदम|पूरी\s+तरह)\s+(?:\S+\s+){0,2}?(?:same|सेम|वही|वैसा|वैसे|match|मैच|मिल)|"
          r"(?:same|सेम|वही)\s+" + _COLOUR + r")")
_EXACT_COLOUR = re.compile(rf"(?=.*{_COLOUR})(?=.*{_EXACT})(?=.*(?:match|मैच|same|सेम|वही|print|प्रिंट|मिल|आएग|रहेग|identical))",
                           re.IGNORECASE)
_NO_PROMISE = re.compile(r"नहीं|\bnot\b|n't|close|possible|करीब|क़रीब|नज़दीक|जितना|जितनी|कोशिश|\btry|expert|एक्सपर्ट|team|टीम",
                         re.IGNORECASE)
_SIZE_DECIDES = re.compile(r"(?:product|प्रोडक्ट).{0,20}(?:size|साइज़|साइज)", re.IGNORECASE)  # what the team does say
_MOQ_REASON = re.compile(
    r"^(?P<said>.*(?:\bmoq\b|एमओक्यू|minimum|मिनिमम|(?:एक\s+हज़ार|एक\s+हजार|1,?000|one\s+thousand|a\s+thousand)\s+"
    r"(?:pieces|pouches|पीस)).*?)\s*[,–—-]?\s*(?<!\w)(?:क्योंकि|क्यूंकि|क्यूँकि|ताकि|जिससे|because|since|so\s+that|"
    r"which\s+(?:helps|ensures|keeps|allows))(?!\w).+$", re.IGNORECASE | re.DOTALL)

SAFE_LINES = {
    "colour": ("हम आपके brand का colour as close as possible match करते हैं।",
               "We match your brand colour as close as possible."),
    "money": ("Exact rate हमारे expert आपकी quantity और size देखकर बता देंगे।",
              "Our expert will share the exact rate once they see your quantity and size."),
    "discount": ("Rate और discount की बात हमारे expert आपसे करेंगे।",
                 "Our expert will talk to you about the rate and any discount."),
    "order": ("हमारी team आपको call करके order finalise कर देगी।",
              "Our team will call you to finalise the order."),
    # "आठ हज़ार pieces का order note कर लिया" to a changed quantity: what they said is noted, no order is
    "noted": ("जी, note कर लिया।", "Right, I have noted that."),
    "smell": no_smell.SAFE,
}
_ONES = "zero one two three four five six seven eight nine".split()
_TEENS = {10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
          17: "seventeen", 18: "eighteen", 19: "nineteen"}
_TYS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty", 7: "seventy", 8: "eighty", 9: "ninety"}
# the other ways speech engines and people spell 99 in Hindi ("निन्यानबे"): an amount in words is compared on these
_HINDI_VARIANTS = (("निन्यानबे", "निन्यानवे"), ("निन्यान्वे", "निन्यानवे"), ("हजार", "हज़ार"))


def _english_rest(n: int) -> str:
    if n < 10:
        return _ONES[n] if n else ""
    if n < 20:
        return _TEENS[n]
    return f"{_TYS[n // 10]} {_ONES[n % 10]}" if n % 10 else _TYS[n // 10]


def _kit_forms(amount: int | None) -> tuple[str, ...]:
    """How the kit's charge may be written: digits, Hindi words, "one ninety nine" (how the voice says ₹199), "one
    hundred and ninety nine"."""
    if amount is None:
        return ()
    forms = {str(amount), hindi_number(amount)}
    if 100 <= amount <= 999 and amount % 100:
        h, rest = _ONES[amount // 100], _english_rest(amount % 100)
        forms |= {f"{h} {rest}", f"{h} hundred {rest}", f"{h} hundred and {rest}", f"a hundred and {rest}"}
    return tuple(f.lower() for f in forms if f)


def _normal(text: str) -> str:
    low = " ".join(text.lower().replace("-", " ").split())
    for variant, word in _HINDI_VARIANTS:
        low = low.replace(variant, word)
    return low


def _is_kit_charge(said: str, forms: tuple[str, ...]) -> bool:
    low = _normal(said)
    digits = re.sub(r"\D", "", said)
    return any(f in low for f in forms) or (bool(digits) and digits in forms)


def _pack_price(m: re.Match) -> int | None:
    found = spoken_numbers(re.split(r"[\s-]+", (m["d"] or m["n"]).strip()))
    return found[0] if found and len(found) == 1 else None


def guard_sentence(sentence: str, *, kit_amount: int | None, english: bool = False, theirs: str = "",
                   begun: bool = False, smell_asked: bool = False) -> tuple[str, str | None]:
    """(the sentence to speak, the kind of claim caught or None). A caught sentence is replaced whole by a true line.
    theirs: everything the customer has said (a pack they named by its price may be said back). begun: it goes on a
    sentence she has started. smell_asked: they had just asked about smell."""
    if not sentence or not sentence.strip():
        return sentence, None
    said = no_smell.without_smell(sentence, english, begun, smell_asked)
    if said != sentence:
        safe, other = guard_sentence(said, kit_amount=kit_amount, english=english, theirs=theirs)
        return safe, other or "smell"
    kind = None
    reason = _MOQ_REASON.match(sentence.strip())
    if (reason and len(reason.group("said").split()) >= 3 and not sentence.rstrip().endswith("?")
            and not _SIZE_DECIDES.search(sentence[len(reason.group("said")):])):
        said = reason.group("said").rstrip(" ,–—-")
        return said + ("।" if re.search(r"[\u0900-\u0963]", said) else "."), "moq_reason"
    order = _ORDER_DONE.search(sentence) if not sentence.rstrip().endswith(("?", "？")) else None
    if order:  # (a question like "क्या order confirm हो गया?" claims nothing)
        return SAFE_LINES["noted" if order["noted"] else "order"][1 if english else 0], "order"
    if _DISCOUNT.search(sentence):
        kind = "discount"
    elif (_EXACT_COLOUR.search(sentence) and not _NO_PROMISE.search(sentence)
          and not sentence.rstrip().endswith(("?", "？"))):
        kind = "colour"
    else:
        forms = _kit_forms(kit_amount)
        for m in _ANY_AMOUNT.finditer(sentence):
            pack = _OWN_PACK.match(sentence, m.start())
            if not _is_kit_charge(m.group(0), forms) and not (pack and _pack_price(pack) in {
                    _pack_price(x) for x in _OWN_PACK.finditer(theirs)} - {None}):
                kind = "money"
    if kind is None:
        return sentence, None
    return SAFE_LINES[kind][1 if english else 0], kind
