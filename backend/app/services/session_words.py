"""Words and short-line shapes of a customer turn: reactions, greetings, questions, cut-off lines.

Moved unchanged out of session.py (SUPER wave 3, step 1); session.py imports these names back.
"""
from __future__ import annotations

import re

from .endings import _SPLIT as _PUNCT, asks_anything_else, nothing_more, only_thanks, says_bye, wants_to_end_call


BACKCHANNELS = {
    "हाँ", "हां", "हा", "जी", "हाँजी", "हांजी", "जी हाँ", "हम्म", "हम", "अच्छा", "ओके", "ठीक", "ठीक है", "हूँ",
    "haan", "han", "ha", "ji", "hmm", "hm", "ok", "okay", "achha", "acha", "accha", "right", "yes", "yeah",
    "uh", "huh", "mm", "hmmm", "theek", "ठीक है जी",
    # reactions while she explains: on call 77 "अच्छा, ओह" stopped her in the middle of the MOQ answer
    "ओह", "ओहो", "ओह्ह", "ओ", "अरे", "वाह", "सही", "सही है", "बढ़िया", "बढिया", "बिल्कुल", "बिलकुल", "हूं", "हुं", "हुँ",
    "हं", "उम्म", "अं", "समझ गया", "समझ गई", "समझ गए", "oh", "ohh", "oho", "wow", "sahi", "nice", "great", "sure",
    "got it", "i see",
}

GREETING_WORDS = {"hello", "helo", "hallo", "hi", "हेलो", "हैलो", "हेल्लो", "हलो", "बोलिए", "बोलो", "हाँ बोलिए", "जी बोलिए"}

# a run of reactions ("अच्छा ओह", "हाँ हाँ हाँ", "ओके जी, समझ गया") counts as one, up to this many of them
MAX_BACKCHANNEL_WORDS = 5

_REACTION_PHRASE_WORDS = max(len(p.split()) for p in BACKCHANNELS | GREETING_WORDS)

_SINGLE_REACTIONS = {p for p in BACKCHANNELS if " " not in p}

_REACTION_WORDS = {w for p in BACKCHANNELS for w in p.split()}

_GREETING_REACTION_WORDS = {w for p in GREETING_WORDS for w in p.split()}

# A turn that trails off on one of these is usually not finished ("मुझे pouch चाहिए, और..."): people pause
# mid-thought on the phone, and jumping in at that moment is the most robotic thing an agent can do.
_TRAILING_WORDS = {
    "और", "तो", "कि", "लेकिन", "पर", "मगर", "मतलब", "जैसे", "या", "क्योंकि", "अगर", "जो", "वो", "वह", "यानी",
    "का", "की", "के", "में", "से", "को", "भी", "हम्म", "अं", "उम",
    "aur", "toh", "ki", "lekin", "matlab", "jaise", "ya", "kyunki", "agar",
    "and", "but", "so", "or", "because", "like", "the", "a", "an", "of", "to", "with", "for", "um", "uh",
}

# Question detection picks a "thinking" filler (हम्म, एक second) over an acknowledgement (जी, अच्छा).
_QUESTION_WORDS = {"क्या", "कितना", "कितने", "कितनी", "कैसे", "कैसा", "कब", "कहाँ", "कहां", "कौन", "कौनसा", "क्यों",
                   "kya", "kitna", "kitne", "kaise", "kab", "kahan", "kaun", "kyun", "price", "rate", "cost"}

_QUESTION_STARTS = {"what", "how", "when", "where", "which", "who", "why", "can", "could", "do", "does", "is",
                    "are", "will", "would"}

_THINKING_MARKERS = ("हम्म", "hmm", "second", "सेकंड", "मिनट", "minute", "देखती", "देखता", "let me")

