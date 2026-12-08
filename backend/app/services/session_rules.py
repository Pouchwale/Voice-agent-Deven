"""Rules on her own sentences: what is not needed, saying sorry once, no 'wow', how a call ends.

Moved unchanged out of session.py (SUPER wave 3, step 1); session.py imports these names back.
"""
from __future__ import annotations

import functools
import re
import unicodedata
from typing import Any

from . import call_memory, pressing
from .endings import asks_anything_else, Ending, may_end, only_agrees
from .line_talk import cant_hear as didnt_get_it
from .numbers import SPOKEN_NUMBER
from .order_size import types_mentioned
from .prompts import detect_mood, hello_check, misheard_note
from .refused import Drug, names_drug, refusal, rule_on, says_no
from .reply_guard import SAFE_LINES
from .session_asks import asks_for_info, asks_who_we_are, says_a_time
from .session_plan import later_lines, Meant, Pressed, told_already
from .session_words import _ends_a_sentence, _her_sentences, _norm_words, is_cut_off


def breaks_refusal(sentence: str, drug: Drug | None) -> bool:
    """A sentence of hers names a drug and doesn't just say that we don't make its packaging. To a customer whose product
    is one (`drug`) she also says nothing about pouch types, the sample kit, a call or a quote, and asks nothing but
    which product."""
    no = says_no(sentence) and not types_mentioned(sentence)
    if names_drug(sentence) is not None and not no:
        return True
    s = unicodedata.normalize("NFC", sentence)
    return drug is not None and not no and bool(
        types_mentioned(s) or _SAMPLE.search(s) or _FOR_A_POUCH.search(s) or call_memory.topics_asked(s) - {"product"}
        or (_REACHES_THEM.search(s) and (_WILL.search(s) or "ूँगी" in s or "ूंगी" in s)))

def call_ending(before: list[dict[str, Any]], text: str, plan: call_memory.Plan, read: bool | None = None,
                meant: Meant | None = None) -> Ending:
    """Whether the customer's line `text` lets the call end (endings.may_end). read: what the AI made of a line that may
    turn us down (_check_refusal), None when it wasn't asked. meant: what it read that they want."""
    complains = told_already(before, text, meant)
    last = next((str(m.get("content") or "") for m in reversed(before) if m.get("role") == "assistant"), "")
    ending = may_end(text, before, asks=asks_for_info(text) and not complains,  # "कितनी बार बताऊँ" asks nothing
                     complains=complains, unclear=bool(misheard_note(text)) or is_cut_off(text),
                     questions_left=plan.next is not None, step_given=any(map(gives_next_step, _her_sentences(last))),
                     later=later_lines(meant))
    if read is None or not ending.unsure:
        return ending
    return Ending(True, "they don't want it") if read else ending._replace(unsure=False)

# the endings she answers with a goodbye straight away (busy: first the time to call back; thanks and "I'll let you know":
# the model decides)
_CLOSES = {"they said bye": "they said bye", "they don't want it": "they don't want any of it", "wrong number": "it is a wrong number",
           "nothing more": "there is nothing more they want to know",
           "the call back is settled": "they can't talk now, and when we call back is settled"}

ANYTHING_ELSE_WORDS = 8  # "और कुछ पूछना चाहेंगे आप?", not "और कुछ, जैसे sample kit के बारे में, जानना है?"

_SAID_NEXT_STEP = re.compile(
    r"(?:team|टीम|expert|एक्सपर्ट|sales\s+person)\s+.{0,60}?(?:call|कॉल|contact|whatsapp|व्हाट्सएप|भेज|send)"
    r"|our\s+(?:team|expert|sales\s+person)\s+will", re.IGNORECASE)

def _asks(spoken: list[str]) -> bool:
    return any("?" in s or "？" in s for s in spoken)

