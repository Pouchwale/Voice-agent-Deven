"""No packaging for illegal drugs (the user, 2026-11-30, after call 90).

On call 90 the customer said again and again that the product was गांजा. She suggested vacuum, high-barrier and zipper
pouches, said one of them keeps the smell in, and went on to the design and the quantity. The rule now: she says politely
that we don't make packaging for that, with no pouch advice, sample kit or call back, and can still help with another
product. (Gutka and pan masala were refused before: session._REFUSED.)

- rule_on(): the rule works while the Boundaries section of the Knowledge base names drugs, so the team can take it back
  there.
- refused_drug(): which drug their packaging is for, from their own lines. It begins when they name one and goes on
  ("pouch type कौन सा लगेगा?", "1000", "please बना दो") until they name another product, take it back ("गांजा नहीं, खाजा
  बोला", "मज़ाक कर रहा था"), or the call's notes have another product from that line or a later one (the notes' AI also
  understands a denial or a change in words the patterns don't know, one reply later).
- refusal() and just_heard(): while it goes on, her answer is one of these lines and the AI isn't asked, so it can't advise
  them. It still answers a few lines (a goodbye, "आपका नाम क्या है?", words nobody could make out: session.refusal_reply),
  with NOTE, and every sentence it writes is checked (session.breaks_refusal).

A drug is found only as the product: not when they say it isn't ("गांजा नहीं"), compare with it, or sell something against
it ("नशा छुड़ाने की दवा"). Not poppy seeds (खसखस), hemp, brown sugar, medicines or a drug licence. Not भांग either:
whether it is legal depends on the state, so that is for the team to decide. And no word that speech recognition can write
for an ordinary product: "weed" for wheat, "नशे का सामान" for "नाश्ते का सामान" (snacks). The customer may not hear the
difference in her refusal, so for those the AI goes by the Boundaries alone.

Everything here is pure (text in, answer out).
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any, NamedTuple, Sequence

from .endings import left_open
from .knowledge import section_text

_DEV = r"ऀ-ॣ०-ॿ"
_B, _E = rf"(?<![\w{_DEV}])", rf"(?![\w{_DEV}])"
_NO = r"(?:नहीं|नही)"
_NOT = (r"\b(?:not|never|cannot|(?:don|doesn|didn|isn|aren|wasn|weren|can|won|couldn|wouldn|shouldn|hasn|haven|hadn|ain)['’]?t)\b")
_PACK = (r"(?:pouch(?:es)?|पाउच\S*|packaging|पैकेजिंग|packing|पैकिंग|packets?|पैकेट\S*|bags?|बैग\S*|sachets?|थैल[ीि]\S*|पुड़िय\S*)")


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFC", pattern), re.IGNORECASE)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def _words(text: str) -> frozenset[str]:
    return frozenset(unicodedata.normalize("NFC", text).split())


_IN_THE_KB = _rx(rf"{_B}(?:drugs?|ganja|cannabis|narcotics?|ड्रग्?स?|गा[ंँ]जा|नश[ेी]\S*){_E}")


def rule_on(cfg: dict[str, Any]) -> bool:
    return bool(_IN_THE_KB.search(_clean(section_text(cfg, "kb_boundaries"))))


# ---------------------------------------------------------------- a drug in their line
class Drug(NamedTuple):
    hindi: str     # as it comes before "की packaging"
    english: str


_DRUGS: tuple[tuple[re.Pattern, Drug], ...] = tuple((_rx(rf"{_B}(?:{words}){_E}"), Drug(*names)) for words, names in (
    (r"गा[ंँ]ज(?:ा|े|ो[ंँ]?)|गान्ज[ाे]|ga+nja+", ("गांजे", "ganja")),
    (r"चरस|charas", ("चरस", "charas")),
    (r"है?श[िी]श|hashish", ("हशीश", "hashish")),
    (r"अफ़?[िी]म|ओपियम|opium|aph?eem|afeem", ("अफीम", "opium")),
    (r"हेरो[इई]न|heroin", ("हेरोइन", "heroin")),
    (r"कोक(?:ी|े|ेइ)न|cocaine", ("कोकीन", "cocaine")),
    (r"क[ैे]न[ाे]?ब[िी]स|cannabis", ("cannabis", "cannabis")),
    (r"म[ाै]र[िी][जह][ुू]आना|mari[jh]uana", ("marijuana", "marijuana")),
    (r"एम\s?डी\s?एम\s?ए|mdma", ("MDMA", "MDMA")),
    (r"मेफ़?ेड्रोन|mephedrone", ("mephedrone", "mephedrone")),
    (r"methamphetamine|crystal\s+meth", ("crystal meth", "crystal meth")),
    (r"(?:illegal|नशील[ेी])\s+(?:drugs?|ड्रग्?स?|दवा\S*|चीज़?\S*|पदार्थ\S*|सामान)|narcotics?|नारकोटिक्?स?",
     ("नशीली चीज़ों", "illegal drugs")),
))
# what they sell is against drugs, or a test for them
_AGAINST = _rx(r"छुड़|मुक्ति|मुक्त\s|de-?addict|rehab|anti[\s-]?drugs?|awareness|जागरूक|test\s+(?:kit|strip|card)|टेस्ट\s+किट|"
               rf"(?:{_B}लत{_E}|addiction|आदत)\s+(?:\S+\s+)?(?:छोड़|दूर|से|के\s+लिए)|छोड़ने\s+(?:की|के\s+लिए|वाल)|(?:to\s+)?quit(?:ting)?\b")
# right after the word: "गांजा नहीं, काजू", "गांजा? नहीं नहीं, मखाना", "ganja? no no", "गांजा वांजा नहीं बेचते", "गांजा बोला ही नहीं
# मैंने", "गांजा कब बोला?", "गांजे की बात नहीं कर रहा", "गांजे से कोई लेना देना नहीं", "गांजा छोड़िए", "गांजे जैसा"; not "गांजे के लिए
# नहीं बनाते?", "गांजा नहीं मिलेगा क्या?" (but "हम गांजे का काम नहीं करते" is: _WE, no question to us)
_THEN_NOT = (rf"\s*[?,।.!]*\s*(?:(?:तो|ही|[वश][\u0900-\u0963]+|बोल[ाी]|कह[ाी]|के\s+लिए|की\s+बात|का|की|काम|धंधा|business|product|प्रोडक्ट)"
             rf"\s+){{0,3}}{_NO}{_E}")
_WE_DONT, _WE, _TO_US = _rx(_THEN_NOT), _rx(rf"{_B}(?:हम|मैं){_E}"), _rx(rf"[?？]|{_B}(?:आप|क्या|क्यों){_E}")
_SAYS_NOT = _rx(_THEN_NOT +
                r"(?!\s+(?:बन|मिल|हो(?![\wऀ-ॣ])|हो\s|कर(?:ते|ोगे|ेंगे|ती)|दे|चल|सक|pack|पैक))"
                r"|\s*\?\s*(?:no|nope|not)\b|\s+कब\s+(?:बोल|कह)"
                rf"|\s+से\s+(?:\S+\s+){{0,3}}?(?:लेना[\s-]+देना|मतलब|वास्ता|संबंध)\s+(?:\S+\s+)?{_NO}"
                r"|\s+(?:(?:को|वाल[ाेी]|की\s+बात|का)\s+)?(?:छोड़(?!न)|रहने\s+द|जाने\s+द|हटा)|\s+(?:जैस|की\s+(?:तरह|जगह)|के\s+(?:बजाय|बदले))")
# right before it: "I don't sell ganja", "that is not ganja", "not for ganja"; not "Can't we pack ganja?", "why not ganja?"
_NOT_BEFORE = _rx(rf"\b(?:i|we|it|that|this|he|she|i'?m|we'?re|it'?s|that'?s)\s+(?:(?:am|are|is|was|were|do|did|have|can|could|will|would)\s+)?"
                  rf"{_NOT}\s+(?:(?!(?:you|possible|allowed|available|legal)\b)\w+\s+){{0,3}}$|"
                  r"(?<!why )\bnot\s+(?:(?:for|about|selling|packing|any|the|a)\s+){0,2}$|"
                  r"\b(?:like|similar\s+to|instead\s+of|rather\s+than)\s+$")
_WHO_SAID = _rx(rf"{_B}(?:किसने|कब)\s+(?:बोल[ाी]|कह[ाी])\s+$")  # "किसने बोला गांजा, मैंने तो खाजा बोला"
_ENDS_HERE = re.compile(r"\s*(?:[,।?.!]|$)")


def _isnt_it(s: str, m: re.Match) -> bool:
    """They say that this word (m) isn't their product."""
    before = s[:m.start()]
    return bool(_SAYS_NOT.match(s, m.end()) or _NOT_BEFORE.search(before)
                or (_WE_DONT.match(s, m.end()) and _WE.search(s) and not _TO_US.search(s))
                or (_WHO_SAID.search(before) and _ENDS_HERE.match(s, m.end())))


