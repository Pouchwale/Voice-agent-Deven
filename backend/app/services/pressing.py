"""A customer who keeps asking for what only our expert can give: the rate, a delivery date, where to send the design.

In four practice calls a seed dealer asked for these again and again and was told "our expert will ..." in most replies
(12 of 19, 11 of 19, 14 of 21, 18 of 21). The calls dragged on and he got angry (the user, 2026-12-01). A rule "say it once"
couldn't help, because he kept asking. The rules now, as the user chose them:

- The first two times she answers as usual. Her second answer is never nearly the first one again (other_words).
- The THIRD time she says the closing message (CLOSING, the user's own words): it is noted, our expert gets it, is there
  anything else? Once in a call. After it she asks none of her list questions, until they bring up another product or ask
  what she needs from them.
- They only ask for the same thing again: one short reply (SHORT). Once more: a polite goodbye (GOODBYE), and she ends the
  call. Those are the only calls she ends without the customer wanting it (endings.py).
- Anything new in their line gets a normal answer, also in the same line as the third ask.
- In between, "our expert will ..." isn't added to replies about something else (said_before).

Each thing counts on its own, once for each time they speak: "rate?" - "delivery date?" - "rate?" is two asks for the rate.
Several lines of theirs in a row are one time. These lines are said by code, without the AI (session._respond).
Everything here is pure (text in, answer out).
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from types import MappingProxyType
from typing import Any, Mapping, NamedTuple, Sequence

from .call_memory import _TIME
from .numbers import SPOKEN_NUMBER
from .refused import another_product

RATE, DATE, SEND = "rate", "date", "send"
PRESSED_FOR = {RATE: "the rate", DATE: "the delivery date", SEND: "a number or where to send their design"}  # in words
CLOSE_AT = 3  # the ask that gets the closing message

_DEV = r"ऀ-ॣ०-ॿ"
_B, _E = rf"(?<![\w{_DEV}])", rf"(?![\w{_DEV}])"
_W = r"[^\s,।?!;]+"  # any word


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


def _clean(text: str) -> str:
    """One spelling, and every sentence ends with a "।" ("Saturday tak ho jayega. rate kitna hai?" is two)."""
    return re.sub(r"\.(?=\s|$)", "।", " ".join(unicodedata.normalize("NFC", text or "").replace("’", "'").split()))


# ---------------------------------------------------------------- what they ask for
# small words between what they want and "tell me": "rate और delivery भी जल्दी से बता दो"
_GLUE = (r"(?:[\s,]+(?:और|भी|तो|ही|का|की|के|पे|पर|को|सब|कुछ|एक|बार|जल्दी|जल्द|से|सीधा|सीधे|अभी|पहले|अब|बस|मुझे|हमें|हमको|मेरे|मैंने|आप|आपका|"
         r"आपकी|आपके|अपना|अपनी|यहाँ|यहां|ज़रा|जरा|जी|मैडम|madam|please|exact|final|total|per|piece|date|तारीख|time|delivery|डिलीवरी|rates?|price|"
         r"details?|वेट|वगैरह|वगैरा|साथ|बारे|में|थोड़ा|थोड़ी|सा|तक|फोन|phone|अंदाज़ा|अंदाजा|andaza|idea|the|your|a|an|me|us|of|for|this|about|and|also|aur|bhi|toh|to|hi|ka|"
         r"ki|ke|pe|par|ko|kuch|jaldi|se|seedha|sidha|abhi|pehle|ab|bas|mujhe|hume|aap|aapka|aapke|yahan|zara|baare|mein|thoda|वो|कोई|सही|बता|"
         r"whats\s*app|व्हाट्सएप|contact|mobile))")
_TELL = (rf"{_B}(?:बता(?!\s+(?:दिय|दी|दे|दो|चुक|रह|सक|पा|तो))(?=\s)|"
         rf"बता(?:ओ|इए|इये|इएगा|एँ|एं|ना|ने|ओगे|ओगी|\s+(?:दो|दीजिए|दीजिये|दें|दे|सकत\S*|पाओ\S*|पाएँग\S*|पाएंग\S*))|बताए(?:ँगे|ंगे)|"
         rf"(?:सुना|लिखवा)\s+(?:दो|दीजिए|दीजिये)|बोल(?:ो|िए|िये|\s+(?:दो|दीजिए|दीजिये))|सांगू|सांगा|दीजिए|दीजिये|"
         rf"दे\s+(?:ही\s+|भी\s+)?(?:दो|दीजिए|सकत[ेी](?!\s+(?:हूँ|हूं))|पाओ\S*|पाएँगे|पाएंगे)|"
         r"दो(?!\s*[-–]?\s*(?:तीन|teen|चार|designs?|डिज़ाइन|डिजाइन|बार|दिन|महीने|हफ़्ते|हफ्ते|सौ|हज़ार|हजार|लाख|products?|जगह|minute|मिनट|अलग|तरह|type|pouch))|"
         r"(?:confirm|clear|final|fix|पक्का|पक्की|कन्फर्म|फाइनल)\s+(?:कर(?:ो|िए|ना|के|\s+(?:दो|दीजिए|दें))|कीजिए|kar(?:o|iye|\s+do)?)|"
         r"batao|bata\s+do|bataiye|bata\s+sakt\w+|bolo|bol\s+do|do(?=\s*(?:$|[,।.!?;]))|tell|give|share)" + _E)
_WANT = rf"{_B}(?:चाहिए|चाहिये|जानना|जानने|जाननी|chahiye|janna){_E}"
_PIECE = rf"{_B}(?:pouch(?:es)?|पाउच|पाउंच|packets?|पैकेट|piece|पीस|नग|थैली|unit|bag)"
_RATE_WORD = rf"{_B}(?:rates?|prices?|pricing|cost|costing|quotation|रेट्?स?|प्राइस|प्राइज|प्राइसिंग|कीमत|दाम|भाव|कोटेशन){_E}"
_RATE = _rx("|".join((
    rf"{_RATE_WORD}{_GLUE}{{0,7}}[\s,]+(?:{_TELL}|{_WANT})",                                  # "rate और delivery जल्दी बताओ"
    rf"{_TELL}{_GLUE}{{0,5}}[\s,]+{_RATE_WORD}",                                              # "बता दो rate", "tell me the price"
    rf"{_RATE_WORD}{_GLUE}{{0,4}}[\s,]+(?:क्या|कितन[ाेी]|किस|kya|kitn[aei]|किती){_E}",          # "rate क्या होगा?", "rate कितना है"
    rf"{_RATE_WORD}{_GLUE}{{0,5}}[\s,]+(?:पूछ|पता\s+कर|जाणून|सांग)",                           # "मैंने price पूछा है", "कीमत पता करनी थी"
    rf"{_RATE_WORD}{_GLUE}{{0,5}}[\s,]+(?:बताय[ाे]|बताई|बोल[ाी]|दिय[ाे]|bataya|bola|बता|दे)\s+(?:(?:ही|तो|भी|hi)\s+)?(?:नहीं|नही|nahi){_E}|"  # "रेट तो बताया ही नहीं"
    rf"{_RATE_WORD}{_GLUE}{{0,5}}[\s,]+(?:नहीं|नही|nahi)\s+(?:बता|बोल|दिय|दे|bata)",               # "rate अभी तक नहीं बताया"
    rf"{_RATE_WORD}\s+का\s+(?:{_W}\s+)?(?:idea|आइडिया|अंदाज़ा|अंदाजा){_E}",
    rf"{_B}(?:क्या|kya){_GLUE}{{0,3}}[\s,]+{_RATE_WORD}(?:\s*(?=[,।?!;]|$)|[\s,]+(?:है|हैं|हो|होग|रहेग|लगेग|पड़|आएग|आत[ाी]|चल|मिलेग|में\s+पड़|में\s+मिल|और\s+वो|"
    rf"hai|hoga|rahega|lagega))|{_B}क्या\s+(?:है|होगा|रहेगा)\s+{_RATE_WORD}",
    rf"{_B}किस{_GLUE}{{0,2}}[\s,]+{_RATE_WORD}|{_B}(?:पहले|pehle)\s+{_RATE_WORD}\s*(?=[,।?!;]|$)",
    rf"\b(?:what(?:'s|\s+(?:is|are|will|would)(?:\s+be)?)?|know|understand|about|need|want|get|send\s+me)(?:\s+(?:a|an|the|your|exact|little|bit|about|per|piece|unit|for|be)){{0,5}}\s+{_RATE_WORD}",
    rf"{_RATE_WORD}\s+(?:{_W}\s+){{0,2}}(?:will|would)\s+(?:it|that|this|you)\b|\bwhat\s+will\s+be\s+the\s+{_RATE_WORD}|\bwill\s+(?:it|that|this)\s+cost\b|"
    rf"\bprice\s+range\s*[?？]|\b(?:the\s+)?(?:cost|price|rate)\s+per\s+(?:pouch|piece|unit)\b",
    r"\b(?:can|could|will|would)\s+you\s+(?:please\s+)?quote\b|\bquote\s+(?:me|us)\b|\b(?:give|send)\s+me\s+(?:a|the|your)\s+quote\b(?!\s+(?:by|when|on))|"
    r"\bwhat\s+(?:do|would|will)\s+you\s+charge\b|\bwhat\s+are\s+we\s+looking\s+at\b",
    rf"{_B}कितने\s+(?:का|में|की|के|तक)\s+(?:{_W}\s+){{0,2}}?(?:है(?![ऀ-ॣ])|हैं|पड़|मिल|बन|आए|होग|रहेग|दोगे|दोगी|देंगे|लगेग|बैठ)",  # "कितने का पड़ेगा?"
    rf"{_B}कितने\s+(?:रुपय[ेाो]|रुपए|पैसे\s+(?:का|के|में|लगेंग|पड़ेंग|लोगे)|rupees?)",
    rf"{_B}(?:कितना|कितने|kitna|kitne)\s+(?:(?:पैसा|पैसे|paisa|खर्चा|खर्च|ka|का)\s+)?(?:लगेग|पड़ेग|लोगे|लोगी|lagega|padega|aayega)(?!\S*\s+(?:time|टाइम|दिन|समय|वक्त))",
    rf"{_B}(?:क्या|कितना|कितने)\s+(?:(?!(?:time|टाइम|समय|दिन|वक्त|वक़्त){_E}){_W}\s+)?(?:लोगे|लोगी|लगाओगे|लगाओगी|लगाएंगे|लगाएँगे|(?:charge|चार्ज)\s+कर)",       # "stand up का क्या लोगे?"
    rf"{_PIECE}\s+(?:{_W}\s+){{0,3}}?(?:क्या|कितने|कितना)\s+(?:का\s+|में\s+|की\s+|तक\s+)?(?:पड़|लगेग|बैठेग|आएग)",              # "एक नग हमको क्या पड़ेगा"
    rf"{_PIECE}\s+(?:{_W}\s+)?[\d]+\s*(?:रुपय[ेा]|रुपए|rupees?)\s+(?:{_W}\s+){{0,4}}?(?:या|में|पड़|होग|मिल)[^,।?!;]*[?？]",
    r"\bhow\s+much\s+(?:is|for|will|would|does|do|are)\b(?!\s+(?:time|the\s+minimum|minimum|quantity))",
    rf"^\W*(?:और\s+)?{_RATE_WORD}\W*$")))                                                     # "Rate?"
# GST, our minimum, whether more pieces make it cheaper, what they think of it ("rate ठीक है"), their supplier's rate ("बढ़ा
# दिया है", "दो-तीन जगह से पूछ रही हूँ"), a mail address ("at the rate")
_NOT_RATE = _rx(rf"shipping|शिपिंग|{_B}gst{_E}|जीएसटी|delivery\s+charge|budget|बजट|\bat\s+the\s+rate|{_B}(?:minimum|मिनिमम|moq|जगह(?:ों)?){_E}|"
                rf"{_B}(?:better|best|lower|less|cheaper|discount|कम|सस्त[ाेी]|ज़्यादा|ज्यादा|zyada|महंग[ाेी]|बढ़ा\S*|बढ़\s+गय\S*|बढ़ेग\S*|badh\w*|increase\w*|difference|variation|"
                rf"negotia\w*|reasonable){_E}|{_B}(?:उस|इस|same){_E}[\s,]+{_RATE_WORD}|{_RATE_WORD}\s+(?:{_W}\s+){{0,3}}?(?:ठीक|theek|अच्छ[ाेी]){_E}|"
                rf"{_B}(?:ना|न|नहीं|not|don't|no){_E}\s+{_RATE_WORD}|{_RATE_WORD}\s+(?:(?:{_W}\s+)?(?:नहीं\s+चाहिए|की\s+बात\s+नहीं)|बाद\s+में)")

_DELIVERY = rf"{_B}(?:deliver(?:y|ed)?|डिलीवरी|डिलिवरी|डिलेवरी|डिलीवर|shipment|dispatch|डिस्पैच){_E}"
_GOODS = rf"{_B}(?:pouch(?:es)?|पाउच|packets?|पैकेट|माल|maal|order|ऑर्डर|bags?|थैली|थैलियाँ){_E}"
_HOW_LONG = r"(?:कितन[ेा]\s+(?:दिनों|दिन|हफ़्ते|हफ्ते)|कितनी\s+जल्दी|kitne\s+din|कितना\s+(?:time|टाइम|समय|वक्त|वक़्त)|kitna\s+time)"
_WHICH_DAY = r"(?:(?:किस|कौन\s*से|कौनसे|कौन\s*सी)\s+(?:दिन|तारीख|date|हफ़्ते|हफ्ते|महीने|week|month))"
_WHEN = (rf"(?:कब|kab|when(?=\s*[?？]|\s+(?:will|can|would|do|does|is|are|should|exactly))|{_HOW_LONG}|{_WHICH_DAY}|"
         r"how\s+(?:soon|long|quickly|many\s+days)|by\s+when)")
_SURE = r"(?:पक्का|पक्की|pakka|guarantee[ds]?|गारंटी|confirm(?:ed)?|कन्फर्म|assurance)"
_COMES = (r"(?:मिल|पहुँच|पहुंच|pahu?nch|आ\s+(?:जा|पा|रह)|आए|आयेंग|उतर|दे\s+(?:पा|दो|दें|सक)|दोगे|दोगी|देंगे|हो\s+(?:जा|पा|सक)|होग|ready|रेडी|तैयार|बन\s+(?:जा|पा)|"
          r"(?:कर|करवा)\s+(?:पा|सक|दो|दें|के\s+दे)|mil|ho\s+ja|hoga|deliver|get|receive|arrive|possible|reach|land|be\s+here)")
_EVENT = r"(?:मेले|मेला|शादी|त्योहार|expo|exhibition|event|function|opening|launch|party|season|सीज़न|सीजन)"
_BY = (rf"(?:(?<![\d,.])\d{{1,2}}\s+(?:तक|से\s+पहले|के\s+पहले)|(?:{_TIME}|(?:\d{{1,2}}|{SPOKEN_NUMBER})\s+तारीख)(?:\s+{_W}){{0,2}}?\s+(?:तक|tak|से\s+पहले|se\s+pehle|के\s+पहले|में|mein|के\s+(?:अंदर|भीतर))|महीने\s+के\s+(?:अंदर|भीतर)|"
       rf"{_B}(?:(?:उससे|इससे|उस\s+से|उसके|इसके|{_EVENT}\s+(?:से|के))\s+पहले|तब\s+तक){_E}|"
       rf"\b(?:by|before|within)\s+(?:{_W}\s+){{0,3}}?(?:{_TIME}|\d))")
_YES_NO = r"(?:[?？]|\s(?:ना|क्या|na|kya|(?:कि|या|ya|ki)\s+(?:नहीं|ना|nahi))(?=\s*(?:[,।?!;]|$)))"  # what makes it a question
_LEAD_TIME = rf"(?:\b(?:lead\s+time|turn\s?around(?:\s+time)?|timeline)\b|{_B}टाइमलाइन{_E})"
_DATE = _rx("|".join((
    rf"{_DELIVERY}{_GLUE}{{0,7}}[\s,]+(?:{_B}{_WHEN}{_E}|{_TELL}|{_WANT}|{_SURE})",            # "delivery कब होगी", "delivery confirm करो"
    rf"{_TELL}{_GLUE}{{0,5}}[\s,]+{_DELIVERY}",
    rf"{_DELIVERY}\s+(?:date\s+)?(?:देने\s+)?(?:में|mein|का|ka|की|के)\s+(?:{_W}\s+){{0,3}}?(?:{_WHEN}|क्या\s+है|कुछ|तरीका|हाल|solution|रास्ता)",
    rf"{_DELIVERY}\s+(?:date|time)\s+(?:{_W}\s+){{0,2}}?(?:क्या|कितन|kya|kitn|ज़रूरी|zaroori)|\b(?:what|when)\s+(?:is|will\s+be|would\s+be)\s+(?:the\s+)?{_DELIVERY}",
    rf"{_B}{_WHEN}{_E}\s+(?:{_W}\s+){{0,5}}?(?:{_DELIVERY}|{_GOODS})",                         # "कब तक pouch मिलेंगे"
    rf"{_GOODS}\s+(?:{_W}\s+){{0,3}}?{_B}{_WHEN}{_E}",                                         # "माल कब आएगा", "माल किस दिन आएगा"
    rf"{_B}(?:कब|kab)\s+(?:तक|tak)\s+(?:{_W}\s+){{0,3}}?{_COMES}",                             # "आप कब तक दे सकोगी"
    rf"{_B}(?:{_HOW_LONG}|{_WHICH_DAY})\s+(?:{_W}\s+){{0,3}}?(?:आ\s|आए|मिल|पहुँच|पहुंच|लग|दे\s|दोगे|देंगे|हो\s+जा|पकड़|expect|deliver)",  # "कितने दिन लगेंगे"
    rf"{_B}(?:पहुँचने|पहुंचने|आने|मिलने)\s+(?:में|की)\s+(?:{_W}\s+)?(?:कितन[ाे]|kitn[ae]|{_LEAD_TIME})|{_B}कितना\s+(?:wait|वेट|इंतज़ार|इंतजार)\s+कर",
    rf"{_LEAD_TIME}\s+(?:{_W}\s+){{0,4}}?(?:क्या|कितन)|\bwhat(?:'s|\s+is)\s+(?:{_W}\s+){{0,3}}?{_LEAD_TIME}",
    rf"\bhow\s+(?:soon|quickly|fast)\s+can\s+(?:you|i|we)\s+(?:get|deliver|ship|have|send|receive|expect)\b|\bhow\s+(?:many\s+days|long)\s+(?:till|until|will\s+it|does\s+it|for)\b",
    rf"{_BY}\s*(?:{_W}\s+){{0,7}}?{_COMES}[^,।?!;]*?{_YES_NO}",                                # "दस January तक Hisar पहुँच जाएगा?"
    rf"{_B}{_SURE}\s+(?:{_W}\s+){{0,2}}?(?:मिल|आ\s+जा|पहुँच|पहुंच)[^,।?!;]*?{_YES_NO}",              # "पक्का मिल जाएगा कि नहीं"
    r"\b(?:will|can|would)\s+you\s+(?:be\s+able\s+to\s+)?(?:deliver|ship|send)\b(?:\s+(?!samples?\b|kit\b)[\w']+){0,6}?\s+(?:by|before|in|within)\b|"
    rf"\b(?:will|would)\s+(?:{_W}\s+){{0,3}}?(?:{_GOODS}|it|they)\s+(?:{_W}\s+){{0,2}}?(?:come|arrive|reach|get\s+here)\b(?:\s+{_W}){{0,3}}?\s+(?:by|before|in\s+time|on\s+time)\b",
    rf"{_B}क्या\s+(?:{_W}\s+){{0,5}}?{_BY}\s*(?:{_W}\s+){{0,7}}?{_COMES}",
    rf"{_COMES}\S*\s+(?:{_W}\s+){{0,5}}?{_BY}[^,।?!;]*[?？]",                                    # "can you deliver by 10 January?"
    rf"{_DELIVERY}(?:[\s,]+{_W}){{0,7}}?[\s,]+{_SURE}\s+(?:दे|कर|de|kar){_E}",                # "delivery हो जाए, guarantee दे सकती हो?"
    rf"{_SURE}\s+(?:{_W}\s+){{0,3}}?(?:कि|that|the)\s+(?:{_W}\s+){{0,6}}?(?:(?:{_GOODS}|{_DELIVERY})(?:\s+{_W}){{0,8}}?\s+(?:will|{_COMES})|{_BY}\s*(?:{_W}\s+){{0,5}}?{_COMES})",  # "guarantee चाहिए कि ... माल आ जाएगा"
    rf"{_B}date\s+(?:{_W}\s+)?{_SURE}|{_SURE}\s+(?:{_W}\s+){{0,5}}?{_B}(?:date|तारीख|time\s+(?:पर|पे|par|pe)|by|{_DELIVERY}){_E}",
    rf"{_B}(?:late|लेट|देर)\s+(?:तो\s+|toh?\s+)?(?:नहीं|nahi)\s+(?:होग|करोग|hog)",
    rf"(?:{_B}(?:time|समय|टाइम)\s+(?:पर|पे|par|pe)|\bon\s+time){_E}\s+(?:{_W}\s+){{0,4}}?{_COMES}[^,।?!;]*[?？]")))
# a call or a quote from us, their own design, how long a product keeps, a date printed on the pouch
_NOT_DATE = _rx(rf"{_B}(?:call|कॉल|callback|phone|फ़ोन|फोन|quote|quotation|connect|contact|team|टीम|visit|meeting)(?:s|ed)?{_E}|"
                rf"(?:{_B}(?:design|डिज़ाइन|डिजाइन|artwork){_E}\s+(?:{_W}\s+){{0,3}}?(?:ready|तैयार|कब|मिल|दे|भेज|बन|हो|ho|final|complete|पूर[ाी]))|fresh|ताज़[ाी]|shelf|"
                rf"{_HOW_LONG}\s+(?:तक\s+)?(?:{_W}\s+){{0,3}}?(?:रह[ेत]|चल|टिक)|expiry|एक्सपायरी|खराब|(?:date|तारीख)\s+(?:{_W}\s+){{0,2}}?(?:print|प्रिंट|छप|छाप)|(?:print|प्रिंट|छाप|छप)\S*\s+(?:{_W}\s+){{0,2}}?(?:date|तारीख)|"
                rf"{_B}(?:कब\s+तक|kab\s+tak|when|कब)\s+(?:आपको\s+|you\s+)?(?:चाहिए|chahiye|need)|{_RATE_WORD}\s+(?:{_W}\s+)?(?:कब|kab|when){_E}")

_CHAT = r"(?:whats\s*app|watsapp|व्हाट्सएप|व्हाट्सऐप|वाट्सप|वाट्सएप|वॉट्सऐप|वॉट्सएप)"
_ADDRESS = rf"(?:(?:e-?mail|ईमेल|मेल)(?:\s+(?:id|आईडी|address|एड्रेस))?|mail\s*(?:id|address))"
_NUM = rf"{_B}(?:(?:{_CHAT}|mobile|मोबाइल|phone|contact)\s+)?(?:numbers?|नंबर|नम्बर){_E}(?!\s+of{_E})"
_NUMBER = rf"(?:{_NUM}|{_B}(?:{_CHAT}|{_ADDRESS}){_E}(?!\s+(?:पर|पे|par|pe|on|से|कर|kar){_E}))"  # ("WhatsApp पे बता दो" asks for no number)
_DESIGN = rf"{_B}(?:designs?|डिज़ाइन|डिजाइन|files?|फाइल|artworks?|logo|लोगो|photos?|cdr|coreldraw|pdf|label|लेबल){_E}"
_HOW_TO = r"(?:कहाँ|कहां|किधर|कैसे|किसको|किसके\s+साथ|किस\s+(?:पर|पे|तरह)|kahan|kaise|kis\s+pe)"
_SEND = _rx("|".join((
    rf"{_B}(?:कौन\s*(?:सा|से|सी)|कौनसा|कौनसे|kaun\s*s[aei]|किस|kis|which|what)\s+(?:{_W}\s+)?(?:{_NUM}|{_B}(?:{_CHAT}|{_ADDRESS}|mail){_E})",
    rf"{_NUMBER}(?!\s+(?:पर|पे|par|pe){_E}){_GLUE}{{0,5}}[\s,]+(?:{_TELL}|{_WANT}|क्या\s+है|kya\s+hai|मिल\s+(?:सकत|जाए)|"
    rf"(?:sms|एसएमएस|message|मैसेज)\s+कर\s+(?:दो|दीजिए|दें){_E})",                                                  # "WhatsApp number बताओ तो सही"
    rf"(?:{_TELL}|\b(?:what(?:'s|\s+is)|is\s+there|need|send\s+me|(?:can|could|may)\s+(?:i|we)\s+(?:get|have)){_E}|{_B}कोई{_E}){_GLUE}{{0,4}}[\s,]+{_NUMBER}",
    rf"{_B}(?:कहाँ|कहां|किधर|kahan|where|किस\s+पर|किस\s+पे)\s+(?:{_W}\s+){{0,4}}?(?:भेजूँ|भेजूं|भेजु|भेजना|bheju|bhejun|(?:courier|कूरियर)\s+कर|डालना|डालूँ|"
    rf"(?:should|do|can|may)\s+(?:i|we)\s+(?:send|share|mail))|{_B}(?:भेजना|डालना)\s+(?:कहाँ|कहां|किधर){_E}",
    rf"{_DESIGN}(?:[\s,]+{_W}){{0,6}}?[\s,]+{_HOW_TO}\s+(?:{_W}\s+){{0,3}}?(?:भेज|bhej|share|शेयर|दूँ|दूं|दें|देना|डाल|upload|अपलोड|पहुँचा|पहुंचा|mail)|"
    rf"{_HOW_TO}\s+(?:{_W}\s+){{0,2}}?{_DESIGN}\s+(?:भेज|bhej|दूँ|दूं|दें)",
    rf"{_B}(?:भेजने|पहुँचाने|पहुंचाने)\s+(?:का\s+(?:{_W}\s+)?(?:तरीका|रास्ता|process)|के\s+लिए\s+क्या)",
    rf"{_B}(?:{_CHAT}|{_ADDRESS}|mail|instagram|इंस्टाग्राम|dm){_E}\s+(?:(?:पे|पर|से|pe|par)\s+)?(?:{_W}\s+){{0,2}}?(?:कर|डाल|भेज)\s+(?:दूँ|दूं|दें){_E}",  # "mail कर दूँ क्या?"
    r"\b(?:where|how)\s+(?:should|do|can|may|to)\s+(?:(?:i|we)\s+)?(?:send|share|mail|upload|reach|contact)\b|"
    r"\bbest\s+way\s+to\s+(?:send|share|get)\b|\b(?:should|shall|can)\s+(?:i|we)\s+(?:whatsapp|email|mail|send)\s+(?:it|this|the|you|my|our)\b",
    rf"{_B}contact\s+(?:{_W}\s+)?कैसे\s+कर|{_B}कैसे\s+contact\s+कर|{_NUM}\s+(?:(?:भी|तो|तक|ही)\s+)?(?:नहीं|नही)\s+(?:दे|बता)\s+रह")))
# their own number, where we got it, deleting it, a wrong number
_NOT_SEND = _rx(rf"{_B}(?:मेरा|मेरे|हमारा|हमारे|my|our|mera|hamara|यही|इसी|yahi|isi|same|this)\s+(?:{_W}\s+)?{_NUMBER}|"
                rf"{_NUMBER}\s+(?:{_W}\s+){{0,2}}?(?:कहाँ|कहां|किसने|कैसे|kahan|kisne)\s+(?:से\s+)?(?:मिल|दिय|आय|mil)|"
                r"\b(?:get|got|have|find)\s+(?:my|our)\s+(?:\w+\s+)?(?:number|contact|details|email)|\bwhen\s+(?:should|can|do)|delete|हटा|गलत|wrong|allowed|save\s+कर")
_KIT = _rx(rf"sample|सैंपल|सैम्पल|सेम्पल|{_B}kit{_E}|किट|(?<!\d)199(?!\d)")
_NOT_KIT = _rx(rf"(?:samples?|सैंपल|सैम्पल|kit|किट)\s+(?:{_W}\s+)?(?:नहीं|मत|nahi)")  # "sample नहीं चाहिए, main pouch का rate ..."
_OF_POUCHES = _rx(rf"{_GOODS}|pieces?|पीस")
KIT_WORDS = 7  # this many words before a match still say that it is about the kit ("sample kit मिले तो देख लूँ? कीमत क्या होगी?")


def _found(rx: re.Pattern, no: re.Pattern, s: str) -> bool:
    """A match that isn't about something else (`no`, in its own part of the sentence) or the sample kit."""
    for m in rx.finditer(s):
        head, after = s[:m.start()], re.match(r"(?:\s*[^\s,।?!;]+){0,4}", s[m.end():]).group(0)
        if rx is _SEND:
            before = " ".join(head.split()[-2:])
        else:
            before = re.split(r"[,।?!;]", head)[-1]
            near = " ".join([*head.split()[-KIT_WORDS:], m.group(0), after])
            if _KIT.search(near) and not _NOT_KIT.search(near):
                continue
        if not no.search(f"{before} {m.group(0)}{after}"):
            return True
    return False


