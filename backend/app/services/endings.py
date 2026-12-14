"""The customer decides when a call ends, never Tara.

Call 99 (2026-11-30): a customer placing an order was told "disturb करने के लिए sorry ... Pouch Wale को ज़रूर याद कीजिए" and
cut off. It was not the only one: of the 35 calls Tara had ended herself, about half had no customer who wanted to stop
("2 minutes" = wait, "अच्छा बढ़िया", "yes yes" to the WhatsApp number), and some ended on a question of her own. A rule in
the prompt was not enough, so the model only proposes a goodbye and this code decides, from the customer's words:

- may_end() says whether this line lets the call end, and why;
- is_goodbye() finds goodbye sentences, which are not spoken when it may not end (session._respond).

Wanting to stop is: telling her to hang up, bye, thank you with nothing else in it when the talk is wrapped up (in the
real calls that is where it came; a thank-you for an answer goes on), "don't call me", turning the whole
thing down (not a detail: "center seal नहीं चाहिए"), a wrong number, being busy or wanting the call later, "I'll let you
know", or "नहीं, बस" when she asked whether there is anything else. An "ok" (also to that question: call 72 went on after
it), an answer, a complaint, a question or words nobody could make out never are. maybe_no() finds the lines that may turn
us down in words of their own; those get a quick reading by the AI before she answers (end_reader).
Everything here is pure (text in, answer out).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, NamedTuple

_DEV = r"ऀ-ॣ०-ॿ"  # Devanagari letters and signs, without "।" (a full stop)
_B, _E = rf"(?<![\w{_DEV}])", rf"(?![\w{_DEV}])"
_SPLIT = re.compile(r"[\s\.,!?।'\"…-]+")


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def _words(text: str) -> list[str]:
    return [w for w in _SPLIT.split(text.lower()) if w]


# little sounds before the real words ("hmm No.", "आ ठीक है मैं देखता हूँ", "Hello जाने दे।")
_LEAD_IN = r"^\s*(?:(?:hello|हेलो|हैलो|hmm+|हम्म|हूँ|हम|अह|आ|अ|अं|उम|uh|um|अरे|जी|हाँ|हां|ok|okay|ओके|अच्छा|तो|अब|अभी|नहीं|नही|चलो|चलिए|छोड़ो|ठीक\s+है)\s*[,।.!]?\s*)*"


# ---------------------------------------------------------------- "hang up"
_PHONE = r"(?:phone|फ़ोन|फोन|call|कॉल)"
_DO = r"(?:ो|िए|िये|िएगा|ें|\s*(?:दो|दीजिए|दीजिये|दीजिएगा|दे|दें|देना|लो|लीजिए))"
_HANG_UP = _rx(
    rf"{_B}{_PHONE}\s*(?:को\s+|अब\s+|अभी\s+|ही\s+)?(?:"
    rf"(?:रख|काट){_DO}{_E}|(?:cut|कट|बंद|end|disconnect|डिस्कनेक्ट)\s*(?:कर{_DO}){_E}"  # "phone रख दो", "call cut कर दीजिए"
    rf"|(?:रख(?:ता|ती|ते|\s+रहा|\s+रही|\s+रहे)|काट(?:ता|ती|ते|\s+रहा|\s+रही|\s+रहे))\s+(?:हूँ|हूं|हैं)"  # "phone रखता हूँ"
    rf")|{_B}(?:रख|काट){_DO}\s+(?:ना\s+|अब\s+)?{_PHONE}{_E}"
    r"|\bhang\s+up\b|\b(?:end|cut|disconnect|close|drop)\s+(?:the|this)\s+(?:call|line)\b|\bput\s+(?:the\s+)?phone\s+down\b"
    r"|\bdisconnect\s+(?:now|it)\b")
# "phone मत रखना", "call cut मत करो", "please don't hang up", "phone रखने से पहले rate बता दो", "why did you cut the call"
# ("you can cut the call" is a customer letting her go (call 111, 7 Dec: she answered "I can't cut the call"): only
# "you may" stays, for recorded messages ("When you have finished recording you may hang up")
_NOT_HANG_UP = _rx(rf"{_B}(?:मत|नहीं|नही|ना|पहले|क्यों|क्यूँ|क्यूं){_E}|\b(?:don'?t|do\s+not|not|never|before|why|did|didn'?t|"
                   r"you\s+may|when\s+you)\b")
_CLAUSE = re.compile(r"[।?!;,\n]|\.(?!\d)|\s(?:और|लेकिन|but|and|तो)\s")


def wants_to_end_call(text: str) -> bool:
    """"phone रखो", "call काट दो", "फोन रखता हूँ": they want to hang up. Not "call cut हो गया था" (the line dropped), "phone
    मत रखना", "phone रखने से पहले rate बता दो" or "please don't hang up": each used to get a goodbye (found 2026-11-30)."""
    return any(_HANG_UP.search(part) and not _NOT_HANG_UP.search(part) for part in _CLAUSE.split(_clean(text)))


# ---------------------------------------------------------------- bye and thanks
# "अब रखती हूँ" hangs up; "पर variant 1000 pieces का order रखते हैं" (call 69) is an order
_BYE = _rx(rf"{_B}(?:bye|goodbye|good\s?night|take\s+care|बाय|बाई\s+बाई|अलविदा|टेक\s+केयर){_E}"
           rf"|{_B}(?:ठीक\s+है|चलो|चलिए|ok|okay|ओके)\s*[,.]?\s*(?:जी\s+)?(?:नमस्ते|नमस्कार|राम\s+राम)\s*[।.!]?\s*$"
           rf"|(?:^|[।.!?,]\s*|{_B}(?:अब|चलो|चलिए|तो|फिर|मैं|है|अच्छा|जी|ok|okay|ओके|{_PHONE})\s+)(?:रखता|रखती)\s+(?:हूँ|हूं){_E}"
           rf"(?=\s*(?:[।.!,]|$|ना|जी|फिर|bye|बाय|नमस्ते|नमस्कार|thank|धन्यवाद|madam|मैडम|मैम|sir|सर|भाई|बेटा|बेटी))"
           rf"|{_B}(?:अब|{_PHONE})\s+रखते\s+हैं{_E}")