@lru_cache(maxsize=4096)  # the whole call is read again on every turn
def names_drug(text: str) -> Drug | None:
    """The first illegal drug a line names as a product: "मेरा product गांजा है", "Can you pack cannabis?"."""
    s = _clean(text)
    if _AGAINST.search(s) or _said_goods(s):
        return None
    found = [(m.start(), drug) for rx, drug in _DRUGS for m in rx.finditer(s) if not _isnt_it(s, m)]
    return min(found)[1] if found else None


# What they say they said: "मैंने गांजा कब बोला, गाजर बोला था", "ganja? no no, I said khaja". Not "मखाना नहीं बोला, गांजा बोला".
_SAID = tuple(_rx(p) for p in (
    rf"{_B}(?P<x>[\w{_DEV}]+)\s+(?:(?:ही|तो)\s+)?(?:बोल[ाी]|कह[ाी]|(?:बोल|कह)\s+रह[ाीे]){_E}(?!\s+(?:ही\s+)?{_NO})",
    r"\b(?:said|saying|meant)\s+(?P<x>[a-z]+)"))


def _said_goods(s: str) -> bool:
    words = [m["x"] for rx in _SAID for m in rx.finditer(s)]
    return any(_GOODS.fullmatch(w) for w in words) and not any(rx.fullmatch(w) for rx, _ in _DRUGS for w in words)