class _ReplyRules:
    """What the last check before her voice needs to know about the reply being spoken (_last_check)."""

    def __init__(self, cfg: dict[str, Any], plan: call_memory.Plan, ending: Ending, *, text: str, may_ask: bool,
                 english: bool, first: bool, last: str, told: bool = False, later: bool = False, asks: bool = False):
        self.cfg = cfg
        self.plan = plan
        self.text = text            # their line
        self.later = later          # they can't talk now, or said no (declined)
        self.declined = False
        self.asks = asks            # their line asks us something
        self.no_drugs = rule_on(cfg)      # the Knowledge base has her refuse illegal drugs
        self.drug: Drug | None = None     # their product is one
        self.hers: list[str] = []         # everything she has said
        self.refused = False              # a sentence of this reply was replaced by our refusal: nothing follows it
        self.small = False          # their quantity is under our minimum
        self.step_said = False      # she has already given our next step
        self.step_when: frozenset[str] = frozenset()  # and the days and times in it
        self.kit_said = False       # she has already brought up the sample kit
        self.pieces: Any = None     # their newest quantity, the line that said it, and all their lines (right_numbers)
        self.source = ""
        self.theirs: list[str] = []
        self.ending = ending        # whether the customer's words let this call end
        self.may_ask = may_ask      # they asked us something: the answer stands alone
        self.english = english
        self.first = first          # her first reply of the call (it may thank them for calling)
        self.last = last            # what she had said before their line
        self.told = told            # "I already told you": they want to go on
        self.replaced = False       # a question was put in the place of a settled one
        self.goodbye_cut = False    # a goodbye nobody had asked for was left out
        self.press = Pressed()      # a customer who keeps asking for what only our expert can give
        self.her_lines: list[str] = []  # everything she has said, by sentence
        self.say_name = asks_who_we_are(text)  # they ask who we are: our name is in the answer

    def may_hang_up(self, spoken: list[str]) -> bool:
        """Only when the customer wants to stop, and never after a question of hers: they get to answer it."""
        return self.ending.ok and not _asks(spoken)

    def our_line(self, spoken: list[str]) -> str:
        """Our own line for a customer who keeps asking (pressing), after the AI's answer to what else they said. "" for
        everybody else, and after a question of hers (never two: the next time they ask gets it)."""
        step = self.press.step
        if not step or (self.press.answer and _asks(spoken)):
            return ""
        if step == "goodbye":
            self.ending = Ending(True, pressing.ENDS_BECAUSE)
        return pressing.line_for(step, self.english, self.small)

    def carry_on(self, spoken: list[str], raw: str) -> str:
        """What she adds when a goodbye was left out, or when the checks left nothing of the reply ("" otherwise). After
        a goodbye that was left out: whether there is anything else (somebody who did want to go says so; asking them the
        next question would be the worst thing to say), but the next question to "I already told you"."""
        if spoken and not (self.goodbye_cut and self.may_ask and not _asks(spoken)) or not raw.strip():
            return ""
        if self.drug is not None:
            return "" if spoken else refusal(self.drug, self.hers, self.english)
        if only_agrees(self.text) and asks_anything_else(self.last):  # an "ok" is no goodbye, and no question either
            invite = "Please tell me if there's anything else." if self.english else "कुछ और पूछना हो तो बताइए।"
            return invite if spoken or self.english else f"जी, {invite}"
        if asks_anything_else(self.last):  # (after other words of hers it would only sound odd)
            return "" if spoken else "Yes, please go ahead." if self.english else "जी, बताइए।"
        if not self.may_ask and (self.later or only_agrees(self.text)):
            return "Sure." if self.english else "जी, ठीक है।"
        if not self.may_ask:
            return "Sorry, could you say that once more?" if self.english else "माफ़ कीजिए, एक बार फिर बोलेंगे?"
        question = call_memory.spoken_question(self.plan.next, self.cfg, self.english)
        if question and not _SAID_NEXT_STEP.search(self.last) and (self.told or not self.goodbye_cut):
            return question
        return "Is there anything else you'd like to know?" if self.english else "और कुछ जानना है आपको?"