# they turn back to her after it: "bye बेटा, पानी की bottle ले ली ना? अच्छा bye। हाँ sorry, आप बोलिए" was said to a child
# (a blind practice call ended on it)
_BACK_TO_HER = _rx(
    rf"{_B}(?:हाँ|हां|हा|हम्म|जी|sorry|सॉरी|आप|अब|तो|फिर|आगे|madam|मैडम|मैम|tara|तारा)\s*[,।.!]?\s*(?:(?:जी|आप|अब|आगे)\s*,?\s*){{0,2}}"
    rf"(?:बोलो|बोलिए|बोलिये|बताओ|बताइए|बताइये|कहिए){_E}|{_B}(?:कह|बोल|बता|पूछ)\s+(?:रहे|रही|रहीं)\s+(?:थे|थी|थीं){_E}"
    r"|\b(?:go\s+(?:ahead|on)|tell\s+me|you\s+were\s+(?:saying|asking)|where\s+were\s+we)\b")
BYE_WORDS = 8  # a bye in a longer line may be for somebody else: the AI reads that one (end_reader)
_THANKS = _rx(rf"{_B}(?:thank\s*(?:you|u)|thanks|धन्यवाद|शुक्रिया|थैंक\s*(?:यू|्स)|थैंक्स){_E}")
_THANKS_ONLY_WORDS = 8  # "अच्छा जी, धन्यवाद। हम brands के लिए ... बना रहे हैं" (call 26) goes on: not a goodbye


# Before "(मैं) रखता हूँ" only these may stand in the same clause for it to be "I'm putting the phone down": "नमकीन और मसाले
# दोनों मैं रखता हूँ" says what they stock (phase 3, 14 Dec 2026: it ended a call as a goodbye).
_HANG_UP_WORDS = frozenset(
    "मैं हम अब चलो चलिए तो फिर जी ठीक है ok okay ओके अच्छा हाँ हां हम्म बस madam मैडम मैम sir सर भाई phone फोन फ़ोन call कॉल "
    "thank thanks you धन्यवाद शुक्रिया थैंक यू नमस्ते नमस्कार bye बाय".split())
_KEEP = _rx(r"(?:रखता|रखती)\s+(?:हूँ|हूं)")


def _stocks_not_bye(s: str, m: re.Match) -> bool:
    if not _KEEP.search(m.group(0)):
        return False
    clause = re.split(r"[।.!?,;]", s[:m.start() + len(m.group(0)) - len(m.group(0).lstrip())])[-1]
    clause = clause + " " + m.group(0)
    words = [w for w in _words(clause) if not _KEEP.fullmatch(w)]
    return any(w not in _HANG_UP_WORDS and w not in ("रखता", "रखती", "हूँ", "हूं") for w in words)


def _bye_ends(s: str) -> int:
    return max((m.end() for m in _BYE.finditer(s) if not _stocks_not_bye(s, m)), default=0)


def says_bye(text: str) -> bool:
    """They say bye, and don't turn back to her after it ("अच्छा bye। हाँ sorry, आप बोलिए")."""
    s = _clean(text)
    end = _bye_ends(s)
    return end > 0 and not _BACK_TO_HER.search(s, end)


def bye_to_somebody_else(text: str) -> bool:
    """The bye, and what was said before it, were for somebody near them: they turn back to her after it."""
    s = _clean(text)
    end = _bye_ends(s)
    return end > 0 and bool(_BACK_TO_HER.search(s, end))


def only_thanks(text: str) -> bool:
    """"धन्यवाद", "Okay thank you", "नहीं नहीं thank you": thanks and nothing else."""
    return bool(_THANKS.search(_clean(text))) and len(_words(text)) <= _THANKS_ONLY_WORDS


# ---------------------------------------------------------------- "don't call me"
# "call मत काटना" and "phone मत रखना" ask her to STAY, "कल आपका call back नहीं आया" is a complaint and "call back नहीं, आप इसी
# call पे बता दीजिए" (call 45) wants the answer now: each used to get "say sorry and end the call" (found 2026-11-30).
_CALL = r"(?:call|कॉल|काल|phone|फ़ोन|फोन)"
_CALL_DO = r"(?:कर(?!\s*रह)|लगा|मिला|किया\s+कर)"
_NO_CALLS = _rx(
    rf"{_B}मत\s+{_CALL}(?:\s*back)?\s*(?:{_CALL_DO}|$|[।.!,])"  # not "नहीं call": "मैंने नहीं call किया" is a wrong-number caller
    rf"|{_B}{_CALL}\s*(?:back\s+)?(?:मत|ना|न)\s+(?:{_CALL_DO}|कीजि)"
    rf"|{_B}{_CALL}\s*(?:back\s+)?नहीं\s+(?:करना(?!\s+(?:है\s+क्या|था))|करो|कीजि|करें|चाहिए)"
    r"|\b(?:don'?t|do\s+not|never|stop)\s+(?:call|calling|phone|ring)\b(?!\s+(?:drop|cut))"
    rf"|{_B}मना\s+(?:किया|करा|की|कर\s+(?:दिया|रख[ाी]))\s+(?:(?:था|थी|है|ना|न|तो)\s+)*{_CALL}\s+करने|{_CALL}\s+करने\s+(?:को|से|के\s+लिए)\s+मना"
    r"|\b(?:told|asked)\s+you\s+not\s+to\s+(?:call|phone|ring)\b"
    r"|\bno\s+more\s+(?:calls?|call\s*backs?)\b|\bno\s+(?:calls?|call\s*backs?)\s*(?:please|again|$|[.!,])")


# "अगर इतना लंबा समय लेने वाले हैं तो call मत करना" (call 103, 2026-12-01) is a worry with a condition. It ended the call and
# made the lead Do-Not-Call. Politeness is no condition ("if you don't mind, don't call me").
_CONDITION = _rx(rf"{_B}(?:अगर|यदि|agar|if|unless)(?![\w\u0900-\u0963])(?!\s+(?:you\s+don'?t\s+mind|possible|हो\s+सके|बुरा\s+न))")


def no_calls_if(text: str) -> bool:
    """They don't want calls only under a condition: what they are worried about comes first."""
    s = _clean(text).lower()
    m = _NO_CALLS.search(s)
    return m is not None and bool(_CONDITION.search(s[:m.start()]))


# "आज call मत कीजिए, कल सुबह कीजिए" (phase 3, 14 Dec 2026: it made the lead Do-Not-Call) and "रविवार को call मत करना,
# सोमवार को करना" put the call off: the "don't" only holds for now, today, a day or a time of day. Never "अब call मत करना"
# (= not any more), "आज के बाद call मत करना" (= from now on) or "कभी call मत करना".
_DAY = r"(?:कल|परसों|शाम|सुबह|दोपहर|रात|सोमवार|मंगलवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_ONLY_THEN = _rx(
    rf"{_B}(?:आज|अभी|इस\s+(?:time|समय|वक्त|वक़्त|हफ्ते|हफ़्ते|week)|{_DAY}|today|right\s+now|now|this\s+(?:week|time|morning|evening)|"
    r"(?:in\s+the\s+)?(?:morning|evening|afternoon|night)|on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?)"
    rf"(?:\s+(?:को|तो|के\s+(?:time|टाइम|दिन)|में|मुझे|हमें|आप|please|प्लीज़|प्लीज|plz|ज़रा|जरा|बिल्कुल))*\s*$")