# ---------------------------------------------------------------- when it is over
_TAKES_BACK = _rx(
    r"मज़?ाक\s+(?:में|था|किया|कर\s+रह[ाीे]\s+(?:था|थी|थे|हूँ|हूं))|\b(?:just|only|was|am|i'?m|were)\s+(?:just\s+|only\s+)?(?:joking|kidding)\b|"
    rf"(?:मैंने|हमने)\s+(?:\S+\s+){{0,4}}?(?:(?:बोल[ाी]|कह[ाी])\s+(?:ही\s+)?{_NO}|{_NO}\s+(?:बोल[ाी]|कह[ाी])){_E}|"
    r"गलत\s+(?:सुन|समझ)|\bdidn'?t\s+say\b|\bnot\s+what\s+i\s+(?:said|meant)\b|\bi\s+meant\b|\b(?:mis|wrongly\s+)(?:heard|understood)\b|\bheard\s+(?:me\s+|it\s+)?wrong|"
    r"^\s*(?:(?:अच्छा|ठीक\s+है|चलो|चलिए|अरे|तो|हाँ|हां|जी|ok|okay)\s*,?\s*)*(?:(?:उसे|उसको|वो|वह|इसे|इसको|सब|उसकी|बात)\s+){0,3}छोड़(?:ो|िए|िये|ें|\s+(?:दो|दीजिए|दें))|"
    r"\bforget\s+(?:it|that|about\s+(?:it|that))\b|\bnever\s*mind\b")


@lru_cache(maxsize=4096)
def takes_back(text: str) -> bool:
    """The drug isn't their product after all: "मज़ाक कर रहा था", "मैंने ऐसा नहीं बोला", "गांजा नहीं"."""
    s = _clean(text)
    return bool(_TAKES_BACK.search(s)) or (names_drug(s) is None and any(
        _isnt_it(s, m) for rx, _ in _DRUGS for m in rx.finditer(s)))


