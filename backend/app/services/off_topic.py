"""Tara talks only about packaging (the user, 8 Dec 2026, after call 117: "our agent went off topics ... jokes and all").

Call 117: a caller asked her for a joke, to cook for them, to send food and to send money. She told a joke and offered
another one, asked whether they had had lunch, and told them to ask a colleague, then a person they named, for the money.
Her one rule then ("If asked something unrelated, answer in a few words at most and steer back") let a short joke
through. Now:

- asks_off_topic(): a line that asks her for something she never does on a business call: a joke, a story, a song, a
  shayari or a riddle; to cook, bring or send food or tea; to send, transfer or lend money, or a recharge. Food or money
  in a line about packaging, an order, a price or a payment is never one ("पैसे कितने लगेंगे?", "advance पैसे भेज
  दूँ?", "हम खाना बनाते हैं, उसके लिए pouch चाहिए").
- off_topic_line(): her whole answer to such a line, our own words without the AI (session_plan.off_topic_reply): she
  can only help with packaging, in other words each time (no goodbye: only the customer ends a call).
- off_topic_now(): after such a line, a line of theirs with nothing about packaging in it gets OFF_TOPIC_NOTE
  (session_reply._turn_notes), so she doesn't chat along about their lunch.
- tells_joke(): a sentence of hers offers or tells a joke: the reply guard says the packaging line instead.

Word rules catch the clear cases only; the rule in her instructions (prompts, "STAY ON TOPIC") covers the rest.
Everything here is pure (text in, text out).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Sequence

_DEV = r"ऀ-ॣ०-ॿ"
_B, _E = rf"(?<![\w{_DEV}])", rf"(?![\w{_DEV}])"


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


# ---------------------------------------------------------------- their line
# a line with any of these is about our work, whatever else it says (prefixes, then whole words)
_BUSINESS = _rx(
    rf"{_B}(?:pouch|पाउच|पौच|packag|पैकेज|packing|पैकिंग|packet|पैकेट|design|डिज़ाइन|डिजाइन|sample|सैंपल|सैम्पल|quot|कोटेशन|"
    rf"deliver|डिलीवरी|print|प्रिंट|label|लेबल|brand|ब्रांड|product|प्रोडक्ट|quantit|क्वांटिटी|payment|पेमेंट|advance|एडवांस|"
    rf"refund|invoice|zipper|लैमिनेशन|laminat|material|मटीरियल|discount|डिस्काउंट|budget|बजट|महँग|महंग|सस्त|costly|cheap)"
    rf"|{_B}छूट{_E}"
    rf"|{_B}(?:kit|किट|orders?|ऑर्डर|आर्डर|rates?|रेट|price|prices|प्राइस|moq|pieces?|पीस|sizes?|साइज़?|zip|ज़िप|seal|सील|"
    rf"bags?|बैग|bill|बिल|gst|जीएसटी|sachets?|पुड़िया|micron|gsm|स्टैंड\s*अप|stand\s*up){_E}")

# a joke, story, song, shayari or riddle, and asking her to tell or sing one
_FUN = r"(?:jokes?|जोक्?स?|चुटकुल[ाेी]|चुटकल[ाेी]|shayari|शायरी|riddles?|पहेली|पहेलियाँ)"
_FUN_TELL = (r"(?:सुना\S*|मार(?:ो|िए|िये|ें|\s+(?:दो|दीजिए|सकती|सकते|सकोगी|सकोगे))|बता(?:ओ|इए|इये|\s+(?:दो|दीजिए|सकती|सकते))|"
             r"बोल(?:ो|िए|िये)|tell|crack|say|share)")
_SONG = r"(?:गाना|गाने|song|songs|कहानी|कहानियाँ|story|stories|कविता|poem)"
_SONG_TELL = r"(?:सुना\S*|गा(?:ओ|इए|इये|\s+(?:दो|दीजिए|सकती|सकते|सकोगी|सकोगे))|sing|tell)"
_ASKS_FUN = _rx(
    rf"{_B}{_FUN}{_E}(?:\s+\S+){{0,3}}?\s+{_B}{_FUN_TELL}{_E}|{_B}{_FUN_TELL}{_E}(?:\s+\S+){{0,3}}?\s+{_B}{_FUN}{_E}"
    rf"|{_B}(?:कोई|एक|a|another|one)\s+(?:और\s+|more\s+|funny\s+|अच्छा\s+|अच्छी\s+)?{_FUN}{_E}"
    rf"|{_B}{_SONG}{_E}(?:\s+\S+){{0,3}}?\s+{_B}{_SONG_TELL}{_E}|{_B}{_SONG_TELL}{_E}(?:\s+\S+){{0,3}}?\s+{_B}{_SONG}{_E}")

# asking her to do a favour: cook, bring or send food; send, transfer or lend money; a recharge
_PLEASE = (r"(?:ओ|ो|इए|िए|िये|इये|ीजिए|\s+(?:दो|दीजिए|दीजिये|देना|दोगी|दोगे|सकती|सकते|सकोगी|सकोगे|सकेंगी|सकेंगे|"
           r"करो|करिए|कीजिए|करें|करवा\S*|करा\S*|कर\s+(?:दो|दीजिए|दीजिये|सकती|सकते|सकोगी|सकोगे|सकेंगी|सकेंगे)))")
_FOOD = (r"(?:खाना|खाने|lunch|लंच|dinner|डिनर|breakfast|नाश्ता|नाश्ते|tiffin|टिफ़िन|टिफिन|biryani|बिरयानी|pizza|पिज़्ज़ा|"
         r"पिज्जा|samosa|samosas|समोसा|समोसे|food|चाय|chai|tea|coffee|कॉफ़ी|कॉफी|snacks?)")
_FOOD_DO = rf"(?:बना|बनवा|भिजवा|भेज|ला|मँगवा|मंगवा|मंगा|मँगा|खिला|पिला){_PLEASE}"
_MONEY = (r"(?:पैसे|पैसा|रुपये|रुपए|रुपया|rupees?|bucks|money|cash|कैश|उधार|loan|लोन|recharge|रिचार्ज|paytm|पेटीएम|gpay|"
          r"phonepe|upi)")
_MONEY_DO = rf"(?:भेज|भिजवा|transfer|ट्रांसफर|ट्रांसफ़र|डाल|दे|दिलवा|recharge|रिचार्ज){_PLEASE}"
_EN_DO = r"(?:can|could|will|would)\s+you\s+(?:please\s+)?(?:cook|make|send|bring|order|get|give|lend|transfer)\b|" \
         r"\b(?:cook|make|send|bring|order|get|give|lend|transfer)\s+(?:me|us)\b|" \
         r"\b(?:send|bring|order|get|make|cook)\s+(?:me\s+|us\s+)?(?:some|a|an)\s+(?:\w+\s+)?(?:food|lunch|dinner|snacks?|pizza|coffee|tea|biryani|samosas?)\b|" \
         r"\brecharge\s+(?:my|me)\b"
_ASKS_FOOD = _rx(rf"(?=.*{_B}{_FOOD}{_E})(?=.*(?:{_B}{_FOOD_DO}{_E}|{_EN_DO}))")
_ASKS_MONEY = _rx(rf"(?=.*{_B}{_MONEY}{_E})(?=.*(?:{_B}{_MONEY_DO}{_E}|{_EN_DO}))")


def about_business(text: str) -> bool:
    """Their line names something of our work: a pouch, an order, a price, a payment ..."""
    return bool(_BUSINESS.search(_clean(text)))


def asks_off_topic(text: str) -> str | None:
    """"joke" or "favour" for a line that asks her for something she never does on a business call; None otherwise.
    Food or money asked for in a line about packaging, an order, a price, a discount or a payment never counts.

    Measured on 81 lines a helper wrote without seeing these rules (tests/data/off_topic_unseen_2026_12_08.json): at
    first 27 of 41 requests caught and 1 of 40 business lines wrongly ("discount दे दो, पैसे कम पड़ रहे हैं"); after the
    fixes, on the same (no longer unseen) lines, 35 of 41 and 0 of 40. Still missed: food "ordered" and bills or EMIs
    paid ("order" and "bill" are business words); the rule in her instructions answers those."""
    s = _clean(text)
    if not s:
        return None
    if _ASKS_FUN.search(s):
        return "joke"  # (also with a pouch in it: "कोई गाना सुना दो, फिर pouch की बात करेंगे")
    if not _BUSINESS.search(s) and (_ASKS_FOOD.search(s) or _ASKS_MONEY.search(s)):
        return "favour"
    return None


def off_topic_now(before: Sequence[dict[str, Any]], text: str) -> bool:
    """An earlier line of theirs asked her for something off topic, and this one says nothing about our work."""
    if about_business(text) or asks_off_topic(text):
        return False  # (an off-topic request itself gets our own line, not a note)
    return any(m.get("role") == "user" and asks_off_topic(str(m.get("content") or "")) for m in before)


# ---------------------------------------------------------------- what she says
# One after the other, so that a caller who goes on doesn't hear the same words each time; then the last two in turn.
_LINES = (
    ("माफ़ कीजिए जी, मैं यहाँ सिर्फ़ packaging की बात कर सकती हूँ। आपको किसी product के लिए pouches चाहिए?",
     "Sorry, I can only talk about packaging here. Do you need pouches for any product?"),
    ("जी, ये मैं नहीं कर पाऊँगी। Pouches या packaging के बारे में कुछ जानना हो, तो ज़रूर बताइए।",
     "That's not something I can do. If you'd like to know anything about pouches or packaging, please tell me."),
    # (no goodbye in it: only the customer ends a call, and the last check would put "और कुछ जानना है?" in its place)
    ("जी, मैं सिर्फ़ packaging में ही मदद कर सकती हूँ। Pouches या packaging की कोई भी बात हो, तो मैं यहीं हूँ।",
     "I can only help with packaging. If there's anything about pouches or packaging, I'm right here."),
)
_ENDS = re.compile(r"(?<=[।.!?])\s+")
_FIRST = tuple(_clean(_ENDS.split(line)[0]).rstrip("।.!? ") for pair in _LINES for line in pair)  # each line's first sentence


def said_off_topic_line(sentence: str) -> bool:
    """A sentence of hers is the first sentence of one of these lines."""
    s = _clean(sentence)
    return any(s.startswith(first) for first in _FIRST)


def off_topic_line(hers: Sequence[str], english: bool, company: str = "") -> str:
    """The next way to say it (`hers`: everything she has said on this call)."""
    said = sum(1 for h in hers if any(said_off_topic_line(part) for part in _ENDS.split(_clean(h))))
    hindi, en = _LINES[said if said < len(_LINES) else 1 + (said - 1) % (len(_LINES) - 1)]
    return en if english else hindi


OFF_TOPIC_NOTE = ("This caller has asked you for things that have nothing to do with packaging, and this line of theirs "
                  "is not about packaging either. Do NOT chat along: no joke, no story, no advice, and no comment or "
                  "question about their food, lunch, hunger, work, money, health or life. In ONE short sentence, in the "
                  "language of their last message, say that you can help only with packaging, and ask whether they need "
                  "pouches for any product. If you have already asked that, say only that you are here for anything "
                  "about packaging, with no question.")


# ---------------------------------------------------------------- her sentence
_HER_FUN = _rx(rf"{_B}(?:jokes?|जोक्?स?|चुटकुल[ाेी]|चुटकल[ाेी]|shayari|शायरी|riddles?|पहेली|पहेलियाँ){_E}")


def tells_joke(sentence: str) -> bool:
    """A sentence of hers offers or tells a joke, a shayari or a riddle ("joke मार सकती हूँ: ...", "joke सुनेंगे?")."""
    return bool(_HER_FUN.search(_clean(sentence)))
