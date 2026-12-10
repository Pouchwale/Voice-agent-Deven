"""What a customer line asks or tells: topic detectors and the turn notes they lead to.

Moved unchanged out of session.py (SUPER wave 3, step 1); session.py imports these names back.
"""
from __future__ import annotations

import functools
import re
import unicodedata
from typing import Any

from .endings import bye_to_somebody_else, is_goodbye, wants_to_stop, without_asked_it
from .knowledge import exact_address, moq_rule, pin_code, special_types
from .numbers import SPOKEN_NUMBER
from .order_size import numbers_said, order_so_far, OrderRead, OrderSoFar, per_design, says_regular_volume, types_named
from .prompts import (ACK_WORDS, address_note, asks_for_less_note, designs_unclear_note, KIT_ALREADY_OFFERED,
    known_quantity_note, language_request, LOCATION_NOTE, minimum_note, misheard_note, quantity_note,
    regular_volume_note, special_type_note, special_type_reminder, unclear_quantity_note)
from .session_words import _ends_a_sentence, _norm_words, is_backchannel


# "The customer asked us something" (asks_for_info): they get the answer and then time to react to it.
_ASK_WORDS = {"क्या", "कितना", "कितनी", "कितने", "कौन", "कौनसा", "कौनसी", "कौनसे", "कैसे", "कैसा", "कैसी", "कब", "कहाँ",
              "कहां", "क्यों", "किस", "किसका", "किसकी", "किसके", "kya", "kitna", "kitni", "kitne", "kaise", "kab", "kahan",
              "kaun", "kyun", "what", "which", "where", "when", "why", "who", "how"}

_ASK_STARTS = {"can", "could", "do", "does", "is", "are", "will", "would", "did"}

_ASK_TOPICS = {"rate", "price", "cost", "moq", "रेट", "प्राइस"}  # "Rate?" is a question in one word

_ASK_PHRASES = ("बताओ", "बताइए", "बताइये", "बता दो", "बता दीजिए", "बता दीजिये", "बता दें", "बता सकते", "बता सकती", "बताना",
                "बताएंगे", "बताएँगे", "समझाओ", "समझाइए", "समझा दो", "suggest", "recommend", "explain", "tell me",
                "like to understand", "like to know", "want to know", "दे दो", "दे दीजिए", "दे दीजिये", "जानना है", "जानना था", "जानना चाहता",
                "जानना चाहती", "पूछना है", "पूछना था")

_CAN_YOU = re.compile(r"(सकते|सकती) (हैं|हो)")

_SAY_AGAIN = re.compile(r"(फिर से|दोबारा) (बोल|कह)|repeat|क्या (बोल|कह)|say (that|it) again")

# on their own these only invite the agent to speak ("हाँ जी बताइए") or ask to hear it again ("क्या? फिर से")
_GO_AHEAD_WORDS = {"हाँ", "हां", "हा", "जी", "ज़रूर", "जरूर", "बिल्कुल", "ठीक", "है", "तो", "अच्छा", "बोलिए", "बोलिये", "बोलो",
                   "बताइए", "बताइये", "बताओ", "सर", "sir", "madam", "मैडम", "ok", "okay", "yes", "हम्म", "आप", "अब", "चलो",
                   "please", "tell", "me"}

_SAY_AGAIN_WORDS = {"क्या", "बोला", "बोले", "बोली", "कहा", "सुनाई", "नहीं", "दिया", "आया", "हेलो", "hello", "हैलो", "फिर", "से",
                    "दोबारा", "आपने", "what", "sorry", "जी", "हाँ", "हां", "बोलिए", "है", "आवाज़", "आवाज", "आ", "रही"}

# What only a person can commit to (needs_expert): she never says a number or a promise about these.
_PRICE_WORDS = {"rate", "rates", "price", "prices", "pricing", "cost", "costing", "quote", "quotation", "discount", "budget",
                "total", "रेट", "प्राइस", "कीमत", "दाम", "भाव", "डिस्काउंट", "छूट", "कोटेशन", "बजट", "टोटल"}

_PRICE_PHRASES = ("कितने का", "कितने में", "का पड़ेगा", "में पड़ेगा", "how much is", "how much for", "how much does",
                  # a better rate for more pieces (the team, 2026-11-30: never yes or no, our expert tells them)
                  "सस्ता", "सस्ते", "सस्ती", "cheaper", "better deal", "कम में मिल", "कम कर दोगे", "कम करोगे",
                  "estimate", "एस्टीमेट", "खर्चा", "कितना खर्च", "क्या लगेगा", "कितने पैसे", "कितना पैसा", "what will it cost")

_EXPERT_WORDS = {
    # exact size and specs
    "size", "sizes", "dimension", "dimensions", "micron", "microns", "thickness", "gsm", "inch", "inches", "cm", "mm",
    "capacity", "length", "width", "height", "साइज़", "साइज", "डायमेंशन", "माइक्रोन", "मोटाई", "जीएसएम", "इंच", "सेंटीमीटर",
    "कैपेसिटी", "लंबाई", "चौड़ाई", "ऊंचाई",
    # firm promises (delivery time is in the Knowledge base since 2026-11-30: she says the usual time herself)
    "payment", "payments", "advance", "credit", "cod", "cash", "emi", "upi",
    "cheque", "neft", "पेमेंट", "एडवांस", "क्रेडिट", "कैश",
    # company facts we were not given (where we are, visits and export are in the Knowledge base since 2026-11-30)
    "machine", "machines", "machinery", "मशीनरी", "policy", "policies", "पॉलिसी", "client", "clients", "gst", "invoice", "bill", "turnover", "employees",
    "मशीन", "मशीनें", "क्लाइंट", "क्लाइंट्स", "जीएसटी", "बिल",
    # things only the team can do after the call
    "whatsapp", "catalogue", "catalog", "brochure", "व्हाट्सएप", "कैटलॉग", "ब्रोशर",
    # complex or unusual work
    "compostable", "biodegradable", "recyclable", "fda", "bis", "halal", "कम्पोस्टेबल", "बायोडिग्रेडेबल", "रिसाइकिल",
}

# Delivery days ("कितने दिन में", "कब तक दे दोगे"), colours and where we ship are answered from the Knowledge base since
# 2026-11-30 (the usual time, said as "usually"); years, grams, sending things and big brands still go to the expert.
_EXPERT_PHRASES = ("कितने साल", "कितनी पुरानी", "कितना पुराना", "कब से", "कितने gram",
                   "कितना gram", "भेज दो", "भेज दीजिए", "भेज देना", "भेज दें",
                   "send me", "भेज सकते", "भेज सकती", "भिजवा", "कितना बड़ा", "कितनी बड़ी", "कितने बड़े", "how big",
                   "कितने लोग", "कितने employees", "बड़ी companies", "बड़े brands", "किन companies", "किन brands",
                   "which companies", "which brands", "raw material", "रॉ मटेरियल", "per sku", "पर sku", "combine", "child-resistant", "child resistant", "eco-friendly", "how old", "how many years",
                   # (a blind practice call: "eco-friendly lamination भी available है", which we were never told)
                   "eco friendly", "ecofriendly", "environment friendly", "environment-friendly", "environmental friendly",
                   "environmentally friendly", "sustainable", "पर्यावरण", "इको फ्रेंडली", "ईको फ्रेंडली")

_KIT_WORDS = {"sample", "samples", "kit", "shipping", "सैंपल", "किट", "शिपिंग"}  # the kit's charge is in the knowledge

_TEAM_WORDS = {"team", "टीम", "expert", "experts", "एक्सपर्ट"}

# "सब आपकी team करेगी तो आप क्या करेंगे": tired of being sent to the team, they want HER answer
_PUSH_BACK = re.compile(r"(?:तो|फिर) (?:आप|तुम) क्या (?:कर|बता)|(?:आप|तुम) (?:ही|ख.?ुद) (?:बता|कुछ)"
                        r"|सब (?:कुछ )?(?:आपकी |आपके |तुम्हारी |तुम्हारे )?(?:team|टीम|expert|एक्सपर्ट)"
                        r"|(?:बार[- ]बार|हर बार|हर बात).*(?:team|टीम|expert|एक्सपर्ट)(?: की बात|.{0,12}(?:बोल|कह))"
                        r"|(?:team|टीम) (?:team|टीम)|(?:team|टीम|expert|एक्सपर्ट) को छोड"
                        r"|keep (?:saying|telling)|then what do you|what do you do then|you tell me", re.IGNORECASE)