# Products people pack. For others the line has to say that it is one (_NAMED), and the call's notes know it a line later.
# Without words that can be about the drug itself: seeds, leaves, powder, medicine, paper.
_GOODS = _rx(rf"{_B}(?:" + "|".join((
    r"snacks?|namkeens?|chips|wafers?|fries|popcorns?|kurkure|bhujia|bakery|biscuits?|cookies?|cakes?|rusks?|bread|dry\s*fruits?|nuts|cashews?|"
    r"kaju|almonds?|badam|pista(?:chios?)?|raisins?|kishmish|makhan[ae]|fox\s*nuts?|peanuts?|spices?|masalas?|chill?i(?:es)?|turmeric|haldi|jeera|"
    r"seasonings?|tea|chai|coffee|milk\s*powder|milk|paneer|ghee|tofu|cheese|butter|rice|atta|flour|besan|maida|poha|oats|granola|cereals?|muesli|dal|pulses|"
    r"millets?|grains?|chocolates?|cand(?:y|ies)|toffees?|sweets|mithai|ladd[ou]o?s?|barfi|khaja|khakhra|papad|pickles?|achaa?r|sauces?|"
    r"ketchup|chutneys?|juices?|beverages?|honey|jaggery|sugar|salt|mukhwas|supari|saunf|momos?|noodles?|pasta|supplements?|protein|whey|"
    r"shampoos?|soaps?|creams?|mehn?di|mehendi|henna|cosmetics?|detergents?|phenyl|pet\s*food|(?:dog|cat)\s*(?:food|treats?)|fertili[sz]ers?|"
    r"(?:vermi\s*)?compost|pesticides?|agarbattis?|incense|camphor|garments?|toys?|food\s*(?:products?|items?)",
    r"नमकीन|स्नैक्?स|चिप्स|वेफ़?र्स?|फ्राइज़?|पॉपकॉर्न|कुरकुरे|भुजिया|मुरमुर[ाे]|चिवड़[ाे]|चिक्की|बेकरी|बिस्क[ुि]ट[\u0900-\u0963]*|कुकीज़?|केक|रस्क|ब्रेड|ड्राई\s*फ्रूट[\u0900-\u0963]*|मेव[ाे]|काजू|बादाम|पिस्ता|"
    r"किशमिश|मखान(?:ा|े|ों)|मू[ंँ]गफली|चन[ाे]|मसाल(?:ा|े|ों)|मिर्च[\u0900-\u0963]*|हल्दी|धनिया|जीर[ाे]|चाय|कॉफ़?ी|दूध|पनीर|घी|मक्खन|चावल|आट[ाे]|मैद[ाे]|बेसन|"
    r"सूजी|पोह[ाे]|ओट्स|दाल(?:ें|ों)?|बाजर[ाे]|रागी|अनाज|चॉकलेट[\u0900-\u0963]*|कैंडी|टॉफ़?ी|मिठाई|मिठाइय[\u0900-\u0963]*|लड्डू[\u0900-\u0963]*|बर्फ़?ी|खाज[ाे]|खाखर[ाे]|पापड़|अचार|सॉस|"
    r"केचप|चटनी|जूस|शरबत|शहद|गुड़|चीनी|शक्कर|नमक|मुखवास|सुपारी|सौंफ|नूडल्स|पास्ता|प्रोटीन|शैम्पू|शैंपू|साबुन|क्रीम|मेहंदी|मेहँदी|डिटर्जेंट|फिनाइल|"
    r"खाद|कम्पोस्ट|कीटनाशक|सत्तू|हींग|इलायची|मेथी|अजवाइन|राजमा|अगरबत्ती|अगरबत्तिय[\u0900-\u0963]*|धूपबत्ती|कपूर|कपड़[ाे]|खिलौन[ाे]|गाजर|गा[ंँ]?ठिया")) + rf"){_E}")
# ... but not "मखाना नहीं", "नमकीन जैसा pouch", "चाय लिख देना", "चाय के packet में भर देंगे", "उसका आटा", "चाय पी रहा हूँ"
_SAYS_NO_TO = _rx(rf"\s+(?:(?:के\s+लिए|का|की|वाल[ाेी]|product)\s+)?{_NO}{_E}")
_GOODS_NOT = _rx(rf"\s+(?:जैस|की\s+तरह|के\s+नाम|नाम\s+से|में\s+(?:डाल|मिल|भर|रख|छुप)|(?:पी|खा)\s+(?:रह|ल|कर)|पीत|पियो|पीनी|खात)|"
                 r"\s+(?:\S+\s+){0,2}?(?:लिख|छाप|छप|print|प्रिंट|(?:बोल|कह|बता)\s*(?:के|कर)(?![\wऀ-ॣ]))|"
                 rf"\s+(?:के|की|वाल[ेी])\s+(?:{_PACK}|डिब्ब\S*|box(?:es)?)\s+में")