@lru_cache(maxsize=4096)  # the whole call is read again on every turn
def asked_for(text: str) -> frozenset[str]:
    """What a line of theirs plainly asks for that only our expert can give: "rate बताओ", "10 January तक मिल जाएगा?", "design
    कौन से number पे भेजूँ?". Not the sample kit's charge, GST, a discount, when we will call, or their own number."""
    s = _clean(text)
    kit = bool(_KIT.search(s)) and not _NOT_KIT.search(s) and not _OF_POUCHES.search(s)  # nothing but the sample kit
    return frozenset(key for key, rx, no in ((RATE, _RATE, _NOT_RATE), (DATE, _DATE, _NOT_DATE), (SEND, _SEND, _NOT_SEND))
                     if not (kit and key != SEND) and _found(rx, no, s))


# On 330 lines written by somebody who hadn't seen the patterns (tests/asks_lines.json), their first versions counted 3
# wrongly, but found only 106 of the 205 that ask for something; with those wordings added, nearly all. People always have
# more of them. So when lines that are about one of the three and ask something, but that the patterns don't count, can
# make this the third ask, the AI reads them (to_read, ask_reader).
_MAYBE = {
    RATE: _rx(rf"{_RATE_WORD}|{_B}(?:quotes?|charges?|चार्ज|rupees?|कितने\s+(?:का|की|में|के|तक)|how\s+much|per\s+(?:pouch|piece|unit)){_E}|₹|रुपय|रुपए|"
              rf"{_PIECE}.{{0,40}}?{_B}(?:क्या|कितन[ाे]){_E}|{_B}क्या\s+(?:लोगे|पड़ेग|लगेग)"),
    DATE: _rx(rf"{_DELIVERY}|{_LEAD_TIME}|{_B}(?:{_WHEN}|late|लेट|in\s+time|on\s+time|time\s+(?:पर|पे)){_E}|{_GOODS}.{{0,50}}?{_COMES}|{_BY}"),
    SEND: _rx(rf"{_NUM}|{_B}(?:{_CHAT}|{_ADDRESS}|contact){_E}|{_DESIGN}.{{0,70}}?(?:भेज|bhej|\bsend|share|शेयर|upload|दूँ|दूं|देना|रास्ता|तरीका|drive|link|mail|courier)")}