# ---------------------------------------------------------------- said once is enough
# Our next step ("हमारी sales team आज ही आपको call करके exact quote बताएगी") is said once in a call. In long practice calls
# it came up to six times, which sounds like a goodbye again and again. The same for the sample kit (the team's rule),
# one question asked twice in a reply, and a "धन्यवाद!" at the end of a reply.
_OUR_TEAM = re.compile(r"team|टीम|sales\s+person|expert|एक्सपर्ट", re.IGNORECASE)

_REACHES_THEM = re.compile(
    r"(?:call|कॉल)\s+(?:back\s+)?कर|(?:call|कॉल|quote)\s+(?:\S+\s+){0,3}?(?:नहीं|नही)\s+(?:कर|भेज|दे)|contact\s+कर|quote(?![a-z])\s+(?:\S+\s+){0,8}?(?:भेज|send)|"
    r"(?:whatsapp|व्हाट्सएप)\s+(?:पर|पे)\s+(?:\S+\s+){0,8}?quote|will\s+(?:\w+\s+){0,2}?(?:call|contact)\b|"
    r"will\s+(?:\w+\s+){0,2}?(?:send|share)\s+(?:\w+\s+){0,4}?quote", re.IGNORECASE)

_WILL = re.compile(unicodedata.normalize("NFC", r"(?:ेगी|ेगा|ेंगे|ेंगी|एगी|एगा|एँगे|एंगे)(?![ऀ-ॣ])|\bwill\b"), re.IGNORECASE)

_SAMPLE = re.compile(r"sample|सैंपल|सैम्पल|सेम्पल|(?<![a-z])kit(?![a-z])|किट", re.IGNORECASE)

_OFFERS_KIT = re.compile(r"(?:sample|सैंपल|सैम्पल|सेम्पल)\s*(?:kit|किट).*?(?:order\s+कर|ले\s+सक|लेना|लीजिए|लीजिएगा|देख\s+(?:सक|ल)|मँगव|मंगव|"
                         r"मदद|help|\btry\b|अच्छा\s+रहेगा|समझन|बता\s+सकती|if\s+you\s+like|you\s+can\s+order)|"
                         r"(?:अगर\s+आप\s+चाहें|if\s+you\s+like).*?(?:sample|सैंपल)\s*(?:kit|किट)", re.IGNORECASE)

_FOR_A_POUCH = re.compile(  # advice, also without naming a type: "airtight packaging सही रहेगी", "freshness बनी रहेगी"
    r"moisture|freshness|air[\s-]?tight|barrier|shelf\s+life|नमी|ताज़गी|"
    r"(?:सही|best|अच्छ[ाेी]|बढ़िया|ठीक|suitable)\s+(?:रहेग|रहेंग|रहता|रहती|रहते|होगा|होगी)|suggest|recommend|works?\s+(?:best|well)", re.IGNORECASE)

_ABOUT_KIT = re.compile(_SAMPLE.pattern + r"|test|टेस्ट|trial|ट्रायल|\btry\b|charge|shipping|199|free|फ्री|quality|देखन|दिखा|check|चेक", re.IGNORECASE)

_DAYS_SAID = frozenset(unicodedata.normalize("NFC", w) for w in (
    "कल परसों सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार monday tuesday wednesday thursday friday saturday sunday tomorrow "
    "सुबह दोपहर शाम रात morning afternoon evening").split())

_ABOUT_NEXT_STEP = re.compile(
    r"team|टीम|expert|एक्सपर्ट|call|कॉल|phone|फ़ोन|फोन|contact|quote|quotation|कोटेशन|rates?(?![a-z])|रेट|price|whatsapp|व्हाट्सएप|"
    r"आगे|next|process|कब(?![ऀ-ॣ])|\bwhen\b|भेज|send|बजे|connect|(?<![a-z])time(?![a-z])|टाइम|समय", re.IGNORECASE)

_BARE_THANKS = re.compile(r"^\s*(?:(?:जी|बहुत|आपका|तो)[\s,-]+)*(?:धन्यवाद|शुक्रिया|thank\s+you|thanks)(?:\s+(?:जी|आपका|so\s+much|very\s+much))*"
                          r"\s*[।.!]*\s*$", re.IGNORECASE)