_GOODS_NOT_BEFORE = _rx(rf"{_B}(?:इसक[ाेी]|उसक[ाेी]|इनक[ाेी]|उनक[ाेी]|its|like|similar\s+to|as|{_NOT}|{_NOT}\s+for)\s+$")
# another product, in so many words: "किसी और product के लिए बनाते हो?", "मेरा दूसरा product है"; not "और कोई product नहीं है"
_ANOTHER = _rx(rf"{_B}(?:(?:किसी|कोई|एक)\s+(?:और|दूसर[ाेी])|और\s+(?:एक|भी)|दूसर[ाेी]|अलग|another|other|different)\s+(?:products?|प्रोडक्ट्?स?|items?|चीज़?)"
               rf"{_E}(?!.{{0,25}}{_B}(?:नहीं|नही|no|not|nahi|n't))")
_NO_OTHER = _rx(rf"(?:\bno\b|{_NOT})\s+(?:(?:have|got|want|need|sell|make|any|an)\s+){{0,2}}$")
_WORD = rf"(?P<x>[\w{_DEV}]+)"
_POUCH_OF = rf"{_B}{_WORD}\s+(?:की|के|का)\s+(?:packaging|पैकेजिंग|packing|पैकिंग|pouch(?:es)?|पाउच\S*|packets?|पैकेट\S*){_E}(?!\s+में)"
_MATERIAL = _words("plastic प्लास्टिक paper पेपर कागज़ कागज kraft क्राफ्ट silver golden")  # ("paper के pouch", but "product paper है")
_NAMED: tuple[re.Pattern, ...] = tuple(_rx(p) for p in (
    # "पूजा सामग्री के लिए pouch चाहिए", "तो साबूदाने के लिए बना दोगे?", "अच्छा तो साबूदाने के लिए?"
    rf"{_B}{_WORD}\s+के\s+लिए\s+(?:\S+\s+){{0,4}}?(?:{_PACK}|चाहिए|चाहिये|बना|बन\s|बनव|करव|मिल|लगेग|हो\s+(?:जाएग|सक|पाएग)|देख\s+रह)",
    rf"{_B}{_WORD}\s+के\s+लिए\s*[?？]",
    _POUCH_OF,
    rf"{_B}{_WORD}\s+(?:pack|पैक)\s+(?:करन|करव|करत|कर\s+(?:सक|दो))",
    rf"{_B}(?:मैं|हम)\s+(?:\S+\s+){{0,4}}?{_WORD}\s+(?:(?:भी|ही)\s+)?(?:बेचत|बनात|बेच\s+रह|बना\s+रह|(?:manufacture|sell|supply)\s+कर)[\w{_DEV}]*",
    rf"(?:^|[,।?!]\s*){_WORD}\s+(?:(?:भी|ही)\s+)?(?:बेचत|बनात)[ाेी]\s+(?:हैं|हूँ|हूं){_E}",  # "..., मोमबत्ती बनाते हैं"
    rf"{_B}(?:product|प्रोडक्ट)\s+(?:(?:तो|अब|अभी|actually|असल\s+में)\s+)*(?!है{_E})(?![\w{_DEV}]*त[ाीे]\s){_WORD}\s+(?:है|हैं){_E}",
    rf"{_B}(?:product|प्रोडक्ट)\s+है\s+{_WORD}",
    r"\b(?:packaging|pouch(?:es)?|packets?|bags?|sachets?)\s+for\s+(?:(?:my|our|the|some|a|an)\s+)*(?P<x>[a-z]+)",
    r"\bfor\s+(?:my|our)\s+(?P<x>[a-z]+)",
    r"\b(?:what|how|talking)\s+about\s+(?:(?:my|our|the|some|a|an)\s+)*(?P<x>[a-z]+)",
    r"\b(?:i|we)\s+(?:(?:also|mainly|actually|just)\s+)*(?:sell|make|pack|manufacture|produce)\s+(?:(?:my|our|the|some|a|an|only)\s+)*(?P<x>[a-z]+)",
    r"\bproduct\s+is\s+(?:(?:my|our|the|some|a|an|actually|just)\s+)*(?P<x>[a-z]+)"))