_ASKS = _rx(rf"[?？]|{_B}(?:क्या|कब|कितन[ाीे]|कैसे|कहाँ|कहां|किधर|किस[केपसन]?\S*|कौन\S*|kya|kab|kitn[aei]|kaise|kahan|what|when|how|where|which|can|could|will|would|is\s+there|"
            rf"tell|give|need){_E}|{_TELL}|{_WANT}|{_B}(?:बताया|बता)\s+(?:ही\s+)?नहीं|{_B}(?:ना|na)\s*[।.!]*\s*$")


@lru_cache(maxsize=4096)
def may_ask(text: str) -> frozenset[str]:
    """What the line may ask for in words the patterns don't know. Broad: most of these lines turn out to ask for none."""
    s = _clean(text)
    if not _ASKS.search(s):
        return frozenset()
    return frozenset(key for key, rx in _MAYBE.items() if rx.search(s)) - asked_for(text)


# ---------------------------------------------------------------- what she says
CLOSING = (
    "ठीक है जी, मैंने आपकी requirement और urgency note कर दी है, और मैं जल्द ही हमारे team expert को दे दूँगी। इसके आगे बताइए, आपकी कोई और need है?",
    "Right, I have noted your requirement and how urgent it is, and I will pass it to our expert very soon. Do you need anything else?")