_FROM_NOW_ON = _rx(rf"{_B}(?:कभी|दोबारा|फिर\s+से|आगे\s+से|बाद\s+से|के\s+बाद|ever|again|anymore|any\s+more|never)(?:{_E}|\s)")
_THEN_DO_CALL = _rx(
    rf"{_B}(?:{_DAY}|बाद\s+में|थोड़ी\s+देर\s+(?:में|बाद)|tomorrow|later|evening|morning|monday|tuesday|wednesday|thursday|"
    rf"friday|saturday|sunday)(?:\s+\S+){{0,4}}?\s+(?:{_CALL}\s*(?:back\s+)?)?(?:कर(?:ना|िए|िएगा|ो|ें|\s+(?:लेना|लीजिए|दीजिए|देना))|"
    rf"कीजिए|कीजिएगा|लगाना|लगाइए|call|ring)(?:{_E}|$)")


# English puts the time after it: "don't call now, call me tomorrow", "don't call me on sundays"
_ONLY_THEN_AFTER = _rx(r"\s*(?:me\s+|us\s+)?(?:right\s+)?(?:now|today|tonight|this\s+(?:week|time|morning|evening|afternoon)|"
                       r"(?:in\s+the\s+)?(?:morning|evening|afternoon)s?|at\s+(?:night|this\s+time)|during\s+\w+|"
                       r"on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|weekend)s?|before\s+\S+|after\s+\d)\b")
_CALL_ME_THEN = _rx(r"\b(?:call|ring|phone)\s+(?:me\s+|us\s+)?(?:back\s+)?(?:tomorrow|later|tonight|in\s+the\s+(?:morning|evening)|"
                    r"on\s+\w+day|next\s+week|after\s+\S+|at\s+\d)")


def no_calls_only_now(text: str) -> bool:
    """"Don't call" only for now, today, a day or a time of day, or followed by when to call instead: a call back."""
    s = _clean(text).lower()
    m = _NO_CALLS.search(s)
    if m is None:
        return False
    before = re.split(r"[।.!?,;]", s[:m.start()])[-1]
    if _FROM_NOW_ON.search(before) or _FROM_NOW_ON.search(s[m.start():m.end() + 12]):
        return False
    after = s[m.end():]
    return bool(_ONLY_THEN.search(before) or _THEN_DO_CALL.search(after) or _ONLY_THEN_AFTER.match(after)
                or _CALL_ME_THEN.search(after))


def asked_no_calls(text: str) -> bool:
    """They asked not to be called ("मत call करना", "call मत करो", "don't call me"), and not only under a condition
    or only for now ("आज call मत कीजिए, कल सुबह कीजिए" asks for a call tomorrow)."""
    return bool(_NO_CALLS.search(_clean(text).lower())) and not no_calls_if(text) and not no_calls_only_now(text)


# ---------------------------------------------------------------- turning the whole thing down, or a wrong number
_US = (r"(?:(?:हमें|मुझे|हमको|मुझको|मेरे\s+को|अभी|फिलहाल|अब|तो|भी|कुछ|कोई|किसी\s+चीज़\s+की|आपकी|आपका|आपके|ऐसी|इसकी|इस\s+चीज़\s+की|"
       r"(?:अलग|बाहर|कहीं\s+और|किसी\s+और)\s+से|नए|नई|packaging|पैकेजिंग|pouch(?:es)?|पाउच|packets?|पैकेट|service|सर्विस|की|का|"
       r"जी|madam|मैडम|मैम|sir|सर|ji|नहीं|नही)\s+)*")
_REFUSES = _rx(
    rf"{_B}(?:not\s+interested|no\s+interest|(?:interested|interest|इंटरेस्ट(?:ेड)?|रुचि|रूचि|दिलचस्पी)\s+(?:नहीं|नही)|"
    rf"(?:नहीं|नही)\s+(?:interested|इंटरेस्टेड))"
    rf"|^\s*{_US}(?:ज़रूरत|जरूरत|requirement|need|आवश्यकता)\s+(?:नहीं|नही)(?:\s+(?:है|है\s+जी|जी|थी))?\s*[।.!]?\s*$"
    rf"|^\s*(?:(?:हमें|मुझे|हमको|मेरे\s+को|अभी|फिलहाल|जी)\s+)*(?:(?:अलग|बाहर|कहीं\s+और|किसी\s+और)\s+से\s+)?"
    rf"(?:(?:कुछ(?:\s+भी)?|कोई|ऐसी|ऐसा|packaging|पैकेजिंग|pouch(?:es)?|पाउच|packets?|पैकेट)\s+){{1,3}}(?:(?:भी|वगैरह|की|का)\s+)?"
    rf"(?:नहीं|नही)\s+(?:चाहिए|चाहिये|लेना|लेनी|बनवाना|बनवानी)(?:\s+(?:है|जी))?\s*[।.!]?\s*$"
    rf"|{_LEAD_IN}(?:जाने|रहने)\s+(?:दो|दे|दीजिए|दीजिये|दें)(?:\s+(?:जी|ना|भाई|madam|मैडम))*\s*[।.!]?\s*$"
    r"|\b(?:we|i)\s+(?:don'?t|do\s+not)\s+(?:need|want)\s+(?:any(?:thing|\s+packaging|\s+pouches)?|it|this|packaging|pouches)\s*[.!]?\s*$"
    r"|\bleave\s+it\b|\bforget\s+it\b")
_SHORT_REFUSAL = _rx(r"(?:जाने|रहने)\s+(?:दो|दे|दीजिए|दीजिये|दें)")  # "mango shape का रहने दो, standup कर दो": only on its own
_WRONG_NUMBER = _rx(
    r"wrong\s+(?:number|person)|रॉन्ग\s+(?:नंबर|नम्बर)|गलत\s+(?:number|नंबर|नम्बर|जगह)|"
    r"(?:ऐसा|इस\s+नाम\s+का|वो)\s+कोई\s+(?:यहाँ\s+|यहां\s+|इधर\s+)?(?:नहीं|नही)|कोई\s+(?:\S+\s+)?(?:नाम\s+का\s+)?(?:यहाँ|यहां|इधर)\s+(?:नहीं|नही)")