# words there that name no product: pointing words, pouches and their material, the order, who or what it is for
_NO_PRODUCT = _words(
    "मेरे मेरा मेरी मुझे हमारे हमारा हमारी हमें अपने अपना अपनी आप आपके आपका आपकी हम मैं तुम लोग लोगों इस इसी इसे इसके इसका इसकी इसको इन इन्हें "
    "इनके इनका इनकी उस उसी उसे उसके उसका उसकी उसको उन उन्हें उनके उनका उनकी ऐसे ऐसा ऐसी वैसे वैसा वैसी जैसे जैसी जिस जिसके किस किसके किसका "
    "किसकी किसी कुछ कोई सब सबके सभी सारे ये यह वो वह वही यही यहाँ यहां वहाँ वहां इतने इतना इतनी कितने कितना कितनी कौन सा सी से पे क्या कैसे कैसा "
    "कैसी खुद नहीं नही ही भी तो और या बस सिर्फ़ सिर्फ जो कि का की के को में पर है हैं था हूँ रोज़ रोज "
    "अच्छा अच्छे अच्छी बढ़िया नया नए नये नई पुराना पुराने सही गलत खराब ठीक बहुत थोड़ा थोड़े ज़्यादा ज्यादा कम बड़ा बड़े बड़ी छोटा छोटे छोटी महंगा "
    "सस्ता असली नकली legal legally लीगल illegal ready तैयार premium best top good bad important same सेम अलग different special "
    "unique famous herbal natural organic medicinal medical licensed licence license लाइसेंस certified approved registered allowed "
    "banned ban genuine original safe pure available simple normal custom customized printed plain loose tight airtight direct directly "
    "locally abroad already just only small big large new own "
    "product products प्रोडक्ट item items चीज़ चीज चीज़ें माल सामान काम धंधा pouch pouches पाउच packet packets पैकेट packaging पैकेजिंग packing "
    "पैकिंग bag bags sachet sachets box design designs डिज़ाइन डिजाइन printing print logo label size साइज़ साइज quantity pieces piece "
    "पीस pcs type types टाइप standup stand center centre quad vacuum zip zipper seal side layer layers foil window spout shape "
    "material color colour colours कलर रंग black white transparent machine "
    "sample samples kit किट rate price quote order orders ऑर्डर moq delivery transport courier export import test trial try start "
    "launch event sale retail wholesale market बाज़ार बाजार online business बिज़नेस company कंपनी brand ब्रांड startup दुकान shop store "
    "factory customer customers client clients ग्राहक ग्राहकों दोस्त दोस्तों भाई बच्चों party patients मरीज़ों family घर personal use यूज़ "
    "इस्तेमाल purpose research hospital medicine दवा दवाई पूजा storage safety quality freshness protection shelf "
    "आज कल परसों अभी बाद महीने महीना साल दिन दिनों हफ़्ते हफ्ते हमेशा बार time टाइम first second next gram ग्राम gm kg किलो ml लीटर inch इंच "
    "सौ हज़ार हजार लाख एक दो तीन चार पाँच पांच दस it its that this these those them him her me us you your mine yours everything "
    "anything something nothing free now sure example instance one ones two all any more less which what who a an the my our is are "
    "not no very so too in at on to by from with for of it's that's myself people everyone someone home friend friends state")


# what it is for, not what it is: "रखने के लिए", "बेचने के लिए" (but साबूदाने, दाने and चने are products)
_VERB = _rx("(?:रख|बेच|भेज|भर|कर|दे|ले|बना|बनवा|करवा|पी|खा|डाल|दिखा|चला|बचा|रोक|ला|जा|आ|हो|रह|मंगवा|मँगवा|छुपा|छिपा|उगा|सुखा|पहुँचा|पहुंचा|"
            "निकाल|देख|काट|बाँट|बांट|संभाल|सँभाल|लगा|छाप|छपवा)ने")


_POUCH_RX = _rx(_POUCH_OF)


def _goods(s: str) -> list[re.Match]:
    """The products on our list that a line really names, in order."""
    goods = list(_GOODS.finditer(s))
    no_to = {m.group(0).lower() for m in goods if _SAYS_NO_TO.match(s, m.end())}  # ("मखाना मखाना नहीं")
    return [m for m in goods if m.group(0).lower() not in no_to and not _GOODS_NOT.match(s, m.end())
            and not _GOODS_NOT_BEFORE.search(s[:m.start()])]


# what may stand between two products of one list: "मिर्ची powder और हल्दी", "मखाना बनाते हैं, dry fruits बनाते हैं"
_LIST_JOIN = _rx(r"(?:\s+(?:powder|पाउडर|भी|वाल[ाेी]|के\s+लिए|का|की|के|बनात\S*|बेचत\S*|हैं|है|हूँ|हूं))*\s*(?:,|और|एवं|तथा|and|&|plus)\s*(?:and\s+|और\s+)?")
# "spices का brand", "मसालों में": the kind of business, not one of the products (when they name products as well)
_KIND_OF = _rx(r"\s+(?:(?:का|के|की)\s+)?(?:brand|business|company|shop|काम|धंधा|दुकान|ब्रांड|बिज़नेस|कंपनी)|\s+में(?![\w\u0900-\u0963])")


