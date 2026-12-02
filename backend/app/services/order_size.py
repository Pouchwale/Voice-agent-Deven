"""How many pieces a customer asks for, and which pouch type they want, read from their own words.

The code tells the model which side of our minimum a quantity falls on (session.order_notes), because the model applied a
written number rule to the wrong side in 16 of 16 tries. The model obeys that note, so a wrong note is worse than none:
"एक pouch का rate", "दो pouch types" and "हर महीने 300 pouches" were once read as orders and got the minimum as an answer.
So nothing counts as an order size unless the words show it is one:

- a number with a unit of pouches ("600 spout pouches") in a sentence that asks for them, or
- a bare number ("छह सौ") when Heer has just asked how many pieces they need, or just said our minimum, or right before
  "चाहिए" ("मुझे 600 चाहिए").

A volume per month / day / year, a past order, a pack size, a price, days, a number of designs or types, and a number they
turn down ("1000 तो ज़्यादा है") never count. When two numbers disagree, nothing is read: the model then goes by the text.
A note telling the model to "ignore this if it isn't an order" doesn't help (it was obeyed anyway, 32 of 32).
Everything here is pure (text in, facts out) and cached, so a whole call can be read again on every turn.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any, NamedTuple

from .numbers import SPOKEN_NUMBER, hindi_number, spoken_numbers, spoken_values

_DEV = r"ऀ-ॣ०-ॿ"  # Devanagari letters and signs, without "।" (a full stop)
_B, _E = rf"(?<![\w{_DEV}])", rf"(?![\w{_DEV}])"
SMALLEST_PLAIN = 50   # below this a number is nearly always something else: "एक pouch", "दो pouch", "5 हज़ार" cut to "पाँच"


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


class NumberSaid(NamedTuple):
    """A number in a customer's line that could be an order size."""
    pieces: "Pieces"
    words: str          # as they said it
    ruled_out: bool     # its part of the sentence is about something else (sales, another supplier, a kit, ...)


class OrderRead(NamedTuple):
    """What the patterns and order_reader together say about one line (combine)."""
    pieces: "Pieces | None"
    unclear: "Pieces | None"         # the two disagree about this number: nothing is decided, Heer asks
    types: "frozenset[str] | None"   # None: go by the patterns


class Pieces(NamedTuple):
    """The number of pieces they named; low and high differ for a range ("दो तीन सौ": 200, 300)."""
    low: int
    high: int


# ---------------------------------------------------------------- what surrounds a number
_PIECE = r"pieces?|pcs?|पीस(?:ेस|ेज़|ेज)?|नग|nos|units?|यूनिट्स?"
_POUCH = (r"pouch(?:es|s)?|पाउच(?:ेस|ेज़|ेज)?|packets?|पैकेट्?स?|bags?|बैग्?स?|sachets?|सैशे|सैचेट|थैल(?:ी|ियाँ|ियां|ियों|े)|"
          r"पुड़िय(?:ा|ाँ|ां|ों|ाओं)")
# up to five describing words may stand between a number and its unit ("600 spout pouches", "7000 अच्छी quality वाले matt
# finish pouch"); never a measure (checked first), another number, or a word that starts a new part of the sentence
_BREAKS = (r"(?:में|से|का|को|पर|ने|या|और|तो|भी|है|हैं|था|थे|थी|हो|कर|दे|ले|कि|जो|अगर|मुझे|हमें|मेरे|हमारे|आप\S*|नहीं|नही|चाहिए|चाहिये|"
           r"per|for|in|to|and|or|with|from|at|is|are|if|but|you|your|i|we|not|side|साइड|kg|gram|grams|gm|ml|sample|samples|सैंपल|"
           r"\S*\d\S*)")
_BETWEEN = rf"(?:(?:के|की)\s+(?:करीब|आसपास|आस\s?पास)|(?!{_BREAKS}\s)(?!(?:{_PIECE}|{_POUCH})\s)[^\s,।.?!]+)"
_UNIT = _rx(rf"^\s*(?:{_BETWEEN}\s+){{0,5}}(?:(?P<piece>{_PIECE})|(?P<pouch>{_POUCH})|(?:(?:की|of)\s+)?(?P<qty>quantity|"
            rf"क्वांटिटी)){_E}")
# what the number counts when it isn't pieces
_MEASURE = _rx(
    r"^[\s-]*(?:(?:के|का|की|अलग[\s-]*अलग|अलग|different|separate|more|और)\s+){0,2}(?:"
    r"grams?|gms?|g|ग्राम|kgs?|kilos?|kilograms?|किलो(?:ग्राम)?|ml|एमएल|lit(?:er|re)s?|ltr|लीटर|दिन(?:ों)?|days?|"
    r"हफ़्त[ेाों]+|हफ्त[ेाों]+|weeks?|महीन[ेाों]+|months?|माह|सालों?|years?|घंट[ेाों]+|hours?|मिनटों?|min(?:ute)?s?|बजे|baje|"
    r"o'?clock|am|pm|रुपय[ेाों]+|रुपए|रूपय[ेा]|रूपए|rupees?|rs|पैसे|paise|designs?|डिज़ाइन\w*|डिजाइन\w*|flavou?rs?|फ्लेवर\w*|"
    r"variants?|वैरिएंट\w*|skus?|sides?|साइड|layers?|लेयर|colou?rs?|कलर|रंग(?:ों)?|percent|परसेंट|प्रतिशत|%|cm|mm|inch(?:es)?|इंच|"
    r"microns?|माइक्रोन|gsm|types?|टाइप|तरह|प्रकार|kinds?|variet(?:y|ies)|categor(?:y|ies)|products?|प्रोडक्ट्?स?|items?|"
    r"sizes?|साइज़|साइज|बार|times|लोग(?:ों)?|people|employees|compan(?:y|ies)|machines?|मशीनें?|shops?|stores?|outlets?|"
    r"दुकान(?:ें|ों)?|brands?|ब्रांड्?स?|dealers?|वाल[ाीे]|x|by|number|नंबर|box(?:es)?|cartons?|rolls?|tons?|टन|dozens?|दर्जन|"
    r"crores?|करोड़|बात(?:ें)?|चीज़\w*|चीज\w*|सवाल|questions?|things?|second|सेकंड|minute)" + _E + r"|^\s*[%x×*]")
