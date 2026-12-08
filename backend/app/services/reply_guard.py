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
- off_topic: a joke, shayari or riddle, offered or told (off_topic.tells_joke; call 117, 8 Dec 2026: "joke मार सकती हूँ:
  पाउच ने दुकानवाले से कहा ..."). She talks only about packaging.
- untraceable_number (Settings: guard_numbers_traceable): a number said as a price, a size, a thickness, a percentage, a
  weight or volume, or a number of days, weeks, months or years, that is in none of her facts for this call, the
  customer's words, the code's notes for this turn or what she has said before. The checks above need a rupee or a
  discount word: "एक pouch लगभग साढ़े तीन का पड़ेगा" and "80 से 120 micron" passed them (audit 2026-12-02, N-3: 0 of 7).

A caught sentence is cut short (moq_reason) or replaced with a short line that is true in every case (or dropped when that line was already
said in this reply), and the call keeps a record of it (session metrics "guard"), which the call-review agent sees.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import no_smell
from .off_topic import tells_joke
from .numbers import SPOKEN_NUMBER, hindi_number, numbers_in, spoken_numbers, spoken_values, unglue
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
    # a joke, offered or told
    "off_topic": ("मैं सिर्फ़ packaging के बारे में बात कर सकती हूँ।", "I can only talk about packaging."),
    # a size, thickness, weight or percentage that is in none of her facts (untraceable_number)
    "spec": ("Exact size और specifications हमारे expert आपके product के हिसाब से बता देंगे।",
             "Our expert will tell you the exact size and specifications for your product."),
    # a number of days, weeks, months or years that is in none of her facts (untraceable_number)
    "time": ("Exact time हमारी team आपकी quantity और design देखकर confirm कर देगी।",
             "Our team will confirm the exact timing once they see your quantity and design."),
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


# ---------------------------------------------------------------------- numbers that must be traceable (N-3)
# A number is a claim when it comes with a unit, or as a price. Units (after the number, or after the second number of a
# range "80 से 120 micron" or a size "6 by 9 inch"):
_SPEC_UNIT = (r"microns?|माइक्रोन|mic(?![a-z])|[µμ]m|gsm|जीएसएम|mm|मिमी|millimet(?:er|re)s?|मिलीमीटर|cm|सेमी|सेंटीमीटर|"
              r"centimet(?:er|re)s?|inch(?:es)?|इंच|feet|foot|ft(?![a-z])|फीट|kgs?|किलो(?:ग्राम)?|kilo(?:gram)?s?|"
              r"g(?![a-z])|gms?|gram(?:me)?s?|ग्राम|ml|एमएल|मिली(?:लीटर)?|lit(?:re|er)s?|लीटर|ltrs?")
_PERCENT_UNIT = r"%|per\s*cent|परसेंट|प्रतिशत"
_TIME_UNIT = (r"(?:working\s+)?days?|दिन(?:ों)?|weeks?|हफ़?्ते|हफ़?्ता|सप्ताह|months?|महीने|महीनों|महीना|years?|साल|वर्ष")
_RANGE_TO = r"(?:\s*(?:-|–|—|×|\*)\s*|\s+(?:से|to|या|or|x|by|बाय)\s+)"
_NUMBER_RUN = rf"(?<![\wऀ-ॣ०-ॿ])(?:{SPOKEN_NUMBER})"  # (a word start: the "चार" in "अचार" is no number)
_WITH_UNIT = re.compile(rf"(?P<n>{_NUMBER_RUN}(?:{_RANGE_TO}{_NUMBER_RUN})?)\s*(?:(?P<spec>{_SPEC_UNIT})|"
                        rf"(?P<pct>{_PERCENT_UNIT})|(?P<time>{_TIME_UNIT}))(?![\wऀ-ॣ])", re.IGNORECASE)
# A price: "4 per pouch", "per piece 3.5", "साढ़े तीन का पड़ेगा", "total पाँच हज़ार", "rate 4 लगेगा"
_PER_ITEM = (r"per\s+(?:piece|pc|pcs|pouch(?:es)?|bag|unit|pack(?:et)?|sachet)|each|a\s+piece|/\s*(?:pc|pcs|piece|pouch)|"
             r"प्रति\s*(?:piece|pouch|पीस|पाउच)|(?:हर|एक)\s+(?:piece|pouch|पीस|पाउच)\s+(?:का|के|की)")
_PRICE_VERB = r"(?:(?:का|के|की)\s+)?(?:पड़ेगा|पड़ेंगे|पड़ेगी|पड़ता|पड़ती|पड़ते|बैठेगा|बैठेगी|बैठता|बैठती|बैठेंगे)|costs?"
_PRICE_WORD = (r"rates?|prices?|pricing|costs?|charges?|total|amount|खर्च[ाे]?|दाम|कीमत|रेट|प्राइस|कॉस्ट|टोटल")
_COMES_TO = r"लगेगा|लगेंगे|लगेगी|आएगा|आएंगे|आएगी|will\s+be|would\s+be|comes?\s+to"
_QUANTITY_AFTER = re.compile(r"\s*(?:pieces?|pcs|पीस|pouch(?:es)?|पाउच|units?|designs?|डिज़ाइन|variants?|colou?rs?|"
                             r"sizes?|types?|options?|skus?|bags?|packets?|samples?|बजे|o'?clock|am\b|pm\b)", re.IGNORECASE)
_LESS = re.compile(r"कम|less|off\b|cheaper|सस्त|reduc|कटौती|lower", re.IGNORECASE)
_ARTICLE = {"एक", "one", "a"}
_ALSO_A_VERB = {"दो"}  # "बता दो", "कर दो": a number only with a price right after it


def _values(run: str) -> tuple[float, ...]:
    """The values of one number claim: a number, a range ("80 से 120") or a size ("6 by 9")."""
    out: list[float] = []
    for part in re.split(rf"{_RANGE_TO}", run, flags=re.IGNORECASE):
        found = spoken_values([w for w in re.split(r"[\s-]+", part.strip()) if w]) if part.strip() else None
        out += found or []
    return tuple(out)


def number_claims(sentence: str) -> list[tuple[str, tuple[float, ...]]]:
    """The numbers in a sentence that claim something, each with the line that replaces it: "money" (a price), "spec"
    (a size, thickness, weight or volume, or a plain percentage), "discount" (a percentage off) or "time" (days, weeks,
    months, years). Amounts with a rupee word are left to the money check; "एक pouch" ("एक" as "a"), counts without a
    unit ("दो designs") and times of day are no claims."""
    text = unglue(sentence)
    claims: list[tuple[str, tuple[float, ...]]] = []
    taken: list[tuple[int, int]] = [m.span() for m in _ANY_AMOUNT.finditer(text)]
    for m in _WITH_UNIT.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        taken.append(m.span())
        if m["time"]:
            kind = "time"
        elif m["pct"]:
            kind = "discount" if _LESS.search(text[m.end():m.end() + 40]) else "spec"
        else:
            kind = "spec"
        claims.append((kind, _values(m["n"])))
    for m in re.finditer(_NUMBER_RUN, text, re.IGNORECASE):
        if any(a <= m.start() < b for a, b in taken):
            continue
        before, after = text[max(0, m.start() - 30):m.start()], text[m.end():m.end() + 30]
        if _QUANTITY_AFTER.match(after):
            continue
        word = m.group(0).strip().lower()
        right_after = re.match(rf"\s*(?:{_PRICE_VERB}|{_PER_ITEM})", after, re.IGNORECASE)
        if word in _ARTICLE | _ALSO_A_VERB and not right_after:
            continue  # "एक pouch", "one piece" (a, not a number); "बता दो" (a verb)
        price = (right_after
                 or re.match(rf"\s*\S+\s+(?:{_PER_ITEM}|{_PRICE_VERB})", after, re.IGNORECASE)
                 or re.search(rf"(?:{_PER_ITEM})\s*(?:\S+\s+)?$", before, re.IGNORECASE)
                 or re.search(rf"(?:{_PRICE_WORD})\s+(?:\S+\s+){{0,2}}$", before, re.IGNORECASE)
                 or ((re.match(rf"\s*(?:\S+\s+){{0,2}}(?:{_COMES_TO})", after, re.IGNORECASE)
                      or re.search(rf"(?:{_COMES_TO}|is|are)\s+(?:(?:about|around|roughly|approximately|nearly|"
                                   rf"just|only)\s+)?$", before, re.IGNORECASE))  # "Total cost will be about 18000"
                     and re.search(rf"{_PER_ITEM}|{_PRICE_WORD}", text, re.IGNORECASE)))
        if price:
            claims.append(("money", _values(m.group(0))))
    return claims


# Her facts and her own words allow a number only as the kind of claim they make with it, and all the numbers of a line
# or sentence that makes one ("Sizes: 4x6, 5x7, 6x9 inches" makes every one a size). Found on the past calls: "turnaround
# दो से तीन हफ़्ते" passed a check by value alone, because "बस दो minute" (her opening line) and "3-side seal" (a pouch's
# name) hold a 2 and a 3; neither claims days or weeks. By value alone the minimum (1,000 pieces) would allow "1000 gram".
_LINES = re.compile(r"\n+|(?<=[।?!])\s+|(?<=\.)\s+(?=\S)")


def _among(value: float, values: frozenset[float]) -> bool:
    return any(abs(value - v) < 1e-6 for v in values)


@dataclass(frozen=True)
class AllowedNumbers:
    """The numbers she may claim on a call (N-3): the customer's own, in any claim; those of her facts, the code's notes
    and her own earlier words, as the kind of claim ("spec", "time", "money", "discount") they are made in there."""
    theirs: frozenset[float] = frozenset()
    claimed: frozenset[tuple[str, float]] = frozenset()

    def allows(self, kind: str, value: float) -> bool:
        return _among(value, self.theirs) or any(k == kind and abs(v - value) < 1e-6 for k, v in self.claimed)

    def __or__(self, other: AllowedNumbers) -> AllowedNumbers:
        return AllowedNumbers(self.theirs | other.theirs, self.claimed | other.claimed)


def _claimed(text: str) -> frozenset[tuple[str, float]]:
    """(kind, value) for every claim in the text, and for every number of a line or sentence that makes claims of a kind."""
    out = {(kind, v) for kind, values in number_claims(text) for v in values}
    for line in _LINES.split(text):
        kinds = {kind for kind, _ in number_claims(line)}
        out |= {(kind, v) for kind in kinds for v in numbers_in(line)}
    return frozenset(out)


def allowed_numbers(*, theirs: str = "", ours: str = "") -> AllowedNumbers:
    """The numbers in the customer's words (`theirs`) and in her facts, the code's notes and her own words (`ours`)."""
    return AllowedNumbers(frozenset(numbers_in(theirs)) if theirs else frozenset(),
                          _claimed(ours) if ours else frozenset())


def untraceable_claim(sentence: str, allowed: AllowedNumbers) -> str | None:
    """The safe line ("money", "discount", "spec" or "time") for the first number this sentence claims that `allowed`
    doesn't allow, or None."""
    for kind, values in number_claims(sentence):
        if not all(allowed.allows(kind, v) for v in values):
            return kind
    return None


def guard_sentence(sentence: str, *, kit_amount: int | None, english: bool = False, theirs: str = "",
                   begun: bool = False, smell_asked: bool = False,
                   allowed: AllowedNumbers | None = None) -> tuple[str, str | None]:
    """(the sentence to speak, the kind of claim caught or None). A caught sentence is replaced whole by a true line.
    theirs: everything the customer has said (a pack they named by its price may be said back). begun: it goes on a
    sentence she has started. smell_asked: they had just asked about smell. allowed: the numbers she may claim (N-3;
    None = that check is off)."""
    if not sentence or not sentence.strip():
        return sentence, None
    said = no_smell.without_smell(sentence, english, begun, smell_asked)
    if said != sentence:
        safe, other = guard_sentence(said, kit_amount=kit_amount, english=english, theirs=theirs, allowed=allowed)
        return safe, other or "smell"
    if tells_joke(sentence):
        return SAFE_LINES["off_topic"][1 if english else 0], "off_topic"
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
    if kind is None and allowed is not None:
        line = untraceable_claim(sentence, allowed)
        if line is not None:
            return SAFE_LINES[line][1 if english else 0], "untraceable_number"
    if kind is None:
        return sentence, None
    return SAFE_LINES[kind][1 if english else 0], kind