# a list that goes on: how many there are isn't known ("dry fruits, milk powder etc.", "वगैरह", "कई सारी चीज़ें")
_OPEN_LIST = _rx(rf"\betc\b|{_B}(?:वगैरह|वगैरा|आदि|और\s+भी|कई|बहुत\s+(?:सारे|सारी|कुछ)|सब\s+कुछ){_E}|\b(?:and\s+(?:so\s+on|more|others)|many|several|multiple)\b")
# "रागी और गुड़ की cookies", "salt and pepper chips": what one product is made of
_MADE_INTO = _rx(r"\s+(?:(?:की|के|का|वाल[ाेी]|flavou?r(?:ed)?)\s+)?")


# "बहुत सारे products हैं मैडम" after naming three (call 61): the three aren't all of them
_MORE_PRODUCTS = _rx(
    rf"{_B}(?:बहुत\s+(?:सारे|सारी|से|सी)|बहुत|कई(?:\s+(?:सारे|सारी|तरह\s+के|तरह\s+की))?|और\s+भी(?:\s+(?:बहुत|कई|कुछ))?(?:\s+(?:सारे|सारी|से|सी))?|"
    rf"many(?:\s+(?:more|other|different))?|several|multiple|lots?\s+of|a\s+lot\s+of)\s+"
    rf"(?:products?|प्रोडक्ट्?स?|items?|आइटम्?स?|variet(?:y|ies)|वैरायटी|वैराइटी|flavou?rs?|फ्लेवर्?स?|variants?|चीज़ें|चीजें){_E}")


def says_more_products(text: str) -> bool:
    """They have many products: the ones they named aren't all of them."""
    return bool(_MORE_PRODUCTS.search(_clean(text)))


@lru_cache(maxsize=4096)
def goods_listed(text: str) -> tuple[str, ...]:
    """The longest plain list of products we know, as they said them: "chilli and turmeric", "मिर्ची, हल्दी और धनिया"."""
    s = _clean(text)
    if _OPEN_LIST.search(s):
        return ()
    goods = _goods(s)
    starts = {m.start() for m in goods}
    lists: list[list[re.Match]] = []
    for m in goods:
        if lists and _LIST_JOIN.fullmatch(s[lists[-1][-1].end():m.start()]):
            lists[-1].append(m)
        else:
            lists.append([m])
    # "मिर्ची और हल्दी का business है" names two products; "masala और snacks का business है, chips के pouch चाहिए" only chips
    lists = [x for x in lists if not _KIND_OF.match(s, x[-1].end())] or lists
    best: tuple[str, ...] = ()
    for found in lists:
        names = tuple(dict.fromkeys(m.group(0) for m in found))
        made = _MADE_INTO.match(s, found[-1].end())
        if len(names) > 1 and made and made.end() in starts:
            return ()
        best = max(best, names, key=len)
    return best if len(best) > 1 else ()


@lru_cache(maxsize=4096)
def names_product(text: str) -> bool:
    """They name a product that is no drug ("चाय के लिए बता दो", "हम सत्तू बनाते हैं")."""
    s = _clean(text)
    if _goods(s):
        return True
    for rx in _NAMED:
        for m in rx.finditer(s):
            word = m["x"].lower()
            if (word not in _NO_PRODUCT and not (word in _MATERIAL and rx.pattern == _POUCH_RX.pattern) and not word.isdigit() and not _VERB.fullmatch(word) and not _GOODS.fullmatch(word)
                    and not any(d.search(word) for d, _ in _DRUGS) and not _SAYS_NO_TO.match(s, m.end("x"))
                    and not _GOODS_NOT.match(s, m.end("x"))):
                return True
    return False


def _says_another(s: str) -> bool:
    another = _ANOTHER.search(s)
    return bool(another and not _NO_OTHER.search(s[:another.start()]))


def other_product(text: str) -> bool:
    """They name a product that is no drug, or say that they have another one."""
    return _says_another(_clean(text)) or names_product(text)


def another_product(text: str, earlier: Sequence[str]) -> bool:
    """They bring up one more product: they say so ("एक और product है"), or name one we know that isn't in their earlier
    lines."""
    s = _clean(text)
    if _says_another(s):
        return True
    named = {m.group(0).lower() for m in _goods(s)}
    return bool(named) and not any(m.group(0).lower() in named for said in earlier for m in _goods(_clean(said)))