_OPEN_END = _rx(rf"^\s*(?:(?:{_PIECE}|{_POUCH})\s+)?(?:से\s+(?:कम|नीचे|ज़्यादा|ज्यादा|ऊपर|अधिक)|or\s+(?:less|more|fewer)|plus|\+)")
_QTY_BEFORE = _rx(rf"(?:quantity|क्वांटिटी)\s+(?:(?!minimum|moq)[^\s\d]+\s+){{0,3}}$")
_ABOUT = _rx(r"(?:लगभग|करीब|क़रीब|around|about|approx(?:imately)?)\s*$")
_ABOUT_AFTER = _rx(r"^\s*(?:के\s+)?(?:करीब|क़रीब|आसपास|आस\s?पास|or\s+so|approx)")
_LESS_MORE = _rx(r"(?:less|fewer|more)\s+than\s*$|(?:under|below|above|over|up\s*to|upto)\s*$|(?:a\s+)?(?:few|couple\s+of|"
                 r"several|some|कुछ)\s*$|(?:₹|rs\.?|inr)\s*$")
# a number they turn down: "1000 तो बहुत ज़्यादा है", "1000 is too much", "1000 नहीं, 600" (but "600 नहीं होगा?" asks for it)
_TOO_MUCH = _rx(rf"^\s*(?:(?:{_PIECE}|{_POUCH}|quantity|तो|is|are|का|moq|मुझे|मेरे\s+लिए|हमारे\s+लिए|हमें|that's|थोड़[ेाी]|बहुत|"
                rf"काफ़ी|काफी|too|very|a\s+(?:bit|little)|way|really|per|design|for\s+(?:me|us))\s+){{0,6}}(?:ज़्यादा|ज्यादा|बड़ी|"
                rf"much|many|high|large|big|a\s+lot|की\s+जगह|के\s+बजाय|के\s+बदले){_E}"
                rf"|^\s*(?:(?:{_PIECE}|{_POUCH}|तो|quantity)\s+){{0,3}}(?:बहुत|काफ़ी|काफी)\s+(?:हो\s*(?:जाए|जाएँ|जाते|जाता)|हैं?{_E})")
_NOT_THIS = _rx(rf"^\s*(?:(?:{_PIECE}|{_POUCH}|quantity|भी|तो|ही)\s+){{0,3}}(?:नहीं|नही){_E}(?!\s*(?:हो|कर(?!न|व)|बन(?!व|ान)|मिल|दे|चल|पाएग|"
                rf"बना(?!न)))|^\s*(?:(?:{_PIECE}|{_POUCH})\s+)?(?:i\s+)?(?:don'?t|do\s+not|can'?t|cannot)\s+(?:need|want|order|take|"
                rf"use)")
_NOT_BEFORE = _rx(r"(?:\bnot|don'?t\s+(?:need|want)|can'?t\s+(?:take|order|do)|do\s+not\s+(?:need|want))\s*(?:that\s+many\s*)?$")
_OUR_MINIMUM = _rx(r"(?:moq|एमओक्यू|minimum|मिनिमम)\s*(?:(?:order|quantity|तो|is|are|of|का|की|ऑर्डर)\s*){0,3}$")
_IT_IS = _rx(rf"^\s*(?:(?:{_PIECE}|{_POUCH}|per|design|का|की|ही|तो)\s+){{0,4}}(?:है|होता|होती|रहता|रहती|रहेग\w*|बताया|बोला|ना|"
             rf"right|correct|[?]?\s*$)")
_NEED_NEXT = _rx(r"^\s*(?:(?:तक|ही|के|करीब|आसपास|लगभग|minimum|ज़्यादा\s+से\s+ज़्यादा|maximum|max|अभी|तो|मुझे|हमें|जितने|जितना|"
                 r"round|approx|only|फिलहाल)\s+){0,3}(?:चाहिए|चाहिये|चाहते|चाहता|चाहती|बनवा|करवा|छपवा|कराऊ|कराऊँ|कराऊं|मँगवा|"
                 r"मंगवा|बना\s*(?:दो|दीजिए)|कर\s*(?:दो|दीजिए|लो|लीजिए)|लिख\s*(?:लो|लीजिए))")
# the sentence asks for them
_NEED = _rx(
    r"चाहिए|चाहिये|चाहते|चाहता|चाहती|बनवा|बनाने|बना\s*(?:दो|दीजिए|देंगे|दोगे|सक|पाए)|छपवा|प्रिंट\s*करवा|करवा|करा(?:ना|ने|ऊँ|ऊं|ऊ|एंगे|"
    r"एँगे)|कर\s*(?:दो|दीजिए|दोगे|देंगे|सक|पाए|पाओ|लेंगे|लोगे|लो|देते|लेते)|करोगे|करेंगे|करना\s*है|हो\s*(?:जाए|जाएग|जाएँग|सक|पाए)|होगा|होगी|"
    r"होंगे|बन\s*(?:जाए|सक|पाए)|मिल\s*(?:जाए|सक|पाए)|मिलेग|मिलेंग|दे\s*(?:दो|दीजिए|सक|दोगे|पाए|पाओ)|देंगे|दोगे|लेना|लेने|लेनी|"
    r"लूँगा|लूंगा|लूँगी|लूंगी|लेंगे|रख\s*लो|मँगवाना|मंगवाना|order|ऑर्डर|need|want|requir|looking\s+for|can\s+(?:you|i|we)|"
    r"could\s+(?:you|i|we)|would\s+like|i'd\s+like|we'd\s+like|possible|पॉसिबल|\bbook\b|\bmake\b|लिख\s*(?:लो|लीजिए)|thinking\s+of|going\s+for|start\s+with|go\s+(?:with|for)|take|शुरू|ट्रायल|trial|सोच|ज़रूरत|जरूरत|चलेग|लगेंग[ेी]|लगेगी|"
    r"रख(?:िए|िये|िएगा|ना\s+है|\s+(?:दो|दीजिए|लीजिए))")
_ONLY = _rx(rf"{_B}(?:सिर्फ़|सिर्फ|केवल|बस|only|just|ही|फिलहाल|for\s+now)(?:{_E})")
_PRICE = _rx(rf"{_B}(?:rates?|रेट|prices?|प्राइस|costs?|pricing|quote|quotation|कोटेशन|कीमत|दाम|भाव|charges?|कितने\s+का|"
             rf"कितने\s+में|कितने\s+की|पड़ेग\w*|how\s+much){_E}")