# Asking for a person or a booked time: she can't connect the call, our expert calls them (call 68)
_WANTS_EXPERT = re.compile(
    r"(?:expert|एक्सपर्ट|team|टीम|sales|senior|manager|मैनेजर|किसी).{0,30}connect|connect.{0,20}(?:expert|एक्सपर्ट|team|टीम|sales)"
    r"|(?:call|कॉल).{0,12}(?:transfer|ट्रांसफर)|(?:meeting|मीटिंग) *(?:schedule|शेड्यूल|fix|फिक्स|set|सेट|रख|करवा|करा)"
    r"|schedule|शेड्यूल|sales *person"
    r"|(?:expert|एक्सपर्ट|senior|manager|मैनेजर|इंसान|human) *(?:से|के साथ) *बात"
    r"|(?:आपकी|आपके|तुम्हारी|तुम्हारे|your) +(?:[^ ]+ +)?(?:team|टीम) *(?:से|के साथ) *बात"
    r"|(?:talk|speak) +(?:to|with) +(?:your|an? +(?:expert|person|human)|someone|the +team|the +expert)", re.IGNORECASE)

_SAYS_A_TIME = re.compile(unicodedata.normalize("NFC",
    r"[0-9]{1,2}(?::[0-9]{2})? *(?:बजे|baje|(?:am|pm|a[.]m|p[.]m|o'?clock)(?![a-z]))"
    r"|(?:एक|दो|तीन|चार|पाँच|पांच|छह|छः|सात|आठ|नौ|दस|ग्यारह|बारह|डेढ़|ढाई) *बजे"
    r"|(?:सुबह|दोपहर|शाम) +(?:को +|के +|में +)?(?:(?:साढ़े|सवा|पौने) +)?(?:एक|दो|तीन|चार|पाँच|पांच|छह|छः|सात|आठ|नौ|दस|ग्यारह|बारह|"
    r"[0-9]{1,2}(?::[0-9]{2})?)(?: +(?:तीस|पंद्रह|पैंतालीस|30|15|45))?(?= +(?:को|तक|के|पे|पर|call|कॉल|phone|फ़ोन|फोन|बात)| *[,।.!?]| *$)"
    r"|(?<![a-z])at +[0-9]{1,2}(?![0-9])"), re.IGNORECASE)

_CALL_ME = re.compile(unicodedata.normalize("NFC", r"(?:call|कॉल|phone|फ़ोन|फोन) *(?:कर|लगा|me(?![a-z]))"), re.IGNORECASE)

# What we make is said once in a call (calls 68-70: it was added to nearly every answer)
_PITCH_STARTS = ("हम ", "और हम ", "साथ ही हम ", "हमारी company ", "हमारी कंपनी ", "we ", "and we ", "our company ",
                 "pouchwale ", "pouch wale ", "पाउचवाले ", "पाउच वाले ")

_PITCH_WHAT = ("pouch", "पाउच", "packet", "पैकेट", "packaging", "पैकेजिंग")

_PITCH_MADE = ("बनाते", "बनाती", "make", "manufacture", "produce")

_ASKS_WHAT_WE_MAKE = re.compile(
    r"(?:क्या|कौन|किस).{0,40}(?:बनाते|बनाती|बनता|बनती|pack करते)|(?:बनाते|बनाती)[^?]{0,12}[?]"
    r"|क्या +(?:काम +)?(?:करते|करती)|service|सर्विस"
    r"|(?:what|which)(?: all| kind| type)?.{0,30}(?:make|sell|offer|produce|do you do)", re.IGNORECASE)

_ASKS_OUR_NAME = re.compile(r"(?:आपके|आपकी|आपका|तुम्हारे|तुम्हारी|तुम्हारा|your) +(?:[^ ]+ +)?(?:company|कंपनी|कम्पनी|brand|ब्रांड|ब्रैंड)"
                            r"(?:'s)?(?: +का| +की| +के)? +(?:नाम|name)"
                            # "आपका कुछ नाम तो होगा ना? एक packaging company थोड़ी ना नाम होता है" (call 104, 2026-12-01)
                            r"|(?:आपका|आपकी|आपके|तुम्हारा) +(?:[^ ]+ +){0,2}?(?:नाम|name) +(?:तो +|भी +)?(?:होगा|होना)", re.IGNORECASE)

_SLOW_DOWN = re.compile(
    r"धीरे[- ]*(?:धीरे)?\s*(?:से)?\s*(?:बोल|बात|बता|समझा|कहि)|आराम\s*से\s*(?:बोल|बात|बता)"
    r"|slow(?:ly)?\s*(?:बोल|बात|बता|speak|talk|down|please)|(?:speak|talk)\s+(?:more\s+)?slow"
    r"|speed\s.{0,25}(?:fast|ज़्यादा|ज्यादा|तेज़|तेज|कम\s*कर)|(?:बहुत|ज़्यादा|ज्यादा|इतना)\s*(?:fast|तेज़|तेज)\s*(?:बोल|बात)"
    r"|(?:जल्दी\s*जल्दी|इतना\s*जल्दी|इतनी\s*जल्दी)\s*(?:मत\s*|ना\s*)?(?:बोल|बात)|too\s+fast", re.IGNORECASE)

def asks_to_slow_down(text: str) -> bool:
    """They want her slower ("धीरे बोलिए", "आपकी speed बहुत fast है"), not just said again ("फिर से बोलिए")."""
    return bool(_SLOW_DOWN.search(text))

_NEEDS_SOMETHING = re.compile(unicodedata.normalize("NFC",
    r"चाहिए|चाहिये|लेन[ाे]\s+(?:है|हैं|था)|बनवान|बनाना\s+(?:है|था)|जानना|पूछना|order|ऑर्डर|enquiry|inquiry|इन्क्वायरी|quotation|"
    r"(?:call|कॉल|फ़ोन|फोन)\s+(?:आय|आई|किय|मिस)|missed\s+call|\b(?:need|want|looking\s+for|require)\b|"
    r"(?:^|\s)(?:बोलो|बोलिए|बोलिये|बताओ|बताइए|बताइये)(?:\s|[।.!?,]|$)|सुन\s+रह|go\s+ahead|tell\s+me"), re.IGNORECASE)

_WHO_IS_IT = re.compile(r"कौन\s+(?:बोल|हो|हैं|है|से)|कहाँ\s+से\s+(?:बोल|हो|हैं)|who\s+(?:is|are|am)\b|who's", re.IGNORECASE)

def clear_at_the_start(text: str) -> bool:
    """Words said over her greeting that need an answer all the same: they ask for something, say what they need, tell
    her to go ahead, or want to stop. "कौन बोल रहा है?" doesn't: her greeting says who she is."""
    if wants_to_stop(text):
        return True
    if _WHO_IS_IT.search(text) and len(_norm_words(text)) <= 6:
        return False
    return asks_for_info(text) or bool(_NEEDS_SOMETHING.search(text)) or bool(types_named(text))

_RHETORICAL = re.compile(unicodedata.normalize("NFC", r"(?:जानकर|जान\s+(?:के|कर)|पूछकर|पूछ\s+(?:के|कर)|बताकर|बता\s+(?:के|कर))\s+क्या\s+"
                                                      r"(?:कर(?:ोगी|ोगे|ेंगी|ेंगे|ना)|होगा|मिलेगा)"), re.IGNORECASE)

def asks_for_info(text: str) -> bool:
    """The customer is asking us for something: a fact, a suggestion, an explanation ("आपका MOQ कितना है", "location
    बता दो", "आप suggest करो"). Not an acknowledgement, not "हाँ जी बताइए" (go ahead), not "क्या? फिर से बोलिए" or a
    language request: after those the agent's own question still stands."""
    if bye_to_somebody_else(text):
        return False  # "bye बेटा, पानी की bottle ले ली ना? ... हाँ sorry, आप बोलिए" asks a child
    t = _RHETORICAL.sub(" ", without_asked_it(text)).strip()  # "बस यही पूछना था", "नाम जानकर क्या करोगी" ask nothing
    words = _norm_words(t)
    if (not words or is_backchannel(t) or all(w in _GO_AHEAD_WORDS for w in words)
            or all(w in _SAY_AGAIN_WORDS for w in words)):
        return False
    low = t.lower()
    if pushes_back_on_team(t):
        return True  # wants an answer, even with no question word
    if language_request(t) or _SAY_AGAIN.search(low):
        return False
    if any(p in low for p in _ASK_PHRASES) or ("आप" in words and _CAN_YOU.search(low)):
        return True
    if "चाहिए" in words and _ASK_TOPICS.intersection(words):
        return True  # "मुझे rate चाहिए"
    # speech recognition also puts "?" on a short answer ("Omix Foods?"): alone it needs a real sentence
    if t.endswith(("?", "？")) and (len(words) >= 3 or _ASK_TOPICS.intersection(words) or _ASK_WORDS.intersection(words)):
        return True
    if "पता नहीं" in t:
        return False  # "पता नहीं कितना चाहिए होगा" answers our question
    if any(len(_norm_words(q)) >= WHOLE_QUESTION_WORDS for q in re.findall(r"[^।.?!？]+[?？]", t)):
        return True  # a question with more after it ("... eco-friendly option भी होता है? हमें वही चाहिए।")
    return bool(_ASK_WORDS.intersection(words)) or words[0] in _ASK_STARTS