def turns_us_down(text: str) -> bool:
    """They don't want any of it ("interested नहीं हूँ", "हमें ज़रूरत नहीं है", "रहने दीजिए", also as a part of a longer line:
    "मेरे packets भाई की factory से आते हैं, हमें कोई pouch नहीं चाहिए"). Not a detail they turn down ("center seal नहीं
    चाहिए", "sample kit रहने दो", "design की ज़रूरत नहीं है")."""
    s = _clean(text)
    return bool(_REFUSES.search(s)) or any(_REFUSES.search(part.strip()) and not _SHORT_REFUSAL.search(part.strip())
                                           for part in _CLAUSE.split(s))


# Words a refusal of everything may use, but also many small ones: the AI reads those before she answers (1 in 1,000 real
# lines). Never when they are about a detail ("sample kit रहने दो", "10 दिन नहीं चाहिए", "center seal नहीं चाहिए").
_MAYBE_NO = _rx(
    rf"(?:नहीं|नही)\s+(?:चाहिए|चाहिये|लेन[ाीे]|बनवान[ाीे]|मंगवान[ाीे]|मँगवान[ाीे])"
    rf"|(?:ज़रूरत|जरूरत|आवश्यकता|requirement|need|रुचि|रूचि|दिलचस्पी|interest\w*|इंटरेस्ट\w*)\s+(?:\S+\s+)?(?:नहीं|नही){_E}"
    rf"|(?:रहने|जाने)\s+(?:दो|दे|दीजिए|दीजिये|दें){_E}|{_B}छोड़(?:ो|िए|िये|\s+(?:दो|दीजिए)){_E}"
    # "कुछ लेना ही नहीं है", "नहीं लेंगे", "मना कर दिया था ना", "ना बोल दिया तो मतलब ना", "order नहीं देना", "change नहीं करना"
    rf"|(?:लेन[ाीे]|बनवान[ाीे]|मंगवान[ाीे]|मँगवान[ाीे]|चाहिए|चाहिये)\s+(?:(?:ही|भी|तो)\s+)*(?:नहीं|नही){_E}(?!\s+(?:तो|क्या))"
    r"|(?:नहीं|नही)\s+(?:लेंगे|लूँग[ाी]|लूंग[ाी]|बनवाएँगे|बनवाएंगे|बनवाऊँग[ाी]|बनवाऊंग[ाी])"
    rf"|{_B}मना\s+(?:कर|किया|बोल)|{_B}(?:ना|नहीं|नही|no)\s+(?:बोल|कह)\s+(?:दिया|चुक)|ज़?बरदस्ती"
    r"|(?:order|ऑर्डर|change)\s+(?:नहीं|नही)\s+(?:देन|कर)|\bsaid\s+no\b|\bno\s+means\s+no\b"
    r"|\bdon'?t\s+(?:need|want)\b|\bno\s+need\b|\bnot\s+(?:looking|required|interested)\b")
_DETAIL = _rx(
    r"sample|सैंपल|सैम्पल|सेम्पल|\bkit\b|किट|design|डिज़ाइन|डिजाइन|size|साइज|साइज़|window|विंडो|zip|ज़िप|जिप|foil|फॉइल|matte|मैट|gloss|"
    r"ग्लॉस|colou?r|कलर|रंग|layer|लेयर|valve|वाल्व|notch|seal|सील|side|साइड|stand|स्टैंड|spout|स्पाउट|टोंटी|shape|शेप|type|टाइप|"
    r"quad|center|vacuum|(?<!उसी\s)(?<!उस\s)दिन|days?|week|हफ़्त|हफ्त|महीन|month|gram|ग्राम|kg|किलो|\d|call|कॉल|phone|फ़ोन|फोन|whatsapp|catalog|"
    r"quantity|pieces?|rate|price|logo")


def maybe_no(text: str) -> bool:
    """A line that may turn the whole thing down, in words turns_us_down isn't sure about ("नहीं चाहिए Madam", "हमें बाहर से
    लेने की ज़रूरत ही नहीं पड़ती")."""
    s = _clean(text)
    return not turns_us_down(s) and any(_MAYBE_NO.search(part) and not _DETAIL.search(part) for part in _CLAUSE.split(s))


def wrong_number(text: str) -> bool:
    return bool(_WRONG_NUMBER.search(_clean(text)))


# ---------------------------------------------------------------- busy now, call later
_TALK = r"(?:call|कॉल|phone|फ़ोन|फोन|बात)"
_BUSY = _rx(
    rf"{_B}(?:busy|बिज़ी|बिजी|व्यस्त){_E}|(?:meeting|मीटिंग)\s+(?:में|चल)|in\s+a\s+meeting|driving|ड्राइव\s+कर|गाड़ी\s+चला|"
    rf"काम\s+में\s+(?:हूँ|हूं|लगा|लगी)|"
    rf"(?:hospital|हॉस्पिटल|अस्पताल|पूजा|शादी|function|फंक्शन|exam|class|क्लास)\s+(?:में|पर|पे)\s+(?:(?:अभी|ही)\s+)?(?:हूँ|हूं|बैठ[ाीे]){_E}|"
    rf"{_B}बाद\s+में\s+(?:(?:मुझे|हमें|मुझसे|हमसे|आप|फिर|कभी|ही)\s+)*{_TALK}|{_B}{_TALK}\s+(?:(?:कर|करो|करना|कीजिए)\s+)?बाद\s+में|"
    rf"^\s*(?:अभी\s+(?:नहीं|नही)\s*,?\s*)?(?:थोड़ी\s+देर\s+)?बाद\s+में\s*[।.!]?\s*$|"
    rf"{_B}अभी\s+(?:(?:मैं|हम|मेरी|मुझसे)\s+)*(?:(?:बात|discuss|डिस्कस)\s+(?:(?:नहीं|नही)\s+(?:कर|हो)|कर\s+(?:नहीं|नही))|"
    rf"free\s+(?:नहीं|नही)|(?:नहीं|नही)\s+(?:बात|discuss|डिस्कस))|"
    rf"{_B}(?:अब|आज|फिलहाल|इस\s+(?:time|समय|वक्त|वक़्त))\s+(?:(?:मैं|हम|मेरी|मुझसे|और)\s+)*बात\s+(?:नहीं|नही)\s+(?:हो|कर)\s+"
    rf"(?:पाए|पाये|पाऊँ|पाऊं|पाएँ|पा\s+रह|सक)|"  # "गाड़ी आ गई, अब बात नहीं हो पाएगी" (she asked for the pouch size)
    r"\b(?:call|talk|speak|ring)\s+(?:(?:to\s+)?(?:me|you|back)\s+)*(?:later|tomorrow|after\s+(?:some\s+time|sometime))\b|\bcan'?t\s+talk\b|"
    r"\b(?:not|isn'?t)\s+a\s+good\s+time\b|\bsome\s+other\s+time\b|\btry\s+(?:me\s+)?(?:again\s+)?(?:later|tomorrow)\b")