_CAN_NEXT = _rx(r"^\s*(?:(?:में|का|भी|तक|per|design)\s+){0,3}(?:हो\s*(?:जाए|सक|पाए)|possible|कर\s*सक|बन\s*सक|मिल\s*(?:सक|जाए))")
# money, not pieces: "199 आपको दूं तो?" (call 97, about the kit's charge)
_PAYS = _rx(rf"{_B}(?:दूं|दूँ|दूंगा|दूँगा|दूंगी|दूँगी|दिए|pay|paid|paying|charges?|shipping|रुपये|rupees?|लेता|लेते){_E}")
_ASKS_WHY = _rx(rf"{_B}(?:क्यों|क्यूँ|क्यूं|किसलिए|why){_E}")
_POUCH_WORD = _rx(rf"{_B}(?:{_POUCH}){_E}")
_LOOK = _rx(r"देख|दिखा|to\s+(?:see|check)|check\s+करने")

# sentences whose numbers are never an order: a regular volume, a past or present purchase, a pack or a kit, our own words
_DEADLINE = _rx(
    r"(?:एक|दो|तीन|चार|one|two|three|four|\d+)\s+(?:हफ़्ते|हफ्ते|weeks?)\s*(?:में|के\s+अंदर|के\s+अन्दर|तक)|"
    r"(?:in|within)\s+(?:a|one|two|three|four|\d+)\s+(?:weeks?|days?)|"
    r"(?:अगले|इस|next|this|coming)\s+(?:महीने|month|हफ़्ते|हफ्ते|week)\s*(?:में|तक|के\s+अंदर|के\s+end\s+तक)?")
_REGULAR = _rx(
    r"महीन|month|मंथ|माह(?![ऀ-ॣ])|हर\s+(?:दिन|हफ़्त|हफ्त|साल|रोज|week|day|year)|रोज़|रोज(?![ऀ-ॣ])|daily|डेली|weekly|"
    r"वीकली|year|annual|सालाना|साल\s+(?:में|का|की|भर)|हफ़्ते\s+(?:में|का)|हफ्ते\s+(?:में|का)|(?:per|a|every|each|पर)\s+(?:day|week)"
    r"|दिन\s+(?:का|के|की)(?![ऀ-ॣ])|एक\s+दिन\s+में")
_HABIT = _rx(
    r"(?:लेता|लेती)(?![ऀ-ॣ])(?!\s+(?:हूँ|हूं))|(?<!ले\s)(?<!वा\s)(?<!कर\s)(?<!मँगा\s)(?<!मंगा\s)(?:लेते|(?:लेता|लेती)\s+(?:हूँ|हूं))"
    r"(?![ऀ-ॣ])|लगत[ेाी]|बनवात[ेाी]|बनवाए|बनवाया|बनवाये|मँग(?:वा)?(?:त[ेाी]|ए|या)|मंग(?:वा)?(?:त[ेाी]|ए|या)|"
    r"करवात[ेाी]|करवाए|करवाया|(?:बनवा|मँगवा|मंगवा|करवा|छपवा)ई(?:ं|ँ)?(?![ऀ-ॣ])|ख़?रीद(?:त[ेाी]|े|ा)(?![ऀ-ॣ])|ख़?रीदी\s+थ|"
    r"बेचत[ेाी]|बिकत[ेाी]|बिक\s+जा|(?:use|यूज़?|pack|पैक)\s+(?:कर|हो)त[ेाी]|"
    r"में\s+(?:\S+\s+){0,4}?(?:दे|रख|डाल|बाँध|बांध)त[ेाी]\s+(?:हैं|हूँ|हूं)(?!\s+(?:आप|क्या))|(?:label|sticker|लेबल|स्टिकर)\s+(?:लगा|चिपका)त[ेाी]|"
    r"(?:लिए|लिया|दिए|दिया|किए|किया|बने|आए|बनाए|ली|बनी|आई)\s+थ[ेाी]|बच[ेाी]\s+(?:हैं|है)|पड़[ेाी]\s+(?:हैं|है)|भरत[ेाी]|"
    r"निकलत|निकल\s+(?:ही\s+)?जा|के\s+हिसाब\s+से|stock|स्टॉक|production|"
    r"(?<!can )(?<!could )\b(?:we|i|they)\s+(?:currently\s+|usually\s+|already\s+|normally\s+|only\s+)?(?:use|buy|bought|sell|sold|"
    r"ordered|took|used|had|consume|pack(?:ed)?|produce|got)\b|last\s+(?:time|order|year|batch)|previously|"
    r"(?:my|our)\s+(?:current|old|last)\s+(?:supplier|vendor|order)|(?:पिछल[ेाी])\s+(?:बार|order|ऑर्डर)")
_IT_IS_SO = _rx(r"(?:होत|आत)[ेाी]\s+(?:है|थ)")
# "जिसमें पीछे बीच में जोड़ आता है", "उसकी पीठ पर बीच में जोड़ होता है": the pouch they want, not one they use now
_WHICH = _rx(rf"{_B}(?:जिस\S*|जिन\S*|जो|उसकी|उसके|उसमें){_E}")
_THE_OLD_ONE = _rx(rf"{_B}(?:अभी|पहले|पुरान\S*|आजकल|current|थ[ाीे]|थीं){_E}")
_PACK = _rx(
    r"box(?:es)?\b|बॉक्स|carton|कार्टन|पेटी|डिब्ब|\brolls?\b|रोल(?![ऀ-ॣ])|samples?\b|सैंपल|सेम्पल|सैम्पल|\bkits?\b|किट(?![ऀ-ॣ])|machine|"
    r"मशीन|मिनट\s+में|minute\s+में|(?:per|a)\s+(?:minute|hour|box|kg|carton)|घंटे\s+में|(?:kg|किलो)\s+में|"
    r"(?:एक|हर|per|each|a)\s+(?:packet|pack|पैकेट)\s*(?:में|contains|has)")
_WE_SAID = _rx(r"आप(?:ने|की)?\s+(?:\S+\s+){0,4}?(?:कहा|बोला|बताया|बोले|कहे|बोल\s+रह|कह\s+रह|बता\s+रह)|"
               r"you\s+(?:just\s+|had\s+)?(?:said|told|mentioned)|(?:वो|वह|दूसरे|दूसरी|बाकी|बाक़ी|कई|"
               r"other|some)\s+(?:\S+\s+)?(?:compan(?:y|ies)|कंपनी\S*|suppliers?|vendors?|लोग|people|manufacturers?|brands?)|"
               r"\bothers\b|competitors?|market\s+में|मार्केट\s+में")

_DROPPED = _rx(r"सोचा\s+था|रहने\s+दो|रहने\s+दीजिए|जाने\s+दो|cancel|कैंसिल|drop\s+(?:it|that|the)|forget\s+(?:it|that|the)|"
               r"no\s+longer|(?:was|were)\s+(?:thinking|planning)")