WHOLE_QUESTION_WORDS = 5  # (the recogniser puts "?" on short pieces too: "ठीक है ना? Bye.")

def needs_expert(text: str) -> bool:
    """A question only a person can commit to: a price (also whether more pieces cost less), an exact size or spec,
    payment terms, complex custom work, why our minimum is what it is, or a fact about our company the knowledge doesn't
    have. Everything else about packaging she answers herself. The sample kit's own charge, payment and sending are in the
    Knowledge base; a kit word in a question about the order ("sample के बाद 5000 pieces का rate?") changes nothing."""
    words = set(_norm_words(text))
    low = text.lower()
    asked = words & _EXPERT_WORDS
    phrases = {p for p in _EXPERT_PHRASES if p in low}
    # "quote कब तक मिलेगा?" asks WHEN, not how much: the call's team-time line answers it (today / next working day)
    price = any(p in low for p in _PRICE_PHRASES) or (bool(words & _PRICE_WORDS) and not _ASKS_WHEN.search(low))
    if asks_gst(text):  # ("order के total में GST जुड़ा है?" asks about GST, not the total)
        asked -= _GST_WORDS
        price = price and bool((words - {"total", "टोटल"}) & _PRICE_WORDS or any(p in low for p in _PRICE_PHRASES))
    if words & _KIT_WORDS and not _ABOUT_THE_ORDER.search(_KIT_ORDER.sub(" ", low)):
        asked -= _KIT_PAYMENT
        phrases -= _KIT_SENDING
        price = False
    elif price and _ONE_TIME_CHARGE.search(low):  # "development cost लगेगी?": the MOQ & orders section says none
        rest = _ONE_TIME_CHARGE.sub(" ", low)
        price = any(p in rest for p in _PRICE_PHRASES) or bool(set(_norm_words(rest)) & _PRICE_WORDS)
    return bool(asked or phrases or price) or asks_why_minimum(text) or bool(_ABOUT_OUR_WORK.search(low))

# how much we can make, and who we make for (facts we weren't given)
_ABOUT_OUR_WORK = re.compile(
    r"(?:आपकी|आपका|आप|तुम्हारी|your|you)\b.{0,40}(?:production|प्रोडक्शन|बना\s+(?:लेत|पात))|कितने\s+(?:\S+\s+)?(?:pouch|पाउच|pieces)\s+बना\s+(?:लेत|पात)|"
    r"(?:brands?|companies|company|कंपनी|customers?|clients?)\b.{0,40}(?:आपसे|आपके\s+(?:साथ|यहाँ|यहां|पास)\s+(?:से\s+)?(?:बनवा|काम)|with\s+you|from\s+you)"
    r".{0,25}(?:बनवा|लेत|लेता|काम|work|buy|order)", re.IGNORECASE)

_KIT_PAYMENT = {"payment", "payments", "upi", "cod", "cash", "पेमेंट", "कैश", "whatsapp", "व्हाट्सएप"}

_KIT_SENDING = {p for p in _EXPERT_PHRASES if p.startswith(("भेज", "भिजवा", "send me"))}

# "sample kit order करना है" is about the kit; an order, pieces, a bulk rate or a price of the pouch is not
_KIT_ORDER = re.compile(r"(?:sample\s+|सैंपल\s+)?(?:kit|किट|samples?|सैंपल)\s+(?:(?:का|को|भी|के\s+लिए)\s+)?(?:order|ऑर्डर)"
                        r"|(?:order|ऑर्डर)\s+(?:(?:a|the|your|one)\s+)?(?:free\s+)?(?:sample|kit)", re.IGNORECASE)

_ABOUT_THE_ORDER = re.compile(
    r"order|ऑर्डर|bulk|बल्क|pieces?|पीस|\bpcs\b|quantity|क्वांटिटी|हज़ार|हजार|लाख|thousand|lakh|(?<!\d)(?!199(?!\d))\d[\d,]{2,}"
    r"|(?<!sample )(?<!सैंपल )(?:pouch(?:es)?|पाउच|packets?|पैकेट)\s+(?:का|की|के)\s+(?:\S+\s+)?(?:rate|price|cost|रेट|प्राइस|दाम|भाव)"
    r"|(?:rate|price|cost)s?\s+(?:of|for)\s+(?:the\s+|a\s+|your\s+)?(?:pouch|order|printed|custom)", re.IGNORECASE)

_ONE_TIME_CHARGE = re.compile(
    r"(?:development|डेवलपमेंट|cylinder|सिलेंडर|plates?|प्लेट|set[- ]?up|सेटअप|one[- ]time|tooling|proof)\s+"
    r"(?:(?:का|की|के|extra|कोई|any|वगैरह|अलग|से|separate)\s+)*(?:charges?|cost|costs|costing|चार्ज|खर्च[ाे]?|fees?|price|rate)", re.IGNORECASE)

_GST_WORDS = {"gst", "जीएसटी", "bill", "बिल"}

_GST = re.compile(r"(?<![a-z])gst(?![a-z])|जीएसटी", re.IGNORECASE)

# how much GST, invoices and tax credit stay with the expert ("GST bill मिलेगा?" got "हाँ, मिलेगा" in 3 of 3)
_GST_DETAIL = re.compile(
    r"कितन|how\s+much|percent|परसेंट|प्रतिशत|%|\brate|रेट|slab|invoice|इनवॉइस|input|credit|\bitc\b|return|refund|number|नंबर|"
    r"regist|certificate|(?:gst|जीएसटी|tax|पक्का|proper)\s+(?:(?:का|वाला|की|wala)\s+)?(?:bill|बिल)(?!\s+(?:के|की|में))|"
    r"(?:bill|बिल)\s+(?:\S+\s+){0,2}?(?:मिल|दोगे|देंगे|देते|दे\s+द|चाहिए|भेज|बना|copy|issue|provide)", re.IGNORECASE)

def asks_gst_detail(text: str) -> bool:
    """A GST bill or invoice, its percentage, or tax credit, and no other price: with the general hand-over note she filled
    in the rest herself ("sample kit में GST केवल shipping charge पर लगता है")."""
    rest = _GST.sub(" ", text.lower())
    return (bool(_GST.search(text)) and not asks_gst(text) and bool(_GST_PAPERS.search(text))
            and not any(p in rest for p in _PRICE_PHRASES)
            and not set(_norm_words(rest)) & (_PRICE_WORDS - {"rate", "rates", "रेट", "total", "टोटल"}))

_GST_PAPERS = re.compile(
    r"invoice|इनवॉइस|bill|बिल|input|credit|\bitc\b|percent|परसेंट|प्रतिशत|%|slab|return|refund|rate\s+of\s+gst|"
    r"(?:gst|जीएसटी)\s+(?:का\s+|की\s+)?(?:rate|रेट)", re.IGNORECASE)

def asks_gst(text: str) -> bool:
    """GST on the order or the kit, in general ("GST अलग से लगेगा?"): the MOQ & orders section answers it."""
    return bool(_GST.search(text)) and not _GST_DETAIL.search(text)

_MINIMUM = re.compile(r"\bmoq\b|एमओक्यू|minimum|मिनिमम|(?:कम\s+से|सबसे)\s+कम\s+(?:\S+\s+)?कितन|"
                      r"(?:least|smallest)\s+(?:\S+\s+)?(?:quantity|number|order)", re.IGNORECASE)

_WHY = re.compile(r"(?<!\w)(?:क्यों|क्यूँ|क्यूं|किसलिए|किस\s+वजह|why|reason|वजह|कारण)(?!\w)", re.IGNORECASE)

def asks_why_minimum(text: str) -> bool:
    """"MOQ इतना ज़्यादा क्यों है?", "why 1000?": we weren't given the reason, so our expert explains (she invented one in 6
    of 8 replies, and on call 99)."""
    return bool(_WHY.search(text)) and bool(
        _MINIMUM.search(text) or re.search(r"हज़ार|हजार|1,?000|thousand", text, re.IGNORECASE))

_A_COLOUR = (r"(?:colou?rs?|कलर|रंग|shades?|शेड|pantone|पैंटोन|\b(?:red|green|blue|yellow|orange|purple|pink|brown|maroon|golden|"
             r"black|white)\b|लाल|हर[ाेी]|नील[ाेी]|पील[ाेी]|नारंगी|केसरिया|गुलाबी|बैंगनी|भूर[ाेी])")