# our team doesn't contact somebody whose quantity is under our minimum
CLOSING_NO_CALL = ("ठीक है जी, मैंने आपकी requirement और urgency note कर दी है। इसके आगे बताइए, आपकी कोई और need है?",
                   "Right, I have noted your requirement and how urgent it is. Do you need anything else?")
SHORT = ("जी, ये note हो गया है और हमारे expert आपसे contact करेंगे। कुछ और चाहिए हो, तो बताइए।",
         "It is noted, and our expert will contact you. If you need anything else, please tell me.")
SHORT_NO_CALL = ("जी, ये note हो गया है। कुछ और चाहिए हो, तो बताइए।", "It is noted. If you need anything else, please tell me.")
GOODBYE = ("जी, आपकी सारी बातें मैंने note कर ली हैं और हमारे expert आपसे contact करेंगे। आपका time देने के लिए thank you!",
           "I have noted everything, and our expert will contact you. Thank you for your time!")
GOODBYE_NO_CALL = ("जी, आपकी सारी बातें मैंने note कर ली हैं। आपका time देने के लिए thank you!",
                   "I have noted everything. Thank you for your time!")
QUESTION = "इसके आगे बताइए, आपकी कोई और need है?"  # the end of both Hindi closings: it gets a calm take (steady_voice)
OUR_LINES = tuple(line for pair in (CLOSING, CLOSING_NO_CALL, SHORT, SHORT_NO_CALL, GOODBYE, GOODBYE_NO_CALL) for line in pair)
ENDS_BECAUSE = "they only repeat what our expert answers"
# the part that was said, also when the customer cut off the rest
_CLOSED = _rx(r"requirement\s+और\s+urgency\s+note\s+कर\s+दी\s+है|noted\s+your\s+requirement\s+and\s+how\s+urgent")
_SHORT = _rx(r"ये\s+note\s+हो\s+गया\s+है|it\s+is\s+noted")
# her second answer when it would be nearly her first one again
OTHER_WORDS: dict[frozenset[str], tuple[str, str]] = {
    frozenset({RATE}): ("Rate आपके size, quantity और print के हिसाब से बनता है, इसलिए सही rate हमारे expert ही दे पाएँगे।",
                        "The rate depends on your size, quantity and print, so our expert will work out the right one."),
    frozenset({DATE}): ("Date हमारी team ही confirm कर पाएगी, मैंने लिख लिया है कि ये आपके लिए ज़रूरी है।",
                        "Only our team can confirm the date. I have noted how important it is for you."),
    frozenset({SEND}): ("Design भेजने के लिए हमारी team खुद आपसे contact करेगी।", "Our team will contact you about sending the design."),
    frozenset({RATE, DATE}): ("Rate और date, दोनों आपके size, quantity और print देखकर हमारे expert ही पक्का बता पाएँगे।",
                              "Both the rate and the date depend on your size, quantity and print, so only our expert can confirm them."),
}