# a crowd in the shop, little time: busy too, but not for someone who wants it quickly now ("भीड़ है, जल्दी बोलो") or needs
# the pouches quickly ("time नहीं है, जल्दी चाहिए")
_LITTLE_TIME = _rx(
    rf"(?:time|टाइम|समय|वक्त|वक़्त)\s+(?:(?:ज़्यादा|ज्यादा|इतना|बिल्कुल|अभी|ही)\s+)?(?:नहीं|नही)(?:\s+(?:है|मिल|ज़्यादा|ज्यादा)|\s*[।.!,]|\s*$)|"
    rf"(?:ज़्यादा|ज्यादा|इतना)\s+(?:time|टाइम|समय|वक्त|वक़्त)\s+(?:नहीं|नही)|{_B}(?:भीड़|rush)\s+(?:है|लगी|बहुत|चल|ज़्यादा|ज्यादा)")
_WANTS_IT_NOW = _rx(r"जल्दी\s+(?:से\s+)?(?:बोल|बता)|short\s+में|चाहिए|चाहिये|delivery|डिलीवरी|order|ऑर्डर")
_CALL_THEN = r"(?:कर(?:ना|िए|िएगा|ो|ें|ेंगे|ते\s+हैं|\s+(?:देना|लेना|दीजिए|लीजिए))|कीजिए|कीजिएगा|लगाना|लगाइए)"
_ON_THE_DAY = (rf"{_DAY}\s+(?:(?:को|में|के\s+time|फिर|मुझे|हमें|(?:\S+\s+){{1,3}}?बजे(?:\s+के\s+(?:आसपास|बाद))?|{_DAY})\s+)*")
_CALL_LATER = _rx(
    rf"{_B}{_ON_THE_DAY}{_TALK}\s*(?:back\s+)?{_CALL_THEN}{_E}"
    rf"|{_B}{_ON_THE_DAY}पूछ(?:ना|िए|िएगा|ो|\s+(?:लेना|लीजिए|लीजिएगा|लो)){_E}"  # "बाकी कल ग्यारह बजे के बाद पूछ लीजिए"
    rf"|{_B}{_TALK}\s+(?:(?:फिर|आप|अब|मुझे|हमें|आपसे)\s+)*{_ON_THE_DAY}{_CALL_THEN}{_E}"  # "बाकी बात कल करते हैं"
    rf"|{_B}{_TALK}\s*(?:back\s+)?{_CALL_THEN}\s+(?:(?:मुझे|हमें|फिर|आप)\s+)*(?:{_DAY}|थोड़ी\s+देर){_E}"  # "call करो कल शाम"
    rf"|{_B}(?:देर|घंटे|घंटा|मिनट|minutes?|hours?|lunch|लंच)\s+(?:के\s+)?(?:बाद|में)\s+(?:(?:मुझे|हमें|फिर|आप)\s+)*"
    rf"{_TALK}\s*(?:back\s+)?{_CALL_THEN}{_E}"
    rf"|{_B}(?:घंटे|घंटा|मिनट|minutes?|hours?)\s+(?:के\s+)?बाद\s+(?:(?:फिर|आप)\s+)*(?:करो|करना|करिए|करिएगा|कीजिए|कीजिएगा){_E}"
    rf"|\S+\s+के\s+बाद\s+(?:(?:मुझे|हमें|फिर|ही)\s+)*{_CALL}\s+(?:करने\s+को|करना|करिए|करिएगा|कीजिए|कीजिएगा){_E}")  # "दिवाली के बाद phone करना"


_BUSY_WORD = _rx(rf"{_B}(?:busy|बिज़ी|बिजी|व्यस्त){_E}")
# "Season में बहुत busy रहते हैं, इसलिए जल्दी चाहिए" (phase 3, 14 Dec 2026: read as "can't talk now"): busy as a habit or in a
# season, or said as the reason they need it quickly, is no "call me later"
_BUSY_HABIT = _rx(rf"{_B}(?:busy|बिज़ी|बिजी|व्यस्त)\s+(?:(?:ही|भी|बहुत|काफी|काफ़ी)\s+)*(?:रहते|रहता|रहती|रहें|होते|होता|होती){_E}"
                  rf"|{_B}(?:season|सीज़न|सीजन|त्योहार|त्यौहार|festival|दिवाली|diwali|शादी\s+के|peak|पीक)")
_URGENT = _rx(rf"{_B}(?:इसलिए|इसीलिए|so)\s+(?:\S+\s+){{0,3}}?(?:जल्दी|urgent|fast|quick)|जल्दी\s+(?:से\s+)?(?:चाहिए|चाहिये|"
              rf"बनवा|बना|भेज|deliver|डिलीवर|ready|रेडी)|{_B}urgent(?:ly)?{_E}|need\s+(?:it|them)\s+(?:fast|quickly|urgently|soon)")


def is_busy(text: str) -> bool:
    """They can't talk now ("अभी busy हूँ", "meeting में हूँ", "बाद में call करना", "shop में भीड़ है"). Not "sample kit बाद में
    decide करते हैं" (call 98: she then pushed a call back three times), not "जल्दी बताओ" (they want the answer now), and not
    "season में busy रहते हैं, इसलिए जल्दी चाहिए" (a busy season is why they need it quickly)."""
    s = _clean(text)
    m = _BUSY.search(s)
    if m and _BUSY_WORD.fullmatch(m.group(0)) and (_BUSY_HABIT.search(s) or _URGENT.search(s)):
        # only the bare word matched: look for another way of saying "not now" in the rest of the line
        m = next((x for x in _BUSY.finditer(s) if not _BUSY_WORD.fullmatch(x.group(0))), None)
    return bool(m) or (bool(_LITTLE_TIME.search(s)) and not _WANTS_IT_NOW.search(s))


def needs_it_quickly(text: str) -> bool:
    """They need the pouches quickly ("इसलिए जल्दी चाहिए", "urgent है"): urgency, a buying signal."""
    return bool(_URGENT.search(_clean(text)))


def wants_later(text: str) -> bool:
    """Not now: they are busy, or name a time to be called ("call करो कल शाम", "कल बात करें")."""
    return is_busy(text) or bool(_CALL_LATER.search(_clean(text))) or no_calls_only_now(text)


def wants_to_stop(text: str) -> bool:
    """Said over her greeting, these stop it: hang up, don't call me, busy, not interested, wrong number."""
    return (wants_to_end_call(text) or asked_no_calls(text) or is_busy(text) or turns_us_down(text) or wrong_number(text))