_COLOUR_LIKE = r"(?:match|मैच|same|सेम|exact|identical|वही|वैसा|जैसा|उसी|copy|कॉपी|how\s+close|अलग\s+तो|फर्क\s+तो|वाला\s+(?:\S+\s+)?ही)"

_COLOUR_MATCH = re.compile(
    rf"(?=.*{_A_COLOUR})(?=.*{_COLOUR_LIKE})(?=.*(?:colou?r|कलर|रंग|shade|शेड|pantone|पैंटोन|print|प्रिंट|छप|pouch|पाउच))|"
    r"(?:colou?rs?|कलर|रंग|shades?|शेड|pantone|पैंटोन).{0,60}?(?:match|मैच|same|सेम|exact|वही|वैसा|जैसा|मिल\s*(?:जाए|पाए)|equal)"
    r"|(?:उसी|इसी|same|सेम)\s+(?:\S+\s+)?(?:colou?rs?|कलर|रंग|shades?|शेड)"
    r"|(?:match|मैच|same|सेम|exact|वही|वैसा).{0,40}?(?:colou?rs?|कलर|रंग|shades?|शेड|pantone|पैंटोन)", re.IGNORECASE)

# "25 दिन में मिल जाएगा क्या?", "can I get them in ten days?": whether THEIR days are enough is a date promise (and a
# comparison: she said yes to 25 days, when 25 is only the making, before transport; 2 of 2)
_THEIR_DAYS = re.compile(
    rf"(?:{SPOKEN_NUMBER}|एक)\s*(?:दिन|दिनों|हफ़्ते|हफ्ते|महीने|days?|weeks?|months?)\s*(?:में|तक|के\s+अंदर|के\s+अन्दर)|"
    rf"(?:in|within)\s+(?:{SPOKEN_NUMBER}|a)\s*(?:days?|weeks?|months?)|(?:tomorrow|next\s+week|this\s+week|कल|परसों|अगले\s+हफ़्ते|"
    r"अगले\s+हफ्ते|इसी\s+हफ़्ते|इसी\s+हफ्ते|इस\s+हफ़्ते|इस\s+हफ्ते)\s*(?:तक|में|by)?", re.IGNORECASE)

_GET_THEM = re.compile(r"मिल|deliver|डिलीवर|डिलिवर|दे\s*(?:दो|दोगे|देंगे|सक|पाओ)|दोगे|पहुँच|पहुंच|हो\s*(?:जाए|पाए|सक)|आ\s*जाए|ready|तैयार|"
                       r"\bget\b|receive|reach|possible|make|send", re.IGNORECASE)

def asks_if_by_then(text: str) -> bool:
    """Whether an ORDER can come within a time they name (not the sample kit, and not when we will call)."""
    # each part of the sentence on its own: "design ready है। 25 दिन में मिल जाएगा?" is about the order
    return any(_THEIR_DAYS.search(part) and _GET_THEM.search(part) and not set(_norm_words(part)) & _KIT_WORDS
               and not _NOT_THE_ORDER.search(part) for part in re.split(r"[।.?!]", text))

_NOT_THE_ORDER = re.compile(r"call|कॉल|फ़ोन|फोन|quote|rate|(?:design|डिज़ाइन|डिजाइन|artwork|logo).{0,30}(?:ready|तैयार|मिल|दे|भेज)",
                            re.IGNORECASE)

def asks_colour_match(text: str) -> bool:
    return bool(_COLOUR_MATCH.search(text))

_ASKS_WHEN = re.compile(r"कब|\bwhen\b|how soon|कितनी देर|कितने (?:दिन|घंटे|घंटों|मिनट)|कितना (?:time|टाइम|समय)", re.IGNORECASE)

# Where we are (the exact place at once, since 2 Dec: location_note). Not an ask about us: "पता नहीं" (don't
# know), their own or an email address ("मेरा address", "email address"), "मेरा order कहाँ है" (order status) or a line
# check ("आप कहाँ हो?").
_NOT_OURS = (r"(?<!मेरा )(?<!मेरी )(?<!मेरे )(?<!हमारा )(?<!हमारी )(?<!हमारे )(?<!अपना )(?<!अपनी )(?<!अपने )(?<!my )(?<!our )"
             r"(?<!mail )(?<!mail)(?<!delivery )")

# "design में नाम और address भी छपवाना है" got "हम अहमदाबाद के पास हैं", and the next ask would have given the exact address
_NOT_PRINTED = r"(?![\s,]+(?:\S+\s+){0,4}?(?:छप|छाप|print|प्रिंट|लिख|डाल))"

_WHERE = r"(?:कहाँ|कहां|किधर)"

_WORD_END = r"(?![\w\u0900-\u0963])"

_SENT = r"(?:deliver|डिलीवर|डिलिवर|भेज|supply|सप्लाई|ship|शिप|courier|कूरियर|export|एक्सपोर्ट|मिल(?:ेगा|ता|ती|ेगी)|shop|दुकान|market)"

_ASKS_LOCATION = re.compile(
    rf"{_NOT_OURS}(?:location|लोकेशन|address|एड्रेस|एड्रैस){_NOT_PRINTED}|पता\s+(?:क्या|बता|दीजिए|दो|भेज|बोल)"
    rf"|(?:company|कंपनी|कम्पनी|factory|फैक्ट्री|फैक्टरी|office|ऑफिस|ऑफ़िस|plant|प्लांट|unit|यूनिट)\s+(?:\S+\s+){{0,3}}{_WHERE}"
    rf"|(?:आप|आपकी|आपका|आपके|तुम|तुम्हारी|तुम्हारा)\s+(?:\S+\s+){{0,2}}{_WHERE}\s*"
    rf"(?:से\s*(?:हो|हैं|है|बोल)|(?:पर|पे)?\s*(?:हैं|है|located|स्थित|पड़ता|पड़ती))"
    rf"|{_WHERE}\s+से\s+(?:हो|हैं|है|बोल)"
    r"|where\s+(?:is|are)\s+your\s+(?:company|factory|office|plant|unit)|where\s+are\s+you\s+(?:located|based|from)"
    r"|your\s+(?:address|location)"
    # "कौन से city में?", "city कौन सा है", "PIN code क्या है", "Ahmedabad के पास कहाँ पे?" (call 104, 2026-12-01: asked three
    # times, and none of the three was known here). Not where we deliver.
    rf"|(?!.*{_SENT})(?:(?:कौन\s*से|कौनसे|कौन\s*सा|कौनसा|कौन\s*सी|कौनसी|किस|which|what)\s+(?:city|सिटी|शहर|town|area|एरिया|इलाक[ाे]|जगह|गाँव|गांव|जिले|ज़िले|gidc|जीआईडीसी)"
    rf"|(?:city|सिटी|शहर|area|एरिया|इलाका|जगह)\s+(?:का\s+नाम\s+)?(?:कौन\s*स[ाीे]|कौनस[ाीे]|क्या\s+है)"
    rf"|{_NOT_OURS}(?<!मेरा )(?<!हमारा )(?<!my )(?:pin\s*code|पिन\s*कोड|पिनकोड)\s+(?:\S+\s+){{0,2}}?(?:क्या|बता|दीजिए|दो{_WORD_END})"
    rf"|(?:अहमदाबाद|ahmedabad|गुजरात|gujarat)\s+(?:\S+\s+){{0,3}}?(?:{_WHERE}|किस\s+(?:जगह|एरिया|area)|where))", re.IGNORECASE)

def asks_our_location(text: str) -> bool:
    """"आपकी company कहाँ है?", "location बता दो", "where are you located?": they ask where we are."""
    return bool(_ASKS_LOCATION.search(unicodedata.normalize("NFC", text)))

# "मेरी recording delete कर दो", "मेरा number list से हटा दो", "delete my data": the team decides (5.6, 2026-11-30)
_DELETE_WHAT = r"(?:recording|रिकॉर्डिंग|रेकॉर्डिंग|record|रिकॉर्ड|number|नंबर|नम्बर|data|डेटा|डाटा|details|डिटेल|जानकारी|information)"

_DELETE_HOW = r"(?:delete|डिलीट|डिलिट|हटा|मिटा|remove|रिमूव|erase)"

_ASKS_DELETE = re.compile(rf"{_DELETE_WHAT}.{{0,30}}{_DELETE_HOW}|{_DELETE_HOW}.{{0,30}}{_DELETE_WHAT}", re.IGNORECASE)

def asks_to_delete(text: str) -> bool:
    """They ask us to delete their call recording, their number or their details."""
    return bool(_ASKS_DELETE.search(unicodedata.normalize("NFC", text)))