def line_for(what: str, english: bool, no_call: bool) -> str:
    """Her words for a step. no_call: our team won't contact this customer (their quantity is under our minimum)."""
    lines = {"closing": (CLOSING, CLOSING_NO_CALL), "short": (SHORT, SHORT_NO_CALL), "goodbye": (GOODBYE, GOODBYE_NO_CALL)}
    return lines[what][1 if no_call else 0][1 if english else 0]


# ---------------------------------------------------------------- how far it has gone
Reads = Mapping[str, frozenset[str]]  # what the AI found that a line of theirs asks for, by its text (ask_reader)
MAX_TO_READ = 8


def to_read(history: Sequence[dict[str, Any]], text: str, reads: Reads) -> list[str]:
    """Their lines that the AI has to read to know whether `text` is at least their third ask for something, the oldest
    first (`history` is everything before it). Empty: it can't be, or the patterns know it already."""
    sure: dict[str, set[int]] = {}
    maybe: dict[str, set[int]] = {}
    unread: dict[str, list[str]] = {}
    turn = 0
    for m in [*history, {"role": "user", "content": text}]:
        if m.get("role") != "user":
            turn += 1
            continue
        said = str(m.get("content") or "")
        for key in asked_for(said) | reads.get(said, frozenset()):
            sure.setdefault(key, set()).add(turn)
        for key in may_ask(said) if said not in reads else ():
            maybe.setdefault(key, set()).add(turn)
            unread.setdefault(key, []).append(said)
    out: list[str] = []
    for key in asked_for(text) | may_ask(text):
        if len(sure.get(key, set()) | maybe.get(key, set())) < CLOSE_AT:
            continue
        if len(sure.get(key, ())) < CLOSE_AT:
            out += unread.get(key, [])
        elif key in may_ask(text) and text not in reads:
            out.append(text)  # (the others are enough: only whether this line asks again)
    return list(dict.fromkeys(out))[-MAX_TO_READ:]