_SORRY = re.compile(unicodedata.normalize("NFC",
    r"^\s*(?:जी\s*,?\s*)?(?:(?:माफ़|माफ)\s+(?:कीजिए|कीजिएगा|करना|करिए|करिएगा)|sorry|सॉरी|i'?m\s+(?:so\s+|very\s+)?sorry|my\s+apologies)"
    r"(?![a-zऀ-ॣ])[\s,।.!]*(?P<rest>.*)$"), re.IGNORECASE | re.DOTALL)

@functools.lru_cache(maxsize=4096)  # the whole call is read again on every turn
def gives_next_step(sentence: str) -> bool:
    """"हमारी team आज ही आपको call करके exact quote बता देगी", "Our team will call you today": what happens after the call.
    Not the kit's details on WhatsApp, and not "exact rate हमारे expert बता देंगे" (an answer)."""
    s = unicodedata.normalize("NFC", sentence)
    return (not s.rstrip().endswith(("?", "？")) and bool(_OUR_TEAM.search(s) and _REACHES_THEM.search(s) and _WILL.search(s))
            and not _SAMPLE.search(s))

@functools.lru_cache(maxsize=1024)
def _when_said(sentence: str) -> frozenset[str]:
    """The days in a sentence, and the numbers when it names a clock time ("कल शाम साढ़े चार बजे"): an agreed time said for
    the first time is news, so that sentence stays."""
    s = unicodedata.normalize("NFC", sentence.lower())
    words = _norm_words(s)
    clock = says_a_time(s) or "बजे" in words or bool(re.search(r"\b(?:am|pm|between)\b", s))
    return frozenset(w for w in words if w in _DAYS_SAID or (clock and re.fullmatch(SPOKEN_NUMBER, w, re.IGNORECASE)))

SAME_QUESTION = 0.6  # word overlap (Jaccard) above which two questions of hers are the same question (review evidence)


def _words_of(text: str) -> set[str]:
    return {w for w in _norm_words(unicodedata.normalize("NFC", text)) if w}


def asked_often(sentence: str, her_lines: list[str]) -> int:
    """How often she has already asked nearly this question in this call (any language, any topic): the same measure
    the call review uses to find repeated questions (review/evidence.py: 60% of the words the same)."""
    if not sentence.rstrip().endswith(("?", "？")) or call_memory._CANT_HEAR.search(sentence):
        return 0  # (asking them to say it again, because she couldn't hear them, may come as often as needed)
    mine = _words_of(sentence.rstrip("?？ "))
    if len(mine) < 3:
        return 0
    n = 0
    for line in her_lines:
        if "?" in line or "？" in line:
            theirs = _words_of(line.rstrip("?？ "))
            if theirs and len(mine & theirs) / len(mine | theirs) >= SAME_QUESTION:
                n += 1
    return n