_CLAUSES = _rx(r"[।?!;\n]|\.(?!\d)|,(?!\d)|\s(?:लेकिन|मगर|but|फिर|then|जबकि)\s|\sपर\s(?=(?:अभी|अब|मुझे|हमें|मैं|हम|मेरे|इस)\s)"
               r"|\s(?:के\s+बाद|and\s+then|after\s+that)\s|\s(?:क्योंकि|क्यूंकि|क्यूँकि|because)\s")
_LISTED = _rx(rf"({SPOKEN_NUMBER})\s*,\s+(?={SPOKEN_NUMBER})")  # "500, 600 pieces" is a range, not two sentences
_JOIN = r"(?:\s+(?:से\s+(?:लेकर\s+)?|to\s+|या\s+(?:फिर\s+)?|or\s+|ते\s+)|\s*[–/]\s*)"
_RANGE = _rx(rf"{_B}(?P<first>{SPOKEN_NUMBER})(?P<rest>(?:{_JOIN}{SPOKEN_NUMBER})*)")
_ONE = _rx(SPOKEN_NUMBER)

# ---------------------------------------------------------------- what Heer had just said
# (never across "designs", "size", ...: "कितने designs के pouch चाहिए?" asks for the number of designs)
_NOT_PIECES = (r"(?!(?:designs?|flavou?rs?|variants?|skus?|colou?rs?|types?|sizes?|days?|grams?|layers?|products?|डिज़ाइन|डिजाइन|"
               r"फ्लेवर|दिन|रंग|साइज़)\b)")
_ASKS_PIECES = _rx(
    rf"कितने\s+(?:{_NOT_PIECES}\S+\s+){{0,3}}?(?:{_PIECE}|{_POUCH}){_E}|कितने\s+(?:चाहिए|बनवा|लेने|मँगवा|मंगवा|order|रहेंगे|होंगे)|"
    rf"कितनी\s+(?:{_NOT_PIECES}\S+\s+){{0,3}}?(?:quantity|क्वांटिटी)|(?:quantity|क्वांटिटी)\s+(?:\S+\s+){{0,4}}?(?:कितनी|क्या|बता|चाहिए|need)|"
    rf"how\s+many\s+(?:{_NOT_PIECES}\S+\s+){{0,3}}?(?:{_PIECE}|{_POUCH}){_E}|how\s+many\s+(?:do|would|will|are|should)\s+you|"
    r"(?:what|which)\s+(?:\S+\s+){0,3}?quantity|how\s+much\s+quantity|quantity\s+(?:do|would|are)\s+you|"
    r"your\s+(?:required\s+|order\s+)?quantity|(?:quantity|क्वांटिटी)[^।.?!]{0,15}\?")
_ABOUT_THE_PAST = _rx(r"पिछल|पहले\s+वाल|(?:थ[ेाी])(?![ऀ-ॣ])|last\s+time|previous|earlier|did\s+you|used\s+to|supplier|महीन|month")
_ASKS_OTHER_NUMBER = _rx(
    r"size|साइज़|साइज|gram|ग्राम|कितने\s+(?:\S+\s+){0,3}?(?:designs?|flavou?rs?|variants?|skus?|दिन|colou?rs?|types?)|"
    r"how\s+many\s+(?:\S+\s+){0,3}?(?:designs?|flavou?rs?|variants?|skus?|days|colou?rs?|types)|कब|when\b|how\s+soon|बजे|"
    r"what\s+time|which\s+day|timeline|date|महीन|month")
_STATES_MINIMUM = _rx(r"moq|एमओक्यू|minimum|मिनिमम|(?:एक\s+हज़ार|1,?000)\s+pieces|one\s+thousand\s+pieces")


def _last_question(text: str) -> str:
    """The last question in what Heer said ("" when she asked nothing)."""
    parts = re.findall(r"[^।.?!]*\?", text)
    return parts[-1] if parts else ""


def _values(first: str, rest: str) -> list[int]:
    """Every number in "10 से 15 हज़ार" (10,000 and 15,000), "ढाई से तीन लाख", "पाँच सौ या छह सौ", "दो तीन सौ"."""
    found: list[list[float]] = []
    for m in _ONE.finditer(f"{first}{rest}"):
        numbers = spoken_values(re.split(r"[\s-]+", m.group(0)))
        if not numbers:
            return []
        found.append(numbers)
    out: list[int] = []
    for i, numbers in enumerate(found):
        following = found[i + 1][0] if i + 1 < len(found) else 0
        for n in numbers:
            scale = next((size for size in (100_000, 1000, 100) if following >= size and following % size == 0), 1)
            out.append(int(round(n * scale if n < 100 <= following else n)))
    return out


# "पंधरा हजार" (fifteen thousand in Marathi), "पच्चिस हजार" (a spelling we don't know): the part we do know would be read
# as 1,000, and 1,000 decides what she may say. Only these words may stand before a plain "हज़ार".
_BARE_UNIT = _rx(rf"^(?:सौ|हज़ार|हजार|लाख|hundred|thousand|lakhs?){_E}")
_MAY_COME_FIRST = frozenset(_clean(
    "मुझे हमें हमको मुझको मेरे हमारे को हम मैं आप आपको करीब क़रीब लगभग सिर्फ़ सिर्फ केवल बस minimum मिनिमम moq एमओक्यू के की का में "
    "से तक तो भी ही और या अभी फिलहाल फ़िलहाल approx approximately around about only just a per quantity क्वांटिटी है हैं पूरे कुल total "
    "टोटल चाहिए चाहिये order ऑर्डर लेना लेने pieces piece जी हाँ हां नहीं no yes ok okay ठीक कम ज़्यादा ज्यादा upto up to over under than "
    "least most maximum max first पहले पहली बार अगर तब फिर i we need want like say maybe शायद ये यह वो वह इतने उतने जितने हर प्रति वाले "
    "वाला जैसे कि पर more").split())


def _unknown_number(said: str, before: str) -> bool:
    """A bare "हज़ार" after a word that could be the number in front of it."""
    word = re.search(r"([^\s,।.?!;]+)[\s-]*$", before)
    return bool(_BARE_UNIT.search(said)) and word is not None and word.group(1).lower() not in _MAY_COME_FIRST