class Pressing(NamedTuple):
    asks: frozenset[str]    # what this line asks for
    again: frozenset[str]   # ... and has been asked for at least twice before
    closed: bool            # the closing message has been said
    shorts: int             # how many short replies she has given after it
    last_short: bool        # ... and whether her last reply was one
    quiet: bool = False     # since then they have brought up no other product, nor asked what she needs from them


def look(history: Sequence[dict[str, Any]], text: str, reads: Reads = MappingProxyType({})) -> Pressing:
    """How far this has gone, with their line `text` (`history` is everything before it)."""
    asked: dict[str, int] = {}
    turn: set[str] = set()     # what they have asked for since she last spoke
    closed, shorts, last = False, 0, ""
    theirs: list[str] = []
    on_again = False           # after the closing message they brought up something for her questions

    def wants(said: str) -> frozenset[str]:
        found = asked_for(said) | reads.get(said, frozenset())
        if RATE in found and _KIT.search(last) and not _OF_POUCHES.search(_clean(said)):
            return found - {RATE}  # "कितने का है?" right after she talked about the sample kit
        return found

    for m in history:
        said = str(m.get("content") or "")
        if m.get("role") == "user":
            turn |= wants(said)
            on_again = on_again or (closed and (asks_what_we_need(said) or another_product(said, theirs)))
            theirs.append(said)
        elif m.get("role") == "assistant":
            for key in turn:
                asked[key] = asked.get(key, 0) + 1
            turn, last = set(), _clean(said)
            said = last
            shorts += closed and bool(_SHORT.search(said))
            closed = closed or bool(_CLOSED.search(said))
    asks = wants(text)
    on_again = on_again or asks_what_we_need(text) or (closed and another_product(text, theirs))
    return Pressing(asks, frozenset(key for key in asks if asked.get(key, 0) + 1 >= CLOSE_AT), closed, shorts,
                    closed and bool(_SHORT.search(last)), closed and not on_again)