# ---------------------------------------------------------------- "I'll let you know"
_LATER_FROM_US = _rx(
    rf"{_B}(?:मैं|हम)\s+(?:(?:आपको|आपसे|फिर|बाद\s+में|second\s+time|दोबारा|कल|सोचकर|सोच\s+के|देखकर|देख\s+के|खुद|ही|जल्दी)\s+)*"
    rf"(?:(?:{_TALK}|contact|कॉन्टैक्ट|message|मैसेज|whatsapp|inform)\s*(?:back\s+)?कर(?:ूँग|ूंग|ेंगे|त[ाीे]\s+(?:हूँ|हूं|हैं)|\s+(?:दूँग|दूंग|देंगे|देत[ाीे]))"
    rf"|बता(?:ऊँग|ऊंग|एंगे|एँगे|त[ाीे]\s+(?:हूँ|हूं|हैं)|\s+(?:दूँग|दूंग|देंगे|देत[ाीे]\s+(?:हूँ|हूं|हैं))))"
    rf"|{_B}(?:मैं|हम)\s+(?:[^\s।?!]+\s+){{1,6}}?(?:खुद|फिर|वापस|बाद\s+में|आपसे|आपको)\s+(?:(?:से|ही|खुद|आपको|आपसे)\s+)*"  # "मैं समूह में
    rf"(?:{_TALK}|contact|कॉन्टैक्ट|message|मैसेज|whatsapp)\s*(?:back\s+)?कर(?:ूँग|ूंग|ेंगे|\s+(?:दूँग|दूंग|लूँग|लूंग|देंगे|लेंगे))"  # पूछकर खुद phone करूँगी"
    rf"|{_LEAD_IN}(?:मैं|हम)\s+(?:देखता|देखती|देखते)\s+(?:हूँ|हूं|हैं)(?:\s+(?:चलो|चलिए|ना|जी))*\s*[।.!]?\s*$"
    r"|\b(?:i|we)(?:'ll|\s+will)\s+(?:(?:definitely|surely)\s+)?(?:let\s+you\s+know|get\s+back|call\s+you|contact\s+you|reach\s+out|message\s+you|revert)\b")


def will_contact_us(text: str) -> bool:
    """"हम second time आपको contact करेंगे", "ठीक है मैं देखता हूँ चलो", "I'll let you know"."""
    return bool(_LATER_FROM_US.search(_clean(text)))


# ---------------------------------------------------------------- "is there anything else?" - "no"
# "कोई और company use करते हैं?", and after a no to gutka "कोई और product है आपके पास?"
_THEIRS = r"(?!\s+(?:company|कंपनी|supplier|सप्लायर|vendor|brand|ब्रांड|packaging|products?|प्रोडक्ट))"
_WRAP_UP = _rx(rf"और\s+कुछ|कुछ\s+और|(?:कोई\s+और|और\s+कोई|any\s+other){_THEIRS}|anything\s+(?:else|more)|something\s+else")
_NOTHING_MORE = {"नहीं", "नही", "ना", "no", "nope", "nothing", "बस", "ठीक", "है", "हैं", "जी", "मैम", "मैडम", "madam", "maam",
                 "ma'am", "ma", "am", "sir", "सर", "ok", "okay", "ओके", "अभी", "के", "लिए", "इतना", "ही", "चलिए", "चलो", "that's",
                 "that", "s", "all", "fine", "कुछ", "और", "तो", "भी", "हाँ", "done", "it", "else", "for", "now", "i'm", "good",
                 "thanks", "thank", "you", "धन्यवाद", "शुक्रिया", "अच्छा", "सब", "हो", "गया", "समझ", "clear", "अब", "बहुत",
                 "hmm", "hm", "हम्म", "हूँ", "अह", "uh", "um"}
_NO_WORDS = {"नहीं", "नही", "no", "nope", "nothing", "बस", "all", "done", "clear"}  # ("ठीक है" only reacts: call 72 went on)
_PLAIN_NO = {"नहीं", "नही", "ना", "no", "nope", "जी", "मैडम", "मैम", "madam", "sir", "सर", "अभी", "तो", "ठीक", "है", "ok",
             "okay", "ओके", "हाँ", "अच्छा"}


def asks_anything_else(agent_text: str) -> bool:
    """Her last question was "और कुछ जानना है?" / "Anything else?"."""
    questions = re.findall(r"[^।.?!？]*[?？]", agent_text or "")
    return bool(questions) and bool(_WRAP_UP.search(_clean(questions[-1])))


# left open without a question: "कोई और बात हो तो बताइए"
_INVITES = _rx(r"(?:कुछ|कोई|और)\s+(?:और|भी|बात|सवाल|मदद|कुछ)\s+(?:\S+\s+){0,4}?(?:हो|है|चाहिए)(?:\s+तो|,\s+तो)\s+(?:\S+\s+)?बताइए|"
               r"if\s+(?:there'?s|you\s+(?:have|need))\s+any(?:thing|\s+(?:other|more))")


def left_open(agent_text: str) -> bool:
    """She asked whether there is anything else, or left it open for them."""
    return asks_anything_else(agent_text) or bool(_INVITES.search(_clean(agent_text)))


_NO_FIRST = _rx(rf"^\s*(?:(?:जी|अच्छा|ठीक\s+है|okay|ok)\s*[,।.]?\s*)*(?:(?:नहीं|नही|no|nope){_E}|बस\s+(?:इतना\s+ही|यही|हो\s+गया))")
_THATS_ALL = _rx(rf"{_B}(?:बस|इतना\s+ही|(?:और\s+)?कुछ\s+(?:नहीं|नही)){_E}|\bthat'?s\s+(?:all|it)\b|\bnothing\s+(?:else|more)\b")
# (also "नहीं नहीं कुछ नहीं continue", call 37: go on)
_MORE_TO_SAY = _rx(rf"{_B}(?:चाहिए|चाहिये|लेकिन|मगर|but|एक\s+(?:और|बात|चीज़)|जानना|पूछना|बताइए|बताओ|बता\s+द|सवाल|question|rate|रेट|"
                   rf"continue|carry\s+on|go\s+on|आगे(?=\s+(?:बोल|बता|बढ़|चल|की){_E}|\s+(?:बोल|बता|बढ़|चल)|\s*[।.!?,]|\s*$)|"
                   rf"जारी|बोलो|बोलिए|बोलते){_E}")