# "pouch का size पता है, या कितनी quantity उसमें जाती है?": their number is the size of the pack
_ASKS_SIZE = _rx(
    r"(?:size|साइज़|साइज)\s+(?:\S+\s+){0,2}?(?:पता|क्या|कितन|मालूम)|(?:उसमें|इसमें|(?:एक|हर)\s+(?:pouch|packet|पाउच|पैकेट)\s+में)\s+"
    r"(?:\S+\s+){0,3}?(?:कितन|जात|आत|आएग|भर)|कितन[ाीे]\s+(?:quantity|product|माल|वज़न|weight)\s+(?:\S+\s+)?(?:उसमें|इसमें|एक|हर)|"
    r"how\s+much\s+(?:product\s+)?(?:will|does|goes|fits)")


@lru_cache(maxsize=4096)
def pieces_said(text: str, last: str = "") -> Pieces | None:
    """The order size the customer states in `text`, after Heer said `last`; None when there is none or it isn't clear."""
    text, last = _clean(text), _clean(last)
    if not text or not _ONE.search(text):
        return None
    question = _last_question(last)
    past = bool(_ABOUT_THE_PAST.search(question))  # "पिछली बार कितने pouch बनवाए थे?"
    asked = bool(_ASKS_PIECES.search(question)) and not past and not _ASKS_SIZE.search(question)
    other_number = not asked and (past or bool(_ASKS_OTHER_NUMBER.search(question) or _ASKS_SIZE.search(question)))
    told_minimum = not asked and not other_number and bool(_STATES_MINIMUM.search(last))
    hers = {n for m in _RANGE.finditer(last) for n in _values(m.group("first"), m.group("rest"))}
    wants_pouches = bool(_NEED.search(text)) and bool(_POUCH_WORD.search(text))
    found: set[Pieces] = set()
    turned_down = False  # "1000 is too much, can you do 400?": the next number is their own
    for clause in _CLAUSES.split(_LISTED.sub(r"\1 से ", text)):
        clause = _DEADLINE.sub(" ", clause or "")
        if any(rx.search(clause) for rx in (_REGULAR, _HABIT, _IT_IS_SO, _PACK, _WE_SAID, _ASKS_WHY, _DROPPED)):
            continue
        need = bool(_NEED.search(clause))
        for m in _RANGE.finditer(clause):
            before, after = clause[:m.start()], clause[m.end():]
            values = _values(m.group("first"), m.group("rest"))
            if not values or max(values) >= 10_000_000 or _unknown_number(m.group(0), before):  # 8+ digits: a phone number
                continue
            if _MEASURE.search(after) or _OPEN_END.search(after) or _LESS_MORE.search(before):
                continue
            if _TOO_MUCH.search(after) or _NOT_THIS.search(after) or _NOT_BEFORE.search(before):
                turned_down = turned_down or max(values) >= SMALLEST_PLAIN
                continue
            minimum = bool(_OUR_MINIMUM.search(before))
            if minimum and _IT_IS.search(after) and not asked:
                continue
            if not asked and not need and set(values) <= hers:
                continue
            unit = _UNIT.search(after)
            low, high = min(values), max(values)
            if high < SMALLEST_PLAIN:
                # "5 piece ही कर दो" is an order for 5; "एक pouch", "दो pouch चाहिए", "एक piece का price" are not
                ok = bool(unit and unit.group("piece") and (need or _ONLY.search(clause)) and not _PRICE.search(clause)
                          and not _LOOK.search(clause) and not _MEASURE.search(after[unit.end():]))
            elif unit:
                ok = (not _MEASURE.search(after[unit.end():])
                      and (asked or told_minimum or turned_down or need or wants_pouches
                           or bool(_ONLY.search(clause) or _PRICE.search(clause) or _EACH.search(clause))))
            else:
                ok = not _PAYS.search(clause) and (
                    asked or bool(_QTY_BEFORE.search(before)) or (minimum and bool(_CAN_NEXT.search(after)))
                    or (wants_pouches and not other_number and bool(_ABOUT.search(before) or _ABOUT_AFTER.search(after)))
                    or ((told_minimum or turned_down) and (need or bool(_ONLY.search(clause)) or len(clause.split()) <= 5))
                    or (not other_number and bool(_NEED_NEXT.search(after))))
            if ok and low > 0:
                found.add(Pieces(low, high))
    return found.pop() if len(found) == 1 else None


def says_regular_volume(text: str) -> bool:
    """They say how many pouches they use or sell per month / day / year ("हर महीने 300 pouches लगते हैं")."""
    for clause in _CLAUSES.split(_clean(text)):
        clause = _DEADLINE.sub(" ", clause or "")
        if _REGULAR.search(clause) and any(not _MEASURE.search(clause[m.end():]) for m in _RANGE.finditer(clause)):
            return True
    return False


LARGEST_CHECKED = 1000  # above this no rule depends on the number, so the patterns are enough


@lru_cache(maxsize=1024)
def numbers_said(text: str) -> tuple[NumberSaid, ...]:
    """Every number in the line that could be how many pieces they want: not a weight, a size, money, days, a phone
    number, an open end ("1000 से कम") or a number they turn down."""
    out: list[NumberSaid] = []
    for clause in _CLAUSES.split(_LISTED.sub(r"\1 से ", _clean(text))):
        clause = _DEADLINE.sub(" ", clause or "")
        ruled_out = any(rx.search(clause) for rx in (_REGULAR, _HABIT, _IT_IS_SO, _PACK, _WE_SAID, _ASKS_WHY, _DROPPED))
        for m in _RANGE.finditer(clause):
            before, after = clause[:m.start()], clause[m.end():]
            values = _values(m.group("first"), m.group("rest"))
            if (not values or max(values) < SMALLEST_PLAIN or max(values) >= 10_000_000
                    or _unknown_number(m.group(0), before)):
                continue
            if any(rx.search(after) for rx in (_MEASURE, _OPEN_END, _TOO_MUCH, _NOT_THIS)):
                continue
            if _LESS_MORE.search(before) or _NOT_BEFORE.search(before):
                continue
            pieces = Pieces(min(values), max(values))
            if pieces not in [n.pieces for n in out]:
                out.append(NumberSaid(pieces, m.group(0).strip(), ruled_out))
    return tuple(out)


def worth_checking(text: str) -> bool:
    """A number in this line can decide what she may say (our rules are about 1,000 pieces or fewer)."""
    return any(n.pieces.low <= LARGEST_CHECKED for n in numbers_said(text))