def step(p: Pressing, *, new: bool) -> str:
    """What this line gets: "" her usual answer, "closing", "short" or "goodbye". new: the line also says or asks
    something new (the closing message then comes after her answer to that)."""
    if not p.again:
        return ""
    if not p.closed:
        return "closing"
    if new or p.again != p.asks:
        return ""
    return "goodbye" if p.last_short or p.shorts >= 2 else "short"


# ---------------------------------------------------------------- what else their line says
# only pressing them on ("इतने सवाल क्यों", "जल्दी करो", "मैंने सब बता दिया", "season आने वाला है"): nothing to answer
_PRESSING_WORDS = frozenset(unicodedata.normalize("NFC", (
    "एक ek one हाँ हां हा जी नहीं नही ठीक है हैं था थी थे हूँ हूं हो गया गई ना न अच्छा ओके ok okay yes no अरे यार भाई बेटा बेटी madam मैडम मैम sir सर tara तारा देखो सुनो सुनिए "
    "देखिए मैं मैंने मैने मुझे मुझको हम हमें हमने आप आपको आपने आपसे आपकी तुम तुमको ये यह वो वह इतने इतना इतनी सवाल सवालों question questions so many why क्यों क्यूँ क्यूं "
    "सब सारे सारी सारा सबकुछ details डिटेल्स बता बताया बताई बताए बताओ बताइए बताना बोल बोला बोली बोले बोलो बोलिए बोलती बोलते बोलना बोलिये कह कहा कही कहना कहता "
    "कहती दिया दी दिए दूँ दूंगा दो दीजिए दे चुका चुकी चुके रहा रही रहे कर करो करिए कीजिए करना करूँ करूँगा करूंगा कि का की के को में से पे पर तक तो भी ही और या फिर बार "
    "दोबारा कितनी कितने पहले अब अभी बस सिर्फ़ सिर्फ जल्दी जल्द तुरंत फटाफट please समझ समझे समझी समझो समझा गयी क्या already told said say again and again i you me my have "
    "the a to it is this that just only now hurry up soon quickly fast answer जवाब चाहिए चाहता चाहती पूछ पूछा पूछी पूछना पूछताछ और कोई urgent urgently अर्जेंट देर late time "
    "टाइम season सीज़न सीजन आने वाला वाली वाले हुई बात कोई दूसरा दूसरे supplier सप्लायर ढूंढना ढूंढ़ना देखना पड़ेगा पड़ेगी पड़ सकता सकती इंतज़ार इंतजार clear कुछ हुआ decision "
    "लूँगा लूंगा बिना design designs डिज़ाइन size साइज़ साइज quantity भेज भेजना भेजने भेजूँ भेजूं भेजूंगा भेजूँगा दूंगा दूँगा file files ready रेडी पड़ी दीं वरना लेकिन मगर देता देती देते बताने बोलने हाल "
    "rate rates price prices pricing cost costing quote quotation रेट प्राइस कीमत दाम भाव delivery deliver डिलीवरी date तारीख number numbers नंबर नम्बर whatsapp व्हाट्सएप "
    "email confirm कन्फर्म पक्का guarantee fix final exact कब कितना कितने कौन सा से कहाँ कहां सही तो सही हाल तरीका solution जहाँ जहां होगी होगा होगे मिलेगा मिलेगी मिलेंगे पाओगी "
    "पाओगे what when where how much please will be are your you give tell share send need want can could do does").lower()).split())
_TOO_MANY = _rx(rf"{_B}(?:इतने|कितने|itne|kitne|so\s+many|too\s+many)\s+(?:सारे\s+)?(?:सवाल|sawa+l|questions?){_E}|"
                rf"{_B}सवाल\s+(?:पे|पर)\s+सवाल|stop\s+asking")
_ASKING_AGAIN = _rx(rf"{_B}(?:बार[\s-]बार|फिर\s+से)\s+(?:{_W}\s+){{0,3}}?पूछ|keep\s+asking")


def tired_of_questions(text: str) -> bool:
    """"इतने सवाल क्यों", "सवाल पे सवाल": none of her questions in this reply. ("फिर से क्यों पूछ रही हो" is says_already_told.)"""
    return bool(_TOO_MANY.search(_clean(text)))


def _line_words(text: str) -> list[str]:
    return [w for w in re.split(r"[\s.,।\"'()…?？!;:-]+", _clean(text).lower()) if w]


# (any price question is the expert's, "उस size का कितना rate बताया था?" too)
_COVERED = {RATE: _rx(rf"{_RATE_WORD}|{_B}(?:quotes?|discount){_E}"), DATE: _rx(_DELIVERY)}


def rest_of(text: str, again: frozenset[str], read: frozenset[str] = frozenset()) -> str:
    """Their line without the parts about what they ask for again, and those that only press her on or say that they
    have told her everything. read: what only the AI found that the line asks for."""
    out = []
    for part in re.findall(r"(?:[^,।?!;]|(?<=\d),(?=\d))+[?？]?", _clean(text)):  # ("1,000" is one number)
        asks = asked_for(part) | frozenset(key for key in read if _MAYBE[key].search(part))
        words = _line_words(part)
        about = asks or frozenset(key for key, rx in _COVERED.items() if rx.search(part))
        if words and (asks - again or not (about and about <= again or _TOO_MANY.search(part) or _ASKING_AGAIN.search(part)
                                           or all(w in _PRESSING_WORDS for w in words))):
            out.append(part.strip())
    return ", ".join(out)