# a few words that say nothing on their own and don't finish a sentence: "तो कौन", "आप क्या अपना" (real calls)
_CUT_OFF_WORDS = {"आप", "तुम", "मैं", "हम", "क्या", "कौन", "कौनसा", "कैसे", "कैसा", "कब", "कहाँ", "कहां", "किस", "अपना", "अपनी",
                  "अपने", "मेरा", "मेरी", "मेरे", "आपका", "आपकी", "आपके", "हमारा", "हमारी", "हमारे", "वो", "ये", "यह", "वह", "तो",
                  "कि", "और", "का", "की", "के", "को", "में", "से", "पर", "भी", "ना"}

def _turn_key(text: str) -> str:
    """What a customer turn says, ignoring case, punctuation and the spelling variants speech recognition
    flips between in a partial and its final transcript (आवाज / आवाज़, हां / हाँ)."""
    return " ".join(_norm_words(text)).replace("़", "").replace("ँ", "ं")

def _norm_words(text: str) -> list[str]:
    return [w for w in _PUNCT.split(text.lower()) if w]

def sounds_unfinished(text: str) -> bool:
    """The customer stopped mid-sentence (trailing comma / "..." / connector like "और", "तो", "and")."""
    t = text.strip()
    if not t or t.endswith(("?", "？")):
        return False
    if t.endswith((",", "...", "…", "-", "–")):
        return True
    words = _norm_words(t)
    return bool(words) and words[-1] in _TRAILING_WORDS

def is_question(text: str) -> bool:
    t = text.strip()
    if t.endswith(("?", "？")):
        return True
    words = _norm_words(t)
    return bool(words) and (words[0] in _QUESTION_STARTS or any(w in _QUESTION_WORDS for w in words))

def is_backchannel(text: str, *, greeting: bool = False) -> bool:
    """Only reaction sounds ("हाँ", "अच्छा ओह", "हाँ हाँ हाँ", "ओके जी"): no request, no answer of their own.
    greeting=True also counts "Hello?" / "बोलिए" (while she greets them, or while she is audibly talking: her voice
    already answers the line check)."""
    words = _norm_words(text)
    if not words:
        return True
    allowed = BACKCHANNELS | (GREETING_WORDS if greeting else set())
    units, i = 0, 0
    while i < len(words):  # whole reactions, longest first: "ठीक है जी" is one, a lone "है" is none
        for size in range(min(_REACTION_PHRASE_WORDS, len(words) - i), 0, -1):
            if " ".join(words[i:i + size]) in allowed:
                i += size
                units += 1
                break
        else:
            return False
    return units <= MAX_BACKCHANNEL_WORDS

def could_be_reaction(partial: str, *, greeting: bool = False) -> bool:
    """A partial transcript that may still be growing into a reaction ("ओके जी समझ" of "ओके जी समझ गया", "है" of
    "ठीक है"): it does not stop her yet; the final transcript decides (is_backchannel)."""
    words = _norm_words(partial)
    allowed = _REACTION_WORDS | (_GREETING_REACTION_WORDS if greeting else set())
    return len(words) <= MAX_BACKCHANNEL_WORDS and all(w in allowed for w in words)

def is_cut_off(text: str) -> bool:
    """A fragment that asks nothing yet: up to four little words, no verb, no question mark ("तो कौन", "आप क्या अपना")."""
    t = text.strip()
    words = _norm_words(t)
    return (len(words) >= 2 and len(words) <= 4 and not t.endswith(("?", "？"))
            and all(w in _CUT_OFF_WORDS for w in words))

def ends_the_conversation(text: str, last_agent_text: str = "") -> bool:
    """"thank you", "bye", "phone रखो", or "नहीं नहीं ठीक है मैम" right after she asked whether there is anything else: her
    reply is a goodbye, and a filler in front of it ("अच्छा जी ... आपका time देने के लिए thank you!") is not what a person says
    at the end of a call (call 74)."""
    return (wants_to_end_call(text) or says_bye(text) or only_thanks(text)
            or (asks_anything_else(last_agent_text) and nothing_more(text)))

def _ends_a_sentence(piece: str) -> bool:
    return piece.rstrip().endswith(("।", ".", "!", "?", "？"))

def _her_sentences(said: str) -> list[str]:
    return [s for s in re.split(r"(?<=[।.!?])\s+", said.strip()) if s]