# "बस इतना ही पूछना था", "यही जानना था": they have asked what they wanted to know
_ASKED_IT = _rx(rf"{_B}(?:(?:अभी|मुझे|हमें|तो|बस)\s+)*(?:इतना\s+ही|यही|बस\s+इतना)\s+(?:(?:तो|सब|ही)\s+)?(?:पूछन|जानन)[ाी]\s+(?:था|थी|थे){_E}"
                r"|\bthat(?:'s|\s+is|\s+was)\s+(?:all|everything)\s+(?:i|we)\s+(?:wanted|needed|had)(?:\s+to\s+(?:ask|know))?")


_NO_MORE_QUESTIONS = _rx(r"कोई\s+(?:और\s+)?(?:सवाल|question|बात|doubt)\s+(?:नहीं|नही)|\bno\s+(?:more|other|further)\s+questions\b")


def no_thats_all(text: str) -> bool:
    """"नहीं, अभी इतना ही", "नहीं, बस जल्दी contact करो", "बस pouch चाहिए, अभी कोई और सवाल नहीं": a no to "anything else?"
    in a longer line."""
    s = _clean(text)
    return (bool(_NO_MORE_QUESTIONS.search(s)) or (_ASKED_IT.search(s) is not None and not _MORE_TO_SAY.search(without_asked_it(s)))
            or (bool(_NO_FIRST.search(s) and _THATS_ALL.search(s)) and not _MORE_TO_SAY.search(s)))


def without_asked_it(text: str) -> str:
    """The line without "बस यही पूछना था": those words ask nothing."""
    return " ".join(_ASKED_IT.sub(" ", _clean(text)).split())


def nothing_more(text: str) -> bool:
    """"नहीं, बस", "नहीं नहीं ठीक है मैम", "that's all": every word of it says there is nothing more. Not "ठीक है", "okay"
    or "ठीक है ना" alone."""
    words = _words(_clean(text))
    if not all(w in _NOTHING_MORE for w in words):
        return False
    first = next((w for w in words if w not in ("जी", "हाँ", "अच्छा")), "")
    return first == "ना" or bool(_NO_WORDS.intersection(words))


# ---------------------------------------------------------------- her goodbyes
_GOODBYE = _rx(
    rf"याद\s+(?:(?:ज़रूर|जरूर)\s+)?(?:कीजिए|कीजिएगा|करिए|करिएगा|करना|रखिए|रखिएगा)"
    rf"|feel\s+free\s+to\s+(?:reach|contact|call)|whenever\s+you\s+need\s+(?:packaging|us|anything)"
    rf"|have\s+a\s+(?:\w+\s+)?(?:day|evening|weekend)|आपका\s+दिन\s+(?:(?:बहुत|भी)\s+)?(?:अच्छा|शुभ|मंगल)|शुभ\s+दिन"
    rf"|(?:time|टाइम|समय|वक्त|वक़्त)\s+(?:देने|निकालने)\s+के\s+लिए|thank(?:s|\s+you)\s+(?:so\s+much\s+)?for\s+your\s+time"
    rf"|(?:आपसे|आपके\s+साथ)\s+बात\s+कर(?:के|ने\s+में)\s+(?:अच्छा|खुशी|ख़ुशी)"
    rf"|(?:disturb|डिस्टर्ब|परेशान)\s+(?:कर|किय)\S*\s+(?:(?:के\s+लिए|उसके\s+लिए)\s+)?(?:sorry|सॉरी|माफ़|माफ|क्षमा)|sorry\s+(?:for|to)\s+(?:the\s+)?disturb"
    rf"|(?:फिर|बाद\s+में)\s+(?:कभी\s+)?बात\s+(?:कर(?:ेंगे|ते\s+हैं)|कर\s+लेंगे|होगी)|बात\s+कर\s+लेंगे|talk\s+to\s+you\s+(?:later|soon)"
    rf"|{_B}(?:bye|goodbye|take\s+care|अलविदा){_E}")
_THANKS_FOR_CALLING = _rx(r"(?:call|कॉल|phone|फ़ोन|फोन)\s+करने\s+के\s+लिए\s+(?:(?:बहुत\s+)?(?:thank|धन्यवाद|शुक्रिया|थैंक))"
                          r"|thank(?:s|\s+you)\s+(?:so\s+much\s+)?for\s+(?:calling|the\s+call|your\s+call)")


def is_goodbye(sentence: str, *, first_reply: bool = False) -> bool:
    """A sentence that only belongs in a goodbye. An inbound call's first reply may thank them for calling."""
    s = _clean(sentence)
    if not s or s.endswith(("?", "？")):
        return False  # "बाद में बात करेंगे तो कब?" asks them something
    return bool(_GOODBYE.search(s)) or (not first_reply and bool(_THANKS_FOR_CALLING.search(s)))


# ---------------------------------------------------------------- the decision
class Ending(NamedTuple):
    ok: bool
    why: str            # for the log: why it may end, or what is missing
    unsure: bool = False  # nothing says either way: a goodbye the model wrote gets a second opinion (end_reader)


_ABOUT_CALLING_BACK = _rx(r"call|कॉल|phone|फ़ोन|फोन|बजे|समय|टाइम|\btime\b|कब\s|बात\s+कर")
_AGREES = {unicodedata.normalize("NFC", w) for w in (
    "हाँ हां हा हौ हव जी ठीक है ok okay ओके अच्छा बढ़िया चलेगा चलो चलिए सही बिल्कुल बिलकुल तो फिर ना बेटा बेटी madam मैडम मैम "
    "sir सर sure fine yes yeah right good great perfect done that works thank you thanks धन्यवाद शुक्रिया").split()}


def only_agrees(text: str) -> bool:
    """"हाँ ठीक है", "okay", "हौ, ठीक है बेटा": nothing but a yes."""
    words = _words(_clean(text))
    return bool(words) and all(w in _AGREES for w in words)


_GOES_ON = _rx(rf"{_B}(?:बोलो|बोलिए|बोलिये|बताओ|बताइए|बताइये|(?:बोल|बता)\s+(?:लो|दो|दीजिए)|अभी\s+(?:ही\s+)?(?:बात|बोल|बता)\S*){_E}|"
               r"\b(?:go\s+ahead|tell\s+me|go\s+on)\b")


_A_CALL = _rx(r"call|कॉल|phone|फ़ोन|फोन")
_A_TIME = _rx(r"बजे|समय|टाइम|\btime\b|\bwhen\b|कब(?!\s+तक)")
_THE_ORDER = _rx(r"packaging|पैकेजिंग|pouch|पाउच|design|डिज़ाइन|डिजाइन|order|ऑर्डर|ready|delivery|launch|चाहिए")


def asks_when_to_call(last: str) -> bool:
    """Her last question asked when (or whether) to call them, not when their design or order is ready."""
    return _asks_when(last)