# "मेरे पास कोई design नहीं है, तो कैसे होगा?": a question from a customer with no design (not "आप design नहीं बनाते?")
_NO_DESIGN = re.compile(
    r"(?:कोई|no|not any)\s+design|design\s+(?:अभी\s+)?(?:ready\s+|तैयार\s+)?(?:नहीं|नही)\s+(?:है|हैं|हुआ|बना)"
    r"|without\s+(?:a\s+)?design|don'?t\s+have\s+(?:a\s+|any\s+)?design|design\s+(?:is\s+)?not\s+ready", re.IGNORECASE)

def has_no_design(text: str) -> bool:
    return bool(_NO_DESIGN.search(text)) and not asks_if_we_design(text)

_REFUSED = re.compile(r"gutk[ah]|गुटखा|गुटका|pan\s*masala|पान\s*मसाला", re.IGNORECASE)  # (Boundaries: we don't make these)

_KIT_NAMED = re.compile(r"(?:sample|सैंपल|सैम्पल|सेम्पल)\s*(?:kit|किट)", re.IGNORECASE)

def kit_was_offered(history: list[dict[str, Any]]) -> bool:
    """She has already brought up the sample kit in this call: it is offered once."""
    return any(m.get("role") == "assistant" and _KIT_NAMED.search(str(m.get("content") or "")) for m in history)

def _refused_product(history: list[dict[str, Any]], text: str) -> bool:
    return bool(_REFUSED.search(text)) or any(
        m.get("role") == "user" and _REFUSED.search(str(m.get("content") or "")) for m in history)

def order_note(history: list[dict[str, Any]], text: str, cfg: dict[str, Any], *, kit: bool = True,
               english: bool = False, reads: dict[tuple[str, str], OrderRead] | None = None) -> str | None:
    """The note about how many pieces they need, from the whole call (`history` is everything before `text`): which side
    of the MOQ & orders rules their quantity falls on for the pouch type they want, what our minimum is when they ask,
    or the number they already gave (she asked for it nine times on call 99). `kit`: she may offer the sample kit.
    `reads`: the lines that were read twice (_check_order).
    The numbers and the types come from the section's own text; when it doesn't state them the usual way, the model
    goes by the text alone."""
    note = _order_note(history, text, cfg, kit=kit, english=english, reads=reads)
    return note + KIT_ALREADY_OFFERED if note and kit_was_offered(history) else note

def _order_note(history: list[dict[str, Any]], text: str, cfg: dict[str, Any], *, kit: bool, english: bool,
                reads: dict[tuple[str, str], OrderRead] | None) -> str | None:
    if _refused_product(history, text):
        return None
    order = order_so_far(history, text, skip=lambda said: bool(misheard_note(said)), reads=reads)
    rule, special = moq_rule(cfg), special_types(cfg)
    kit = kit and not kit_was_offered(history)
    asks_minimum = (not order.new_pieces and bool(_MINIMUM.search(text)) and asks_for_info(text)
                    and not asks_why_minimum(text))
    names, limit = special or (frozenset(), 0)
    ours, others = order.types & names, order.types - names
    known = (known_quantity_note(*order.pieces, english, small=under_minimum(order, cfg)) if order.pieces else None)
    if not order.new_pieces and says_regular_volume(text):
        return f"{regular_volume_note(bool(known))} {known or ''}".strip()
    if order.unclear:
        return unclear_quantity_note(*order.unclear, known=bool(order.pieces), english=english)
    if rule and not ours and not order.new_pieces and not numbers_said(text) and _ASKS_LESS.search(text) and (
            _MINIMUM.search(_last_said(history)) or re.search(r"हज़ार|1,?000|thousand", _last_said(history))):
        return asks_for_less_note(rule[1])
    if "undecided" in order.types or (ours and others):  # "standup या center seal": the rule differs, nothing chosen
        return None if order.new_pieces else known
    if ours:
        label, chosen_now = " / ".join(sorted(ours)), order.types != order.types_before
        if order.pieces and (order.new_pieces or chosen_now or asks_minimum):
            return special_type_note(label, tuple(order.pieces), limit, kit=kit and order.pieces.low < limit, english=english)
        if asks_minimum:
            return special_type_note(label, None, limit, kit=False, english=english)
        contact_said = any(m.get("role") == "assistant" and _TEAM_CONTACTS_THEM.search(str(m.get("content") or ""))
                           for m in history)
        return f"{known} {special_type_reminder(label, contact_said)}" if known else None
    if rule and order.pieces and (order.new_pieces or order.types_before & names):
        return _normal_quantity_note(order, rule, kit, english) or known
    if rule and asks_minimum:
        return minimum_note(rule[1])
    return known

def under_minimum(order: OrderSoFar, cfg: dict[str, Any]) -> bool:
    """Their quantity is surely under our minimum per design, for a pouch type the normal minimum is for."""
    rule, special = moq_rule(cfg), special_types(cfg)
    if not rule or not order.pieces or (special and order.types & special[0]):
        return False
    each, _, known = per_design(order.source, order.pieces)
    return known and each.high < rule[1]

_TEAM_CONTACTS_THEM = re.compile(r"team\s+(?:\S+\s+){0,4}?contact|team\s+will\s+(?:\S+\s+)?contact|टीम\s+(?:\S+\s+){0,4}?contact",
                                 re.IGNORECASE)

# "थोड़ा कम नहीं हो सकता क्या?", "can't you do less?": a smaller quantity without a number
_ASKS_LESS = re.compile(r"(?:थोड़[ाे]\s+|और\s+|इससे\s+|उससे\s+)?कम\s+(?:\S+\s+){0,3}?(?:हो|कर|मिल|बन|दे|चल)|कम\s+(?:quantity|pieces)|"
                        r"\b(?:less|fewer|lower|smaller)\b", re.IGNORECASE)

def _last_said(history: list[dict[str, Any]]) -> str:
    return next((str(m.get("content") or "") for m in reversed(history) if m.get("role") == "assistant"), "")