def new_product(theirs: Sequence[str]) -> bool:
    """After naming a drug they have named another product: the one to talk about now."""
    last = max((n for n, said in enumerate(theirs) if names_drug(said)), default=None)
    return last is not None and any(names_product(said) for said in theirs[last + 1:])


def refused_drug(theirs: Sequence[str], product: str = "", product_line: int = 0) -> Drug | None:
    """The drug the customer wants packaging for, after all their lines (the newest last), or None. product, product_line:
    the product in the call's notes and the number of the line of theirs it comes from (1 = their first)."""
    drug, named_at = None, 0
    for n, said in enumerate(theirs, 1):
        named = names_drug(said)
        if named is not None:
            drug, named_at = named, n
        elif drug is not None and (takes_back(said) or other_product(said)):
            drug = None
    if drug is not None and product_line >= named_at and names_drug(product) is None and any(
            w not in _NO_PRODUCT and not w.isdigit() for w in re.findall(rf"[\w{_DEV}]+", _clean(product).lower())):
        return None  # (a value like "छोटे zip pouch" is no product)
    return drug


# ---------------------------------------------------------------- what she says
# One after the other, so that a customer who goes on doesn't hear the same words each time, nor two apologies in a row.
# The invitation is for another product and no "anything else?" (endings.left_open): a "नहीं" to it doesn't end the call.
_REFUSAL = (
    ("माफ़ कीजिए, {drug} की packaging हम नहीं बनाते। किसी और product के लिए pouches चाहिए हों, तो बताइए।",
     "Sorry, we don't make packaging for {drug}. If you need pouches for another product, please tell me."),
    ("जी, {drug} के लिए हम packaging नहीं बना पाएंगे। किसी और product के लिए चाहिए हो, तो ज़रूर बताइए।",
     "We really can't make packaging for {drug}. If you have another product, I can help with that."),
    ("माफ़ कीजिए, {drug} की packaging में हम help नहीं कर पाएंगे। किसी और product की packaging चाहिए हो, तो बताइए।",
     "Sorry, we can't help with packaging for {drug}. If it's for another product, please tell me."))
_SAYS_NO = _rx(rf"{_NO}\s+(?:बना|कर|दे\s|हो\s)|\b(?:don'?t|do\s+not|can'?t|cannot|can\s+not|unable\s+to|won'?t)\s+(?:make|help|offer|provide|do|pack)")


def says_no(sentence: str) -> bool:
    """Her sentence says that we don't make something."""
    return bool(_SAYS_NO.search(_clean(sentence)))


def refuses(said: str) -> bool:
    """She says in it that we don't make packaging for a drug (to names_drug that is a denial: "we don't ... ganja")."""
    s = _clean(said)
    return says_no(s) and any(rx.search(s) for rx, _ in _DRUGS)


def refusal(drug: Drug, before: Sequence[str], english: bool) -> str:
    """The next way to say it (`before`: everything she has said on this call)."""
    said = sum(map(refuses, before))
    hindi, en = _REFUSAL[said if said < len(_REFUSAL) else 1 + (said - 1) % (len(_REFUSAL) - 1)]
    return en.format(drug=drug.english) if english else hindi.format(drug=drug.hindi)


_YES = _words("हाँ हां हा हौ हव जी yes yeah haan ji")


def just_heard(text: str, last: str, english: bool) -> str:
    """Her answer when they only react to it ("हाँ", "ठीक है", "नहीं"). `last`: what she had said before."""
    words = [w for w in re.split(r"[\s,।.!?]+", _clean(text).lower()) if w]
    if words and all(w in _YES for w in words):
        go_on = "Yes, please tell me." if english else "जी, बताइए।"
        if last != go_on:
            return go_on
        return "Which product do you need the pouches for?" if english else "जी, किस product के लिए pouches चाहिए?"
    if left_open(last):
        return "Sure." if english else "जी, ठीक है।"
    return "Please tell me if there's anything else." if english else "जी, कुछ और पूछना हो तो बताइए।"


NOTE = ("This customer wants packaging for {drug}. We don't make packaging for that, and you have told them so. Answer this line "
        "of theirs in one short sentence, with nothing about pouches, sizes, quantities, prices, a sample kit, a quote or a "
        "call from our team, and none of your questions. If they have another product, ask which one.")