_A_NUMBER = _rx(rf"(?:{SPOKEN_NUMBER})|.*\d.*")


def says_more(text: str, earlier: Sequence[str]) -> bool:
    """The line has something that isn't in their earlier ones: a number, or two words that don't just press her on."""
    before = {w for said in earlier for w in _line_words(said)}
    fresh = {w for w in _line_words(text) if w not in before and w not in _PRESSING_WORDS}
    return len(fresh) >= 2 or any(_A_NUMBER.fullmatch(w) for w in fresh)


# "आपको और क्या details चाहिए?", "what else do you need from me?": her next question is the answer
_WHAT_YOU_NEED = _rx(
    rf"{_B}(?:आपको|aapko){_E}\s+(?:{_W}\s+){{0,3}}?(?:क्या|kya|कौन\s*सी|कौनसी)\s+(?:{_W}\s+){{0,2}}?(?:details?|डिटेल\S*|जानकारी|information|चाहिए|पूछन|जानन|chahiye)|"
    rf"{_B}(?:आपको|आप|aapko|aap)\s+(?:{_W}\s+){{0,2}}?(?:कुछ|kuch)\s+(?:और|aur)?\s*(?:पूछन|जानन|poochn|puchn)|"
    rf"{_B}(?:और|aur)\s+(?:क्या|kya|कौन\s*सी)\s+(?:details?|डिटेल\S*|जानकारी|information)|"
    r"\bwhat\s+(?:else|other|more|details?|information)\s+(?:\w+\s+){0,2}?(?:do|would|will)\s+you\s+(?:need|want|require)")


def asks_what_we_need(text: str) -> bool:
    return bool(_WHAT_YOU_NEED.search(_clean(text)))


# ---------------------------------------------------------------- her sentences
_EXPERT = rf"{_B}(?:team|टीम|experts?|एक्सपर्ट|sales\s+person){_E}"
_HANDS_OVER = _rx(
    rf"{_EXPERT}(?!\s+(?:से|के\s+साथ){_E}).{{0,90}}?(?:बता\S*|confirm|कन्फर्म|finali[sz]e|final|फाइनल|share|दे\s+पा|देगी|देगा|देंगे|देंगी|निकाल|contact\s+कर)|"
    rf"\b(?:our|the)\s+(?:\w+\s+)?{_EXPERT}.{{0,40}}?\b(?:will|can)\s+(?:\w+\s+){{0,2}}?(?:share|tell|confirm|give|finali[sz]e|work\s+out|contact)")
_ABOUT = {
    RATE: _rx(rf"{_RATE_WORD}|{_B}quotes?{_E}"),
    DATE: _rx(rf"{_B}(?:delivery|डिलीवरी|date|तारीख|dispatch){_E}"),
    SEND: _rx(rf"{_DESIGN}\s+(?:{_W}\s+){{0,3}}?(?:भेज|send|receive|लेन[ेा])|\bsend(?:ing)?\s+(?:us\s+)?(?:the|your)\s+{_DESIGN}|{_B}(?:number|नंबर)\s+(?:{_W}\s+){{0,2}}?(?:share|दे|बता|भेज)")}
# what a line of theirs touches, in any words: her answer to it stays
_TOUCHES = {
    RATE: _rx(rf"{_RATE_WORD}|{_B}(?:quotes?|discount|budget|बजट|पैस[ाेो]\S*|रुपय[ाे]|rupees?|₹|charges?|payment|खर्च\S*|महंग\S*|सस्त\S*|कितने\s+(?:का|में|की)|how\s+much|कम){_E}"),
    DATE: _rx(rf"{_B}(?:{_WHEN}|delivery|deliver|डिलीवरी|date|तारीख|जल्दी|urgent\w*|अर्जेंट|time|टाइम|late|देर|तक|tak|दिन|din|days?|weeks?|हफ़्त\S*|हफ्त\S*|महीन\S*|months?|by|before){_E}|{_TIME}"),
    SEND: _rx(rf"{_NUMBER}|{_DESIGN}|भेज|bhej|\bsend\b")}


@lru_cache(maxsize=4096)
def hands_over(sentence: str) -> frozenset[str]:
    """What a sentence of hers leaves to our expert or team: "Exact rate हमारे expert बता देंगे" -> rate."""
    s = _clean(sentence)
    if s.endswith(("?", "？")) or _KIT.search(s) or not _HANDS_OVER.search(s):
        return frozenset()
    return frozenset(key for key, rx in _ABOUT.items() if rx.search(s))


_WILL = _rx(rf"(?:ेगी|ेगा|ेंगे|ेंगी|एगी|एगा|एँगे|एंगे)(?![ऀ-ॣ])|\b(?:will|can)\b")


def passes_on(sentence: str) -> bool:
    """A sentence of hers that leaves anything to our expert or team ("हमारी team call करके बता देगी"); not the sample kit's
    details, nor a question. For the call review (review/listening.py)."""
    s = _clean(sentence)
    return not s.endswith(("?", "？")) and bool(re.search(_EXPERT, s, re.IGNORECASE) and _WILL.search(s)) and not _KIT.search(s)


def _alike(a: str, b: str) -> bool:
    x, y = ({w for w in re.split(r"[\s,।.!?]+", _clean(t).lower()) if w} for t in (a, b))
    return bool(x and y) and len(x & y) / len(x | y) >= 0.5


def said_before(sentence: str, hers: Sequence[str], spoken: Sequence[str], text: str, *,
                again: frozenset[str] = frozenset()) -> bool:
    """A sentence that leaves something to our expert again: this reply has said it already (spoken), she has said it
    before (hers) and their line (`text`) isn't about it, or their line asks for it at least the third time (again) and
    the reply says something else too."""
    about = hands_over(sentence)
    if not about:
        return False
    if about <= frozenset().union(*(hands_over(s) for s in spoken)) or (spoken and about <= again):
        return True
    s = _clean(text)
    return (about <= frozenset().union(*(hands_over(s) for s in hers))
            and not any(_TOUCHES[key].search(s) for key in about))


def other_words(sentence: str, hers: Sequence[str], english: bool) -> str | None:
    """The same answer in other words, when she is about to give nearly the same one again (None: hers is fine)."""
    about = hands_over(sentence)
    if about not in OTHER_WORDS or not any(hands_over(s) & about and _alike(s, sentence) for s in hers):
        return None
    line = OTHER_WORDS[about][1 if english else 0]
    return None if any(_clean(line) in _clean(s) for s in hers) else line