def combine(text: str, last: str, picked: NumberSaid | None, kind: str) -> OrderRead:
    """The patterns (pieces_said) and order_reader's answer (`picked`, `kind`) on one line. They fail in different ways, so
    a number counts when they agree, or when only order_reader sees an order and nothing in the sentence rules it out. When
    they disagree, nothing is decided."""
    ours = pieces_said(text, last)
    theirs = picked.pieces if picked else None
    types = {"none": None, "undecided": frozenset({"undecided"})}.get(kind, frozenset({kind}))
    if ours == theirs:
        return OrderRead(ours, None, types)
    if ours is None and picked and not picked.ruled_out:
        return OrderRead(theirs, None, types)
    return OrderRead(None, ours or theirs, types)


_DESIGNS = _rx(rf"{_B}(?P<n>{SPOKEN_NUMBER})\s*(?:(?:अलग[\s-]*अलग|अलग|different|separate)\s+)?(?:designs?|flavou?rs?|variants?|"
               r"skus?|डिज़ाइन|डिजाइन|फ्लेवर|वैरिएंट)")
_EACH = _rx(r"\beach\b|per\s+(?:design|flavou?r|variant|sku)|हर\s+(?:एक|design|डिज़ाइन|डिजाइन|flavou?r|फ्लेवर|variant|sku)|"
            r"एक\s+(?:design|डिज़ाइन|डिजाइन|flavou?r|फ्लेवर|variant|sku)\s+(?:के|का|में)|प्रति|पर\s+(?:design|sku|variant|flavou?r)|"
            r"दोनों\s+(?:designs?\s+|flavou?rs?\s+)?(?:के|में)\s+(?:अलग|\d+-\d+)")
_TOTAL = _rx(r"\btotal\b|टोटल|कुल(?![ऀ-ॣ])|मिला(?:कर|के)|combine|altogether|in\s+all|all\s+together|सब\s+मिला")


@lru_cache(maxsize=1024)
def designs_said(text: str) -> int | None:
    """How many designs / flavours / variants the customer named ("चार flavours", "2 designs"); None for none or a range."""
    for m in _DESIGNS.finditer(_clean(text)):
        numbers = spoken_numbers(re.split(r"[\s-]+", m.group("n")))
        if numbers and len(numbers) == 1:
            return numbers[0]
    return None