def not_needed(sentence: str, spoken: list[str], rules: _ReplyRules) -> str | None:
    """Why a sentence of hers is left out (None: it is said). "repeated": she has said it already. "small_order": a call or
    a quote from our team for a quantity under our minimum, where there is none (the team, 2026-11-30). What they ask
    about, a call back they want and a goodbye they asked for stay. Never the end of a sentence she has begun."""
    if spoken and not _ends_a_sentence(spoken[-1]):
        return None
    words, topics = _norm_words(sentence), call_memory.topics_asked(sentence)
    if len(words) >= 3 and any(_norm_words(s) == words for s in spoken):
        return "repeated"
    if topics and topics <= frozenset().union(*(call_memory.topics_asked(s) for s in spoken)):
        return "repeated"  # "Pouch का size क्या होगा? क्या आपको size पता है?"
    # never the same question a third time (call 111: "By when do you think your design will be ready?" 7 times), in
    # any words or language; again only when they couldn't hear her (as call_memory.one_question allows)
    if (not (didnt_get_it(rules.text) or hello_check(rules.text))
            and asked_often(sentence, rules.her_lines) >= call_memory.MAX_ASKS):
        return "same_question"
    if (rules.ending.ok or sentence.rstrip().endswith(("?", "？")) or didnt_get_it(rules.text) or hello_check(rules.text)
            or any(sentence == line for pair in SAFE_LINES.values() for line in pair)):
        return None  # (they didn't hear it: she says it again)
    if spoken and _BARE_THANKS.match(sentence):
        return "repeated"
    # (the first sentence of an answer stays, except right before our closing message)
    if (rules.press.step and (about := pressing.hands_over(sentence)) and about <= rules.press.again):
        return "repeated_handover"
    if (spoken or not rules.asks) and not gives_next_step(sentence) and pressing.said_before(
            sentence, rules.her_lines, spoken, rules.text, again=rules.press.again):
        return "repeated_handover"
    if rules.asks or (rules.later and not rules.declined):
        return None
    asked = re.findall(r"[^।.?!？]*[?？]", rules.last)  # "अभी तुरंत करवा दीजिए" answers her "call कब करें?" (call 81)
    if gives_next_step(sentence) and not _ABOUT_NEXT_STEP.search(f"{rules.text} {asked[-1] if asked else ''}"):
        if rules.small:
            return "small_order"
        return "repeated" if rules.step_said and _when_said(sentence) <= rules.step_when else None
    if (rules.kit_said and _OFFERS_KIT.search(sentence) and not (_OUR_TEAM.search(sentence) and _WILL.search(sentence))
            and not _ABOUT_KIT.search(rules.text) and not _SAMPLE.search(rules.last)):
        return "repeated"
    return None

def sorry_once(sentence: str, spoken: list[str], rules: _ReplyRules) -> str:
    """Without a second "माफ़ कीजिए" in a row: with the note for an irritated customer, all 11 replies of a practice call
    began with one. Not when this line of theirs gives her a new reason, or in a goodbye."""
    m = _SORRY.match(unicodedata.normalize("NFC", sentence))
    if (spoken or m is None or rules.told or rules.ending.ok or detect_mood(rules.text) == "irritated"
            or call_memory.asks_to_repeat(sentence) or not _SORRY.match(unicodedata.normalize("NFC", rules.last))):
        return sentence
    rest = m["rest"].strip()
    if re.search(r"[ऀ-ॣ]", sentence):
        return rest if rest.startswith("जी") else f"जी {rest}" if rest.split(",")[0].endswith("जी") else f"जी, {rest}".rstrip()
    return rest[:1].upper() + rest[1:] if rest else "Right,"

_WOW = re.compile(r"(?:अरे[ ,]*)?वाह")

def no_wow(sentence: str) -> str:
    """"अरे वाह" sounded put on to the user (call 74; 20 of 492 replies had it): a sentence that opens with it opens with
    "अच्छा" instead. "वाहन" is another word and stays."""
    s = sentence.strip()
    m = _WOW.match(s)
    if not m:
        return sentence
    nxt = s[m.end():m.end() + 1]
    if nxt and (nxt.isalpha() or unicodedata.category(nxt).startswith("M")):
        return sentence
    rest = s[m.end():].lstrip()
    if rest.startswith("जी") and not (rest[2:3].isalpha() or unicodedata.category(rest[2:3] or " ").startswith("M")):
        rest = rest[2:]
    rest = rest.lstrip(" ,!।.")
    if rest:
        return f"अच्छा, {rest}"
    return "अच्छा," if s.endswith(",") else "अच्छा।"  # "अरे वाह," is often the first piece of a longer sentence

_GUJARATI = re.compile(r"[઀-૿]")

def one_script(sentence: str) -> str:
    """Hindi words in Devanagari only. Call 114 (8 Dec 2026): the model wrote one Gujarati word into a Hindi sentence ("જો
    pouch flat रखना हो"), which the Hindi voice can't read. Gujarati letters stand in the same places of their Unicode
    block as the Devanagari ones, so each becomes its Devanagari twin ("જો" -> "जो")."""
    if not _GUJARATI.search(sentence):
        return sentence
    return _GUJARATI.sub(lambda m: chr(ord(m.group()) - 0x180), sentence)