def _asks_when(last: str) -> bool:
    """Her last question is when, or whether, to call them. Not "क्या मैं आपसे 2 मिनट बात कर सकती हूँ?" (the greeting: "कल call
    करना" is no answer to that, but "not now") and not "packaging कब तक चाहिए?"."""
    questions = re.findall(r"[^।.?!？]*[?？]", _clean(last))
    if not questions or not last.rstrip().endswith(("?", "？")):
        return False
    return bool(_A_CALL.search(questions[-1]) or (_A_TIME.search(questions[-1]) and not _THE_ORDER.search(questions[-1])))


_TIME_WORDS = _AGREES | {unicodedata.normalize("NFC", w) for w in (
    "कल परसों आज शाम सुबह दोपहर रात को के की बाद तक में से बजे आसपास आस पास करीब साढ़े सवा पौने एक दो तीन चार पाँच पांच छह छः सात आठ नौ दस "
    "ग्यारह बारह तीस पंद्रह पैंतालीस डेढ़ ढाई सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार monday tuesday wednesday thursday "
    "friday saturday sunday tomorrow today morning evening at pm am call कॉल phone फ़ोन फोन करो करना कीजिए करिए करिएगा करें confirm "
    "पक्का नहीं नही ही").split()}


def only_a_time(text: str) -> bool:
    """"नहीं, कल शाम साढ़े चार बजे, ठीक है?": the time of the call back and nothing else."""
    words = _words(_clean(text))
    return (bool(words) and all(w in _TIME_WORDS or re.fullmatch(r"\d{1,2}(?::\d{2})?", w) for w in words)
            and bool(re.search(rf"{_DAY}|बजे|\d", _clean(text), re.IGNORECASE)))


def talks_on(text: str, last: str) -> bool:
    """After "not now" they talk about something else again: more than "ठीक है" or a time for the call back (also in reply
    to her question about it; `last` is what she had said before)."""
    return bool(_GOES_ON.search(_clean(text))) or not (only_agrees(text) or only_a_time(text) or _asks_when(last))


Lines = frozenset[tuple[str, str]]  # (their line, what she had said just before it)


def put_off(history: list[dict[str, Any]], later: Lines = frozenset()) -> bool:
    """They can't talk now: they were busy, or asked on their own to be called later (not as the answer to her "कब call
    करूँ?": that customer is still talking to us), and since then have only agreed or named a time. later: the lines the
    AI read that way (line_reader)."""
    last, state = "", False
    for m in history:
        said = str(m.get("content") or "")
        if m.get("role") == "assistant":
            last = said
        elif m.get("role") == "user":
            if is_busy(said) or ((wants_later(said) or (said, last) in later) and not _asks_when(last)):
                state = True
            elif talks_on(said, last):
                state = False
    return state


def read_later(history: list[dict[str, Any]], text: str, later: Lines) -> bool:
    """The AI read `text` as "not now", and it isn't the answer to when we should call them."""
    last = next((str(m.get("content") or "") for m in reversed(history) if m.get("role") == "assistant"), "")
    return (text, last) in later and not _asks_when(last)


def not_now(history: list[dict[str, Any]], text: str, later: Lines = frozenset()) -> bool:
    """With `text` they don't want to talk now (`history` is everything before it): she asks none of her questions."""
    return (wants_later(text) or read_later(history, text, later)
            or (put_off(history, later) and not _GOES_ON.search(_clean(text))))


def may_end(text: str, history: list[dict[str, Any]], *, asks: bool, complains: bool, unclear: bool,
            questions_left: bool, step_given: bool = False, later: Lines = frozenset()) -> Ending:
    """Whether the customer's line (`text`; `history` is the conversation before it) lets this call end.

    asks: the line asks us something. complains: "I already told you". unclear: nobody could make the line out.
    questions_left: questions she still has to ask: then a plain "no" to a quiet-moment "और कुछ जानना है?" only means
    they have no question themselves. step_given: what she had just said gave our next step. later: the lines the AI read
    as "not now"."""
    if unclear:
        return Ending(False, "their words weren't clear")
    if wants_to_end_call(text):
        return Ending(True, "they asked to hang up")
    if asked_no_calls(text):
        return Ending(not asks, "they don't want calls")  # (asked something too: the answer comes first)
    if wrong_number(text):
        return Ending(True, "wrong number")
    if turns_us_down(text) and not asks:  # ("मैंने कहा, हमें कोई packaging नहीं चाहिए" is no complaint about a question)
        return Ending(True, "they don't want it")
    if complains or asks:
        return Ending(False, "they complained" if complains else "they asked something")
    if says_bye(text):
        if len(_words(text)) > BYE_WORDS:
            return Ending(False, "a bye among other words", unsure=True)
        return Ending(True, "they said bye")
    agent = [str(m.get("content") or "") for m in history if m.get("role") == "assistant"]
    last = agent[-1] if agent else ""
    if wants_later(text) or read_later(history, text, later):
        return Ending(True, "they are busy")
    if _ABOUT_CALLING_BACK.search(_clean(last)) and put_off(history, later) and not_now(history, text, later):
        return Ending(True, "the call back is settled" if only_agrees(text) else "they are busy")
    if will_contact_us(text):
        return Ending(True, "they will contact us")
    theirs = [str(m.get("content") or "") for m in history if m.get("role") == "user"]
    if left_open(last) and (nothing_more(text) or no_thats_all(text)):
        if (questions_left and all(w in _PLAIN_NO for w in _words(_clean(text)))
                and not (theirs and only_thanks(theirs[-1]))):  # "thank you" - "और कुछ?" - "नहीं": they are done
            return Ending(False, "they have no question, she still has some")
        return Ending(True, "nothing more")
    if not questions_left and only_agrees(text) and only_agrees(last) and theirs and only_agrees(theirs[-1]):
        return Ending(True, "nothing more")  # "ठीक है" - "जी, ठीक है।" - "ठीक है": both sides have nothing left to say
    asked_them = last.rstrip().endswith(("?", "？")) and not asks_anything_else(last)
    said_goodbye = bool(last) and is_goodbye(re.split(r"(?<=[।.!?])\s+", last.strip())[-1]) and not asked_them
    if only_thanks(text):
        if asked_them:
            return Ending(False, "thanks is no answer to her question")
        if questions_left and not (left_open(last) or step_given or said_goodbye):
            return Ending(False, "thanks for an answer, she still has questions", unsure=True)
        return Ending(True, "thanks and nothing else")
    if said_goodbye:
        return Ending(True, "she had already said goodbye")
    if len(agent) <= 1 and nothing_more(text) and "नहीं" in _words(_clean(text)):
        return Ending(True, "they said no to talking")
    return Ending(False, "they haven't asked to stop", unsure=True)