def per_design(text: str, pieces: Pieces) -> tuple[Pieces, int | None, bool]:
    """(pieces per design, the number of designs when they were divided, whether we know) for a quantity said with a
    number of designs: "दो designs, कुल 1200" is 600 each; "हर design के 600" is 600. "दो designs, 600 pieces" could be
    either, so the last value is False and she asks."""
    designs = designs_said(text)
    clean = _clean(text)
    if not designs or designs < 2 or _EACH.search(clean):
        return pieces, None, True
    if _TOTAL.search(clean):
        return Pieces(pieces.low // designs, pieces.high // designs), designs, True
    return pieces, designs, False


# ---------------------------------------------------------------- their numbers, said back
# "आपके 500 pieces के लिए ..." to a customer of 5,000 (500 was the size), "तीन सौ ग्राम" to one of 200 (practice calls,
# 2026-11-30). Our own facts name no weight, so a weight that isn't theirs is a mistake.
_SAID_AS_THEIRS = _rx(rf"(?P<pre>(?:आपके|आपकी|आपको|your|you\s+need)\s+(?:(?:लिए|कुल|total|लगभग|करीब|about|around)\s+)*)"
                      rf"(?P<n>{SPOKEN_NUMBER})(?P<post>\s*(?:{_PIECE}|{_POUCH}){_E})")
_FOR_PIECES = _rx(rf"(?P<pre>(?:\bfor\s+(?:your\s+)?)?)(?P<n>{SPOKEN_NUMBER})(?P<post>\s*(?:{_PIECE}|{_POUCH})(?:\s+के\s+लिए|{_E}))")
_WEIGHT = _rx(rf"(?P<n>{SPOKEN_NUMBER})\s*(?P<u>grams?|ग्राम|gm|kgs?|kilo|किलो|ml|एमएल|litres?|liters?|लीटर){_E}")


def _weight(m: re.Match) -> tuple[str, int] | None:
    """("g" or "ml", how many) for a weight or a volume ("आधा किलो" -> 500 g)."""
    values = spoken_values(re.split(r"[\s-]+", m.group("n")))
    unit = m.group("u").lower()
    if not values or len(values) != 1:
        return None
    thousands = unit.startswith(("kg", "kilo", "किलो", "lit", "लीटर"))
    return ("ml" if unit.startswith(("ml", "एमएल", "lit", "लीटर")) else "g"), int(round(values[0] * (1000 if thousands else 1)))


def right_numbers(sentence: str, pieces: Pieces | None, source: str, theirs: list[str], english: bool = False,
                  ours: frozenset[int] = frozenset()) -> str:
    """Her sentence with the customer's own quantity and size, when it gives one as theirs that they never said. `pieces`
    and `source`: their newest quantity and the line that said it; `theirs`: all their lines; `ours`: the numbers of our
    own rules. "पचास सौ pieces के लिए" (they said 500) is put right too when nobody has said that number."""
    out = sentence
    m = _SAID_AS_THEIRS.search(out)
    if m is None:
        m = _FOR_PIECES.search(out)
        if m and (m["pre"] or "लिए" in m["post"]):
            known = {n for t in theirs for x in _RANGE.finditer(_clean(t)) for n in _values(x["first"], x["rest"])}
            if set(spoken_numbers(re.split(r"[\s-]+", m.group("n"))) or ()) & (known | ours):
                m = None
        else:
            m = None
    if m and pieces and pieces.low == pieces.high and not out.rstrip().endswith(("?", "？")):
        right, said = pieces.low, spoken_numbers(re.split(r"[\s-]+", m.group("n")))
        counts = {n for t in theirs if (n := designs_said(t))}
        fine = {right} | {right * n for n in counts} | {right // n for n in counts}
        whole = bool(_EACH.search(_clean(source)) or _TOTAL.search(_clean(source)) or re.search(r"दोनों|तीनों|चारों", source))
        if said and len(said) == 1 and said[0] not in fine and not (whole and (said[0] % right == 0 or right % said[0] == 0)):
            number = f"{right:,}" if english else hindi_number(right)
            out = f"{out[:m.start('n')]}{number}{out[m.end('n'):]}"
    given = [(w, x.group(0)) for t in theirs for x in _WEIGHT.finditer(_clean(t)) if (w := _weight(x))]
    hers = [(w, x) for x in _WEIGHT.finditer(out) if (w := _weight(x))]
    if len({w for w, _ in given}) == 1 and len(hers) == 1 and hers[0][0] != given[0][0] and hers[0][0][0] == given[0][0][0]:
        x = hers[0][1]
        out = f"{out[:x.start()]}{given[0][1]}{out[x.end():]}"
    return out


# ---------------------------------------------------------------- the pouch type
# How people say each pouch type, also in everyday words: shop owners describe it ("टोंटी वाला", "खड़ा रहने वाला", "चेन वाला").
# In a practice call she took "टोंटी वाला" (a spout pouch, with a minimum of its own) for a 3-side seal pouch. Only words
# that can mean one type are here: "चारों तरफ से seal" could be two, so she asks. Which types have a minimum of their own
# is written in the MOQ & orders section (knowledge.special_types).
_WITH = r"(?:वाल[ाेी]|लग[ाेी]|लगी\s+हुई|लगा\s+हुआ)"
_NOT_A_POUCH = r"(?!\s+(?:बोतल|bottle|जार|jar|डिब्ब|डब्ब|box|can|container|glass))"
_TYPE_WORDS: dict[str, str] = {
    "sachet": r"sachets?|सैशे|सैचेट|सैशेट|साशे|सेशे|पुड़िया",
    "spout": (rf"spout(?:ed)?s?|स्पाउट|स्पाऊट|टोंटी|टोटी|टौंटी|टूंटी|(?:nozzles?|नोज़ल|नोजल|नॉज़ल|नल|ढक्कन|cap|कैप)\s+{_WITH}{_NOT_A_POUCH}|"
              rf"(?:pouch(?:es)?|पाउच)\s+(?:with|में|पे|पर)\s+(?:(?:a|an|एक)\s+)?(?:nozzle|नोज़ल|नोजल|cap|कैप|ढक्कन|टोंटी)"),
    "special shape": (r"(?:special|custom|unique|different|fancy|स्पेशल|कस्टम|अलग|यूनिक)[\s-]*(?:सी\s+|सा\s+)?(?:shaped?|शेप)(?:ed)?|"
                      r"(?!(?:which|what|किस|कौनसा|कौनसी|सा|सी|कोई|any|the|this|that|इस|उस|जिस|और|right|सही|अच्छ[ाेी]|a|an|pouch|पाउच|के|की|का)[\s-])"
                      r"[^\s,।]+[\s-](?:shaped?|शेप)\s+(?:में|(?:का\s+|की\s+|के\s+|वाला\s+)?(?:pouch(?:es)?|पाउच))|"
                      # "bone के shape वाली pouch", "आम के आकार में"
                      r"(?!(?:pouch(?:es)?|पाउच|packets?|पैकेट|bags?|product|design|logo|box|इस|उस|इसी|उसी|किस|किसी|आप|same|अपने|हमारे|मेरे|"
                      r"right|सही)\s)[^\s,।]+\s+(?:के|की)\s+(?:shape|शेप|आकार)\s+(?:वाल[ाेी]|में|की|का|के|जैस[ाेी])"),
    "center seal": (r"cent(?:er|re)[\s-]*seal(?:ed)?|सेंटर\s*सील|(?:back|बैक)[\s-]*(?:seal(?:ed)?|सील)|pillow\s*(?:pack|pouch|bag|type)|पिलो\s*(?:पैक|पाउच)|"
                    r"(?:बीच|पीछे)\s+(?:में\s+|से\s+)?(?:seal|सील|जोड़|joint|जॉइंट)(?!\s+(?:खुल|टूट|फट|निकल|leak|लीक))"),
    "standup": (rf"stand(?:ing)?[\s-]*up|standup|स्टैंड\s*अप|स्टेंड\s*अप|doy\s?pack|डोय\s?पैक|stand(?:ing)?\s+(?:pouch(?:es)?|पाउच|{_WITH})|"
                rf"(?:स्टैंड|स्टेंड|स्टैंडिंग)\s+(?:pouch(?:es)?|पाउच|{_WITH})|खड़[ाेी]\s+(?:(?:रहने|होने)\s+{_WITH}|रहत[ाेी]|(?:रह|हो)\s+(?:सक|जा)\S*|"
                r"pouch(?:es)?|पाउच|packets?|पैकेट)"),
    "3-side seal": (r"(?:3|three|तीन|थ्री)[\s-]*(?:side|साइड)|(?:3|तीन|तीनों)\s+(?:तरफ|तरफ़|ओर)\s+(?:से\s+)?(?:seal|सील|बंद|pack|पैक)"),
    # "the boxy kind, with a seal on all four corners", "चारों कोनों पर seal" (four sides could also be a flat pouch)
    "quad seal": (r"quad(?:[\s-]*seal)?|क्वाड(?:\s*सील)?|(?:four|4)[\s-]*corner(?:s|ed)?[\s-]*(?:seal(?:ed)?|सील)|"
                  r"seal(?:ed|s)?\s+(?:[a-z]+\s+){0,4}?(?:four|4)\s+corners?|(?:चारों|चार|4)\s+(?:कोनों|कोने|corners?)\s+(?:पर\s+|पे\s+|में\s+|"
                  r"से\s+)?(?:seal|सील|जोड़)"),
    "zipper": (rf"zip(?:per)?(?:\s?lock)?|ज़िपर|जिपर|ज़िप(?:\s?लॉक)?|जिप(?:\s?लॉक)?|(?:chain|चेन|चैन)\s+{_WITH}|re-?seal(?:able)|"
               r"re-?clos(?:e)?able|(?:दोबारा|वापस)\s+बंद\s+(?:हो|कर)"),
    "vacuum": r"vacuum|वैक्यूम|high[\s-]*barrier",
    "flat bottom": r"flat[\s-]*bottom|फ्लैट\s*बॉटम|box[\s-]*(?:type\s+|bottom\s+)?pouch(?:es)?|box\s+bottom",
    "other": r"retort|रिटॉर्ट|(?:side|साइड)\s+(?:gusset|गसेट)|(?:four|4|चार|चारों)[\s-]*(?:side|साइड|तरफ|तरफ़)",
}
_TYPES = {name: _rx(rf"{_B}(?:{words}){_E}") for name, words in _TYPE_WORDS.items()}
# a question about what a type is names it without wanting it
_ABOUT_TYPE = _rx(r"क्या\s+(?:होता|होती|होते|है)|मतलब\s+क्या|का\s+मतलब|किस(?:को|े)\s+(?:बोलत|कहत)|फ़र्क|फर्क|अंतर|difference|what\s+(?:is|are)|what's|कैस[ाीे]\s+(?:होत|दिख)|"
                  r"meaning|explain|समझा|compare|versus|\bvs\b|which\s+(?:one|is\s+better)|कौन\s*(?:सा|सी)\s+(?:better|अच्छा|सही|बेहतर)")
_NOT_TYPE = _rx(r"^(?:\s*(?:pouch(?:es)?|पाउच|bags?|packets?|पैकेट|seal(?:ed)?|सील|up|lock|वाल[ाेी]|लग[ाेी]|हुआ|हुई|तो|भी|में|type|टाइप|packaging))*\s*"
                r"(?:(?:मुझे|हमें|मेरे\s+को|मैं|हम)\s+)?"
                rf"(?:(?:नहीं|नही|मत|nahi){_E}(?!\s*(?:हो|कर\s*स|बन(?!व|ान)|मिल|दे\s*स))|की\s+जगह|के\s+बजाय|के\s+बदले|छोड़|"
                r"(?:रहने|जाने)\s+(?:दो|दे|दीजिए|दीजिये|दें)|cancel|कैंसिल|"
                r"isn'?t\s+(?:what|needed)|(?:is\s+)?not\s+(?:needed|required|for\s+(?:me|us)))")
_SWITCH = _rx(r"(?:switch|shift|change|move|moving|switching|shifting|changing)\s+(?:over\s+)?to\s")
_NOT_TYPE_BEFORE = _rx(r"(?:\bnot|\bno|without|instead\s+of|rather\s+than|don'?t\s+(?:need|want)|do\s+not\s+(?:need|want)|n't\s+"
                       r"(?:need|want|looking\s+for)|not\s+looking\s+for)\s+(?:(?:a|an|the|any)\s+)?$")

@lru_cache(maxsize=4096)
def _marks(text: str) -> tuple[tuple[str, bool], ...]:
    """Every pouch type the line talks about, by its last mention: wanted (True) or turned down (False). "पीछे जोड़ वाला
    ... पर वो रहने दीजिए, जो खड़ी रहती है वो कर दीजिए" names two and wants one."""
    out: dict[str, bool] = {}
    for clause in _CLAUSES.split(_clean(text)):
        if not clause:
            continue
        switch = _SWITCH.search(clause)  # "our quad seal bags burst, so we want to switch to center seal"
        start = switch.end() if switch else 0
        if switch:
            out = {name: wanted for name, wanted in out.items() if not wanted}
        wants = not any(rx.search(clause[start:]) for rx in (_ABOUT_TYPE, _HABIT, _DROPPED, _WE_SAID))
        is_so = bool(_IT_IS_SO.search(clause[start:]))
        for at, name, end in sorted((m.start(), name, m.end()) for name, rx in _TYPES.items() for m in rx.finditer(clause)):
            if _NOT_TYPE.search(clause[end:]) or _NOT_TYPE_BEFORE.search(clause[:at]):
                out[name] = False
            elif wants and at >= start and not (is_so and (_THE_OLD_ONE.search(clause) or not _WHICH.search(clause[:at]))):
                out[name] = True
    return tuple(out.items())


@lru_cache(maxsize=4096)
def types_named(text: str) -> frozenset[str]:
    """Every pouch type the words name without turning it down (names from _TYPE_WORDS)."""
    out = {name for name, wanted in _marks(text) if wanted}
    if len(out) > 1:
        out.discard("zipper")       # "a standup pouch with a zipper"
        if "spout" in out:
            out.discard("standup")  # "a stand-up spout pouch" is a spout pouch
    return frozenset(out)


@lru_cache(maxsize=4096)
def types_refused(text: str) -> frozenset[str]:
    """Every pouch type the words turn down ("center seal नहीं चाहिए", "instead of a standup pouch")."""
    return frozenset(name for name, wanted in _marks(text) if not wanted)


@lru_cache(maxsize=4096)
def types_mentioned(text: str) -> frozenset[str]:
    """Every pouch type the words mention at all, wanted or not (hearing.py: which types have come up on this call)."""
    clean = _clean(text)
    return frozenset(name for name, rx in _TYPES.items() if rx.search(clean))


_SUGGESTS = _rx(r"best|अच्छ[ाेी]\s+रह|सही\s+रह|ठीक\s+रह|बढ़िया\s+रह|suit|recommend|suggest|good\s+(?:for|choice|option)|बेहतर|"
                r"great\s+(?:for|choice|option)|works?\s+well|ideal|perfect")


@lru_cache(maxsize=4096)
def suggested_types(agent_text: str) -> frozenset[str]:
    """The pouch types Heer suggested in what she said (empty when she suggested none)."""
    return types_named(agent_text) if _SUGGESTS.search(_clean(agent_text)) else frozenset()


class OrderSoFar(NamedTuple):
    pieces: Pieces | None            # the newest order size they stated
    source: str                      # the line that stated it (its designs count decides "per design")
    types: frozenset[str]            # the type(s) they want, else the ones Heer last suggested
    new_pieces: bool                 # stated in this very line
    types_before: frozenset[str]     # the type(s) before this line
    unclear: Pieces | None           # this line's number, when its two readings disagree


def order_so_far(history: list[dict[str, Any]], text: str, *, skip=lambda t: False,
                 reads: dict[tuple[str, str], OrderRead] | None = None) -> OrderSoFar:
    """What the call says about their order: the newest quantity and pouch type, from every line of theirs up to and
    including `text`. `history` is the conversation before `text`; `skip` says which of their lines were misheard;
    `reads` holds the lines that were read twice (combine), by (their line, what Heer had said before it)."""
    def read(line: str, before: str) -> tuple[Pieces | None, frozenset[str], Pieces | None]:
        twice = (reads or {}).get((line, before))
        if twice is None:
            return pieces_said(line, before), types_named(line), None
        return twice.pieces, types_named(line) if twice.types is None else twice.types, twice.unclear

    pieces: Pieces | None = None
    source, last, suggested, wanted = "", "", frozenset(), frozenset()
    for m in history:
        said = str(m.get("content") or "")
        if m.get("role") == "assistant":
            last = said
            suggested = suggested_types(said) or suggested
        elif m.get("role") == "user" and not skip(said):
            got, kinds, _ = read(said, last)
            if got:
                pieces, source = got, said
            no = types_refused(said)  # what they turn down isn't wanted any more, nor is Heer's suggestion
            wanted, suggested = kinds or wanted - no, suggested - no
    before = wanted or suggested
    if skip(text):
        return OrderSoFar(pieces, source, before, False, before, None)
    now, kinds, unclear = read(text, last)
    no = types_refused(text)
    types = kinds or wanted - no or suggested - no
    return OrderSoFar(now or pieces, text if now else source, types, bool(now), before, unclear)