def _normal_quantity_note(order: OrderSoFar, rule: tuple[int, int], kit: bool, english: bool) -> str | None:
    each, designs, known = per_design(order.source, order.pieces)
    if not known and designs:
        def side(pair: tuple[int, int]) -> tuple[bool, bool]:
            return pair[0] >= rule[0], pair[0] >= rule[1]

        if side((each.low // designs, each.high // designs)) != side(tuple(each)):
            return designs_unclear_note(*each, designs, english)
        designs = None
    return quantity_note(each.low, each.high, designs, *rule, kit=kit, english=english)

_UNSURE = re.compile(
    r"no\s+clue|(?:haven'?t|don'?t\s+have)\s+a\s+clue|make\s+up\s+my\s+mind|sounds?\s+the\s+same\s+to\s+me|"
    r"(?:पता|मालूम|अंदाज़ा|अंदाजा|idea|आइडिया|decide|डिसाइड|select|choose|तय|final|finali[sz]e|sure|clear|confirm|सोचा)\s+(?:\S+\s+)?(?:नहीं|नही)(?![ऀ-ॣ])"
    r"|(?:नहीं|नही)\s+(?:पता|मालूम|सोचा|decide)|समझ\s+(?:में\s+)?(?:ही\s+)?नहीं\s+आ|confus|कन्फ्यू|not\s+sure|"
    r"(?:don'?t|do\s+not)\s+(?:really\s+)?know|no\s+idea|(?:haven'?t|not)\s+(?:yet\s+)?decided|undecided|can'?t\s+decide",
    re.IGNORECASE)

_STYLE = re.compile(
    r"(?:pouch|पाउच|packaging|पैकेजिंग|packet|पैकेट)\s*(?:types?|टाइप|style|स्टाइल|का\s+type)|\btypes?\b|टाइप|\bstyles?\b|स्टाइल|"
    r"designs?\b|डिज़ाइन|डिजाइन|\bwhich\s+one\b|(?:कौन\s*सा|कौनसा|कौन\s*सी|कैसा|कैसी|which|what\s+kind\s+of)\s+(?:\S+\s+)?"
    r"(?:pouch|पाउच|packet|पैकेट|packaging|पैकेजिंग)", re.IGNORECASE)

_NOT_STYLE = re.compile(r"size|साइज|quantity|क्वांटिटी|कितन|how\s+many|कब|\bwhen\b|date|month|महीन|rate|price|company|कंपनी|दिन",
                        re.IGNORECASE)

def unsure_of_the_type(text: str, last: str = "") -> bool:
    """They don't know which pouch type, style or design they want (the team, 2026-11-30: then the sample kit helps, at
    any quantity): "कौन सा pouch लूँ पता नहीं", or "पता नहीं" to her question about the type."""
    if not _UNSURE.search(text) or _NOT_STYLE.search(text):
        return False
    questions = re.findall(r"[^।.?!]*\?", last)
    asked = questions[-1] if questions else ""
    return bool(_STYLE.search(text)) or (bool(_STYLE.search(asked)) and not _NOT_STYLE.search(asked))

# "आपकी team कब call करेगी?", "quote कब तक मिल जाएगा?", "when will you send the quote?"
_ASKS_TEAM_WHEN = re.compile(
    r"(?:quote|quotation|कोटेशन|कोटेशन|rate|रेट|call|कॉल|फ़ोन|फोन|details|डिटेल|whatsapp|व्हाट्सएप)[^?।.]{0,30}"
    r"(?:कब|when)|(?:कब|when)[^?।.]{0,30}(?:quote|quotation|कोटेशन|call|कॉल|फ़ोन|फोन|details|डिटेल)", re.IGNORECASE)

# "आपको मेरा number कहाँ से मिला?", "how did you get my number?"
_ASKS_NUMBER_SOURCE = re.compile(
    r"(?:मेरा|मेरी|मेरे|my)\s+(?:\S+\s+)?(?:number|नंबर|नम्बर|contact|कॉन्टैक्ट|details|डिटेल)[^?।.]{0,25}"
    r"(?:कहाँ|कहां|कैसे|किसने|किधर|where|how|who)|(?:कहाँ|कहां|कैसे|किसने|where|how)\s+(?:से\s+)?(?:\S+\s+){0,3}?"
    r"(?:मेरा|मेरी|my)\s+(?:number|नंबर|नम्बर|contact)", re.IGNORECASE)

# "क्या आप AI हो?", "are you a robot?", "आप इंसान हो?"
_ASKS_IF_AI = re.compile(
    r"(?:आप|तुम|you|are\s+you)\b[^?।.]{0,25}(?<![\w])(?:ai|एआई|ए\s?आई|robot|रोबोट|bot|बॉट|इंसान|insaan|human|ह्यूमन|real\s+person|"
    r"computer|कंप्यूटर|machine\s+(?:हो|हैं|है)|मशीन\s+(?:हो|हैं|है))(?![\w])"
    r"|(?<![\w])(?:ai|एआई|robot|रोबोट|bot|बॉट)\s+(?:हो|हैं|है)\b", re.IGNORECASE)

# "क्या हम आपकी factory visit कर सकते हैं?", "can we come and see your plant?"
_ASKS_VISIT = re.compile(r"visit|विजिट|विज़िट|मिलने\s+आ|(?:factory|फैक्ट्री|plant|प्लांट|office|ऑफिस)\s+(?:\S+\s+){0,2}?(?:देख|आ\s+सक|आए|आएं)"
                         r"|come\s+(?:and\s+|to\s+)?(?:see|visit)", re.IGNORECASE)

def asks_visit(text: str) -> bool:
    return bool(_ASKS_VISIT.search(text))

def asks_number_source(text: str) -> bool:
    return bool(_ASKS_NUMBER_SOURCE.search(unicodedata.normalize("NFC", text)))

def asks_if_ai(text: str) -> bool:
    return bool(_ASKS_IF_AI.search(unicodedata.normalize("NFC", text)))

# "मेरा order कहाँ तक पहुँचा?", "हमारा sample कब आएगा?", "where is my order?": their OWN order / sample / parcel
_ORDER_STATUS = re.compile(
    r"(?:मेरा|मेरी|मेरे|हमारा|हमारी|हमारे|\bmy\b|\bour\b)\s+(?:\S+\s+){0,2}?(?:order|ऑर्डर|आर्डर|माल|sample|सैंपल|parcel|पार्सल|"
    r"delivery|डिलीवरी|shipment|kit|किट)[^?।.]{0,30}(?:कहाँ|कहां|कब|status|स्टेटस|पहुँच|पहुंच|dispatch|डिस्पैच|आया|आई|"
    r"आएगा|आएगी|where|when|update)|(?:where|status)\s+(?:is|of)\s+(?:my|our)\s+(?:order|sample|parcel|delivery)",
    re.IGNORECASE)

def asks_order_status(text: str) -> bool:
    return bool(_ORDER_STATUS.search(unicodedata.normalize("NFC", text)))

def asks_when_team(text: str) -> bool:
    """When our team will call them or send the quote (not when the ORDER comes: that is the delivery time)."""
    return bool(_ASKS_TEAM_WHEN.search(text)) and not re.search(
        r"order|ऑर्डर|माल|delivery|डिलीवरी|pouch|पाउच|sample|सैंपल|kit|किट|करूँ|करूं|करू(?![ऀ-ॣ])|should i|can i call",
        text, re.IGNORECASE)  # "कब call करूँ?" is them calling us: not a promise of ours

# Where the customer is, for "how many days will the sample kit take?" (general geography, not company facts: the days
# themselves stay in the Sample kit section)
_GUJARAT = ("gujarat", "गुजरात", "ahmedabad", "अहमदाबाद", "surat", "सूरत", "vadodara", "वडोदरा", "baroda", "बड़ौदा", "rajkot",
            "राजकोट", "gandhinagar", "गांधीनगर", "mehsana", "मेहसाणा", "मेहसाना", "bhavnagar", "भावनगर", "jamnagar", "जामनगर",
            "junagadh", "जूनागढ़", "anand", "आणंद", "आनंद", "nadiad", "नडियाद", "bharuch", "भरूच", "vapi", "वापी", "valsad",
            "वलसाड", "navsari", "नवसारी", "morbi", "मोरबी", "palanpur", "पालनपुर", "patan", "पाटन", "bhuj", "भुज", "kutch",
            "कच्छ", "gandhidham", "गांधीधाम", "porbandar", "पोरबंदर", "amreli", "अमरेली", "godhra", "गोधरा", "himmatnagar",
            "हिम्मतनगर", "kalol", "कलोल", "unjha", "ऊंझा", "ankleshwar", "अंकलेश्वर", "surendranagar", "सुरेंद्रनगर",
            "dahod", "दाहोद", "botad", "बोटाद", "veraval", "वेरावल")

_OUTSIDE = ("mumbai", "मुंबई", "delhi", "दिल्ली", "pune", "पुणे", "bangalore", "bengaluru", "बेंगलुरु", "बैंगलोर", "chennai",
            "चेन्नई", "hyderabad", "हैदराबाद", "kolkata", "कोलकाता", "jaipur", "जयपुर", "indore", "इंदौर", "lucknow", "लखनऊ",
            "kanpur", "कानपुर", "nagpur", "नागपुर", "bhopal", "भोपाल", "patna", "पटना", "ludhiana", "लुधियाना", "agra", "आगरा",
            "nashik", "नासिक", "udaipur", "उदयपुर", "jodhpur", "जोधपुर", "noida", "नोएडा", "gurgaon", "gurugram", "गुड़गांव",
            "chandigarh", "चंडीगढ़", "kerala", "केरल", "punjab", "पंजाब", "rajasthan", "राजस्थान", "maharashtra", "महाराष्ट्र",
            "goa", "गोवा", "bihar", "बिहार", "tamil nadu", "तमिलनाडु", "karnataka", "कर्नाटक")

_DAYS_ASKED = re.compile(r"कितने\s+(?:दिन|दिनों)|कब\s+तक|how\s+(?:many\s+days|long|soon)|days|दिन\s+में|पहुँच|पहुंच|आएगा|आएगी|"
                         r"आ\s+जाएग|reach|arrive|kitne\s+din|kab\s+tak|kitna\s+time", re.IGNORECASE)

_KIT_OR_DELIVERY = re.compile(r"sample|सैंपल|सेम्पल|kit|किट|deliver|डिलीवरी|courier|कूरियर|shipping|शिपिंग", re.IGNORECASE)

def kit_place(text: str) -> tuple[str, bool] | None:
    """(the place, whether it is in Gujarat) for a sample-kit / delivery days question that names where they are."""
    if not (_KIT_OR_DELIVERY.search(text) and _DAYS_ASKED.search(text)):
        return None
    low = unicodedata.normalize("NFC", text.lower())
    for names, inside in ((_GUJARAT, True), (_OUTSIDE, False)):
        for name in names:
            if re.search(rf"(?<![\wऀ-ॣ]){re.escape(name)}(?![\wऀ-ॣ])", low):
                return name.title() if name.isascii() else name, inside
    return None

def location_note(history: list[dict], upto: int | None, cfg: dict[str, Any]) -> str:
    """The note for "where are you?": the exact place from the "Exact address:" line, at once (the user, 2026-12-02: no
    general area first any more. Until then only a second ask got it, and on call 104 the place was asked for three
    times). Without that line: what "Where we are" says. With a "PIN code:" line she may give it when asked (the head,
    10 Dec 2026). (history and upto: kept for the callers.)"""
    address = exact_address(cfg)
    return address_note(address, pin_code(cfg)) if address else LOCATION_NOTE

_OUR_AREA = re.compile(r"अहमदाबाद|ahmedabad", re.IGNORECASE)

_OUR_PLACE = re.compile(r"gidc|जीआईडीसी|mehsana|मेहसाण|मेहसान|महेसाण|महसान", re.IGNORECASE)

def area_told(history: list[dict]) -> bool:
    """She has said that we are near Ahmedabad."""
    return any(m.get("role") == "assistant" and _OUR_AREA.search(str(m.get("content") or "")) for m in history)

def place_told(history: list[dict]) -> bool:
    """She has given the exact place."""
    return any(m.get("role") == "assistant" and _OUR_PLACE.search(str(m.get("content") or "")) for m in history)

# "थोड़ा explain करेंगे?", "और specific बताइए", "क्या अलग होता है?": a reply of two short sentences can't do it
_WANTS_DETAIL = re.compile(unicodedata.normalize("NFC",
    r"explain|समझा(?:इए|इये|ओ|ना|एंगे|एँगे|एंगी|एँगी|\s+(?:दो|दीजिए|दें|सकत))|detail|डिटेल|डीटेल|विस्तार|specific|स्पेसिफिक|process|प्रोसेस|"
    r"कैसे\s+(?:बन|होत|काम|कर)|difference|फ़र्क|फर्क|अंतर|क्या\s+अलग|अलग\s+(?:क्या|होत)|layer|लेयर|technology|टेक्नोलॉजी|technical|"
    r"क्यों|क्यूँ|\bwhy\b|\bhow\s+(?:does|do|is|are|it)\b|compare|retort|रिटॉर्ट"), re.IGNORECASE)

def wants_detail(text: str) -> bool:
    """Their question asks for an explanation, not for one fact."""
    return bool(_WANTS_DETAIL.search(unicodedata.normalize("NFC", text)))

def pushes_back_on_team(text: str) -> bool:
    """"सब आपकी team करेगी तो आप क्या करेंगे": they are tired of being sent to our team and want her own answer.
    Not an ordinary question about the team ("आपकी team कब call करेगी")."""
    low = unicodedata.normalize("NFC", text.lower())  # speech recognition spells ड़ and ख़ two ways
    return bool(_TEAM_WORDS.intersection(_norm_words(low))) and bool(_PUSH_BACK.search(low))

# "बस इतना ही पूछना था, आगे आपकी team से बात करूँगा": later, so there is nobody to connect now
_TALKS_LATER = re.compile(unicodedata.normalize("NFC", r"(?:आगे|बाद\s+में|फिर)\s+(?:\S+\s+){0,5}?बात\s+कर(?:ूँग|ूंग|ेंग)"), re.IGNORECASE)

def wants_our_expert(text: str) -> bool:
    """They ask to talk to a person or to book a time ("expert से connect कर दो", "कल एक बजे meeting रख दो")."""
    return bool(_WANTS_EXPERT.search(text)) and not _TALKS_LATER.search(unicodedata.normalize("NFC", text))

# "रुको, मेरी बात बाकी है", "let me finish": they want to say something
_WANTS_TO_SPEAK = re.compile(unicodedata.normalize("NFC",
    r"(?:मेरी|हमारी)\s+(?:पूरी\s+|पहले\s+)?बात\s+(?:(?:तो|अभी|पहले|पूरी)\s+)*(?:बाकी|बाक़ी|सुन|नहीं\s+हुई|पूरी|खत्म|ख़त्म|होने)|"
    r"(?:रुको|रुकिए|रुकिये|ठहरो|ठहरिए)\s*(?:बेटा|बेटी|madam|मैडम|मैम|जी|ज़रा|जरा)?\s*[,।.]?\s*(?:पहले\s+)?(?:मुझे|मैं|अभी\s+मैं)\s+(?:\S+\s+){0,3}?(?:बोल|बता|कह|पूछ)|"
    r"\b(?:let\s+me\s+(?:finish|speak|complete)|hear\s+me\s+out|i(?:'m|\s+am|\s+have|\s+haven'?t)\s+not\s+(?:done|finished)|"
    r"i\s+haven'?t\s+finished)\b"), re.IGNORECASE)

WANTS_TO_SPEAK_WORDS = 8  # in a longer line they are saying it already

def wants_to_speak(text: str) -> bool:
    s = unicodedata.normalize("NFC", text).replace("’", "'")
    return len(_norm_words(s)) <= WANTS_TO_SPEAK_WORDS and "?" not in s and bool(_WANTS_TO_SPEAK.search(s))

@functools.lru_cache(maxsize=4096)
def says_a_time(text: str) -> bool:
    """A clock time: "कल दोपहर 1 बजे", "3:00 बजे", "साढ़े तीन बजे", "tomorrow at 11". A day alone is not one."""
    return bool(_SAYS_A_TIME.search(unicodedata.normalize("NFC", text.lower())))

def asks_for_a_call(text: str) -> bool:
    return bool(_CALL_ME.search(unicodedata.normalize("NFC", text.lower())))

# "क्या आप flat bottom pouch बनाते हो?" asks about one kind (a yes or no from the Knowledge base), not what we make
# (real-model check 2026-11-30: the what-we-make line answered it twice in four, and never said we don't make them).
# Plain (unprinted) pouches and polythene bags too (call 103: "अच्छा अब पन्नी बनाते हैं"; the head, 10 Dec 2026: we make them).
_NAMES_A_KIND = re.compile(
    r"flat|bottom|spout|zip|window|stand ?up|seal|quad|sachet|vacuum|kraft|paper|foil|matte|gloss|metallic|valve|"
    r"\bbox|carton|label|bottle|jar|roll|फ्लैट|बॉटम|स्पाउट|ज़िप|जिप|विंडो|स्टैंड|सील|क्वाड|सैशे|सेशे|वैक्यूम|क्राफ्ट|"
    r"पेपर|फॉइल|मैट|ग्लॉस|मेटैलिक|मेटालिक|वाल्व|बॉक्स|डिब्बा|डिब्बे|कार्टन|लेबल|बोतल|जार|रोल|"
    r"पन्नी|पन्नि|polythene|polyethylene|poly\s*bags?|पॉलिथीन|पोलिथीन|पॉलीथीन|पोलीथीन|(?<![a-z])plain|प्लेन|unprinted|"
    r"(?<![\wऀ-ॣ])साद(?:ा|ी|े)(?![\wऀ-ॣ])|बिना\s+(?:print|प्रिंट)", re.IGNORECASE)

def asks_what_we_make(text: str) -> bool:
    """"आप क्या बनाते हो", "what kind of pouches do you make": then telling them is the answer. A question about one
    kind of pouch or packaging ("flat bottom pouch बनाते हो?", "boxes बनाते हो?") is answered from the knowledge instead."""
    return bool(_ASKS_WHAT_WE_MAKE.search(text)) and not _NAMES_A_KIND.search(text)

_ASKS_ABOUT_OUR_COMPANY = re.compile(
    r"(?:आपकी|अपनी|आपके|अपने|तुम्हारी|तुम्हारे|your)\s+(?:company|कंपनी|कम्पनी|firm|फर्म|business|बिज़नेस)\s+"
    r"(?:के\s+बारे\s+में|की\s+(?:details|जानकारी)|के\s+details|about)"
    r"|^\s*(?:company|कंपनी|कम्पनी)\s+के\s+बारे\s+में\s+(?:बताइए|बताइये|बताओ|बता)"
    r"|(?:about|tell\s+me\s+about)\s+your\s+(?:company|firm|business)", re.IGNORECASE)

def asks_about_our_company(text: str) -> bool:
    """"अपनी company के बारे में बताइए", "tell me about your company": the team's company intro is the answer (a
    real-model check read "अपनी company" once in four as the customer's own company)."""
    return bool(_ASKS_ABOUT_OUR_COMPANY.search(text))

_DESIGN = r"(?:design|डिज़ाइन|डिजाइन)"

_ASKS_IF_WE_DESIGN = re.compile(
    _DESIGN + r".{0,30}(?:बनाते|बनाती|बनाता|बनाएगा|बनाएगी|बना\s*(?:दे|के|कर|सकत)|बनवा|बनाओगे|बनाएंगे|बनाएँगे|बनाओ|करते|करती"
    r"|make|create)"
    r"|(?:बनाते|बनाती|बनाता|बना\s*(?:दे|के|कर|सकत)|बनवा|बनाओगे|बनाएंगे|बनाएँगे|make|create)\b.{0,30}" + _DESIGN,
    re.IGNORECASE)

# "आप कौन सी printing technology use करते हो?", "print कैसे करते हो?": the Products section's own words, and only those
# (the team: "say only that, don't explain it"; the model added "print quality बहुत durable होती है" in 2 of 4 replies)
_ASKS_PRINT_TECH = re.compile(
    r"(?:कौन\s*सी|कौनसी|किस|क्या|which|what)\s+(?:technology|टेक्नोलॉजी|तकनीक)|"
    r"(?:printing|प्रिंटिंग)\s+(?:technology|टेक्नोलॉजी|method|तरीका|process|प्रोसेस)|(?:technology|टेक्नोलॉजी)\s+.{0,20}"
    r"(?:print|प्रिंट)|print\s+(?:कैसे|किस\s+तरह|kaise)|कैसे\s+print|how\s+do\s+you\s+print|which\s+printing", re.IGNORECASE)

PRINT_TECH_NOTE = ("They asked how we print or which printing technology we use. Answer with ONLY the Printing technology "
                   "line of the business knowledge, in its own words, in one short sentence: no benefit, no explanation, no "
                   "other method or machine. Then STOP: your reply must NOT contain a question mark.")

# "Hybrid LED क्या होता है?" asks what it is (call 103): the name again is no answer. It gets what the business knowledge
# says about it, and until that explains it, an honest "our expert will explain it".
_NAMES_OUR_TECH = re.compile(r"hybrid|हाइब्रिड|हायब्रिड|(?<![a-z])led(?![a-z])|एलईडी|एल\s*ई\s*डी", re.IGNORECASE)

def asks_print_tech(text: str) -> bool:
    return bool(_ASKS_PRINT_TECH.search(text)) and not _NAMES_OUR_TECH.search(text)

def asks_if_we_design(text: str) -> bool:
    """"आप design भी बनाते हो?", "design बना देंगे?", "do you make the design?". The answer is the design library (the
    team, 2026-11-25), not what we make: "बनाते हो क्या?" alone would get the what-we-make line."""
    return bool(_ASKS_IF_WE_DESIGN.search(text))

def asks_our_name(text: str) -> bool:
    """"आपके brand का नाम क्या है": the answer is the name and nothing more (call 68 added what we make to it)."""
    return bool(_ASKS_OUR_NAME.search(text))

# "आप कौन सी company से बात कर रहे हैं?" got "हम अहमदाबाद के पास एक packaging company हैं", without our name (call 104)
_ASKS_WHICH_COMPANY = re.compile(
    r"(?:कौन\s*सी|कौनसी|किस)\s+(?:company|कंपनी|कम्पनी|brand|ब्रांड)\s+(?:से|के\s+(?:यहाँ|यहां|तरफ़|तरफ))(?![\w\u0900-\u0963])"
    r"(?!\s+(?:\S+\s+){0,3}?(?:ले(?:त|ना|ते)|मंग|मँग|बनव|खरीद))"  # (whom they buy from)
    r"|(?:company|कंपनी|कम्पनी)\s+(?:कौन\s*सी|कौनसी)\s+(?:है|हो|हैं)|\b(?:which|what)\s+company\s+(?:are\s+you|is\s+this|you)",
    re.IGNORECASE)

# "अच्छा" doesn't fit in front of these first words of hers ("अच्छा... माफ़ कीजिए, आवाज़ साफ़ नहीं आई")
_NO_ACK_BEFORE = re.compile(unicodedata.normalize("NFC",
    r"^\s*(?:जी[,\s]+)?(?:माफ़|माफ|क्षमा|sorry|ओह|अरे|वाह|हम्म|हाँ|हां|नहीं|बिल्कुल|बिलकुल|ज़रूर|जरूर|thank|धन्यवाद|शुक्रिया|नमस्ते|hello)"
    r"(?![\w\u0900-\u0963])"), re.IGNORECASE)

# her own "अच्छा," is left out when the sound is played ("अच्छा जी," alone too: the rest of her sentence follows)
_OWN_ACK = re.compile(rf"^\s*(?:{'|'.join(ACK_WORDS)})(?:\s+जी)?\s*(?:,\s*|[।!…-]+\s*(?=\S))")

_ONLY_ACK = re.compile(rf"\s*(?:{'|'.join(ACK_WORDS)})(?:\s+जी)?[\s।.!…-]*")

def ack_fits(first_words: str, first_reply: bool = False) -> bool:
    """"अच्छा" can stand right before these first words of her reply."""
    first_words = unicodedata.normalize("NFC", first_words)
    return not (_NO_ACK_BEFORE.search(first_words) or _ONLY_ACK.fullmatch(first_words)
                or is_goodbye(first_words, first_reply=first_reply))

def asks_which_company(text: str) -> bool:
    """"आप कौन सी company से बात कर रहे हैं?", "which company is this?": they want to know who is calling."""
    return bool(_ASKS_WHICH_COMPANY.search(text))

def asks_who_we_are(text: str) -> bool:
    """Which company this is, its name, who is speaking: our name must be in the answer, whatever else is."""
    return bool(asks_which_company(text) or asks_our_name(text) or asks_about_our_company(text)
                or _ASKS_WHO.search(unicodedata.normalize("NFC", text)))

def with_our_name(sentence: str, name: str, english: bool, started: bool = False, agent: str = "") -> str:
    """Her first sentence to somebody who asks who we are: with our name in it, put in front when it is missing (the
    user's rule, 2026-11-25 and again after call 104), or after her own name."""
    def plain(text: str) -> str:
        return re.sub(r"[\s_-]+", "", unicodedata.normalize("NFC", text).casefold())

    if not sentence.strip() or not name.strip() or plain(name) in plain(sentence) or "पाउचवाले" in plain(sentence):
        return sentence
    if agent and plain(agent) in plain(sentence) and _ends_a_sentence(sentence) and "?" not in sentence:
        end = sentence.rstrip()[-1]
        return sentence.rstrip()[:-1].rstrip() + (f", from {name}" if english else f", {name} से") + end
    rest = re.sub(r"^\s*(?:हाँ जी|जी हाँ|जी|हाँ|अच्छा)\s*[,।]\s*", "", sentence)
    if english:
        return f"We are {name}. {rest}"
    return f"{'' if rest == sentence and started else 'जी, '}हम {name} हैं। {rest}"

_ASKS_WHO = re.compile(
    r"(?:आपका|आपकी|तुम्हारा|\byour)\s+(?:शुभ\s+|good\s+)?(?:नाम|name)(?![\w\u0900-\u0963])(?!\s+(?:भी\s+)?(?:छप|print|लिख|design|pouch))|"
    r"(?:कौन|किस\s+(?:company|कंपनी)\s+से)\s+(?:(?:हो|हैं|है)(?:\s+आप)?\s*(?:[?।.!]|$)|(?:मैडम|madam|जी|आप)?\s*(?:बोल|बात\s+कर)\s*रह)|"
    r"(?:ये|यह|आप|this|it)\s+(?:\S+\s+)?(?:कौन\s*सी|which|what)\s+(?:company|कंपनी)|"
    r"\bwho\s+(?:is\s+this|are\s+you|is\s+(?:calling|speaking))", re.IGNORECASE)

_FOR_WHOM = re.compile(r"किस(?:क[ाेी]|\s*-?\s*किस)?\s+(?:\S+\s+){0,4}?(?:बनात|करत)[ाीे]")  # "और किसकी करते हो?"

_WHY_NOT = re.compile(r"नहीं|नही|क्यों|क्यूँ|क्यूं|इस[कसमे]|उस[कसमे]|\bwhy\b|\bnot\b|n't|\b(?:it|this|that)\b", re.IGNORECASE)

def asks_about_us(text: str) -> bool:
    """Who we are and what we make: "आपका नाम क्या है?", "कौन बोल रहा है?", "आप किस-किस product के लिए बनाते हो?". Not "क्यों नहीं
    बनाते?"."""
    s = unicodedata.normalize("NFC", text)
    return bool(asks_our_name(s) or asks_if_ai(s) or asks_about_our_company(s) or asks_our_location(s)
                or asks_number_source(s) or _ASKS_WHO.search(s)
                or ((asks_what_we_make(s) or _FOR_WHOM.search(s)) and not _WHY_NOT.search(s)))

def is_our_pitch(sentence: str) -> bool:
    """A whole sentence telling what we make ("हम namkeen, spices जैसे products के pouches बनाते हैं")."""
    s = sentence.strip().lower()
    return s.startswith(_PITCH_STARTS) and any(w in s for w in _PITCH_WHAT) and any(w in s for w in _PITCH_MADE)
