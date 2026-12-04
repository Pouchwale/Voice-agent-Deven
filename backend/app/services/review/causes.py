"""Why each finding happened, checked by code (roadmap F3).

The judge names a cause for every finding. The code keeps it only when the call shows it:

  missing_fact   the knowledge has no such fact: the customer's ask is in the call, no fact is quoted, and the
                 missing fact's words are not all on one line of what she was told
  policy_blocks  our facts or rules stop her answering: the rule's exact words are quoted from what she was told
  ignored        she had the fact or rule and didn't use it: its exact words are quoted from what she was told
  invented       she said a fact we never gave her (a wrong_info finding marked "not in the knowledge"); dropped
                 before this when its number or term IS in what she was told
  code_rule      our code made her say it: our reply guard or ending rule acted at that reply, or the customer's line
                 asks for something only our expert gives, which our code tells her to hand over (the same check the
                 call used, on the customer line the reply answers: roadmap D1's line ids)
  speech_audio   the speech recognition or the line: a misheard finding, or a line heard and not answered
  technical      speed and turn-taking: a slow reply, talking over, dead air or our line failing, measured there

Anything else becomes "unclear", with the reason in the review's proof notes: a cause is never accepted unchecked
(the audit found 0 of 5 "missing fact" claims checked, and 28 of 32 "wrong information" findings without a cause).
"""
from __future__ import annotations

import re
from typing import Any

from .evidence import norm_text, quote_in_turn
from .fact_change import _facts

CAUSES = ("missing_fact", "policy_blocks", "ignored", "invented", "code_rule", "speech_audio", "technical")
UNCLEAR = "unclear"
CAUSE_HELP = {
    "missing_fact": "the knowledge has no such fact (name it in \"missing\")",
    "policy_blocks": "our facts or rules stop her answering (copy the rule's words into \"kb_quote\")",
    "ignored": "she had the fact or rule and didn't use it (copy its words into \"kb_quote\")",
    "invented": "she stated a fact we never gave her (wrong_info with \"not_in_kb\": true)",
    "code_rule": "our code made her say it (the reply guard, the ending rule, or the hand-over our code gives for "
                 "a price, an exact size or spec, or payment terms)",
    "speech_audio": "speech recognition or the phone line got the customer wrong",
    "technical": "speed or turn-taking (slow reply, talking over the customer)",
}
# Measured facts (evidence.py) that show a technical cause at that agent turn
TECHNICAL_FACTS = {"slow_reply", "talked_over", "dead_air", "monologue", "our_line_failed"}
# Facts that show our code, not the model, decided what the customer heard at that agent turn
CODE_FACTS = {"guard_blocked", "our_rule"}
# Facts at a customer turn that show the recognition or the line lost what they said
HEARING_FACTS = {"not_answered"}
# Categories about questions she left to our expert or didn't answer: where code told her to hand over, the cause is
# our code, whatever the judge says (an evasion is only an evasion when nobody told her to)
HANDOVER_CATEGORIES = ("ignored_question", "repeated_handover", "missed_meaning", "wrong_info")
_STOP = frozenset({
    "the", "and", "for", "with", "our", "their", "they", "what", "which", "about", "from", "that", "this", "have",
    "does", "do", "is", "are", "can", "how", "much", "many", "any", "your", "you", "per", "its", "not", "fact",
    "facts", "detail", "details", "info", "information", "customer", "customers", "asked", "asks", "ask", "whether",
    "क्या", "है", "हैं", "का", "की", "के", "में", "से", "को", "और", "भी", "कितना", "कितने", "कितनी", "कैसे", "कब",
    "तो", "पर", "हम", "आप", "यह", "वह", "एक",
})
_TERM = re.compile(r"[a-z0-9]+|[ऀ-ॣ०-९ॱ-ॿ]+")  # (not the danda "।": tests/test_full_stop.py)


# Number words, read as whole numbers ("पाँच सौ" is 500, not "पाँच" and "सौ": the words alone are in almost any text)
_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पाँच": 5, "पांच": 5, "छह": 6, "छः": 6, "सात": 7, "आठ": 8, "नौ": 9,
    "दस": 10, "पंद्रह": 15, "बीस": 20, "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70,
    "अस्सी": 80, "नब्बे": 90, "डेढ़": 1.5, "ढाई": 2.5,
}
_HUNDRED = {"hundred", "सौ"}
_BIG = {"thousand": 1000, "हज़ार": 1000, "हजार": 1000, "lakh": 100000, "lakhs": 100000, "लाख": 100000,
        "crore": 10**7, "करोड़": 10**7, "million": 10**6}
_NUM_TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[a-z]+|[ऀ-ॣॱ-ॿ]+")


def numbers(text: str) -> set[str]:
    """The numbers in a text, as values: "1,000", "एक हज़ार" and "one thousand" are all "1000"; "one ninety nine" (how
    she says ₹199) is "199"; consecutive number words make one number."""
    out: set[str] = set()
    total = current = 0.0
    run = False
    last_unit = False

    def close() -> None:
        nonlocal total, current, run, last_unit
        if run:
            value = total + current
            out.add(str(int(value)) if value == int(value) else str(value))
        total = current = 0.0
        run = last_unit = False

    for tok in _NUM_TOKEN.findall(str(text or "").lower()):
        if tok[0].isdigit():
            close()
            try:
                value = float(tok.replace(",", "").rstrip("."))
                out.add(str(int(value)) if value == int(value) else str(value))
            except ValueError:
                out.add(tok)
        elif tok in _UNITS:
            if last_unit and _UNITS[tok] >= 10 and current < 10:  # "one ninety nine": 1 then 99 -> 199
                current = current * 100 + _UNITS[tok]
            elif last_unit and _UNITS[tok] < 10 and current >= 20 and current % 10 == 0:  # "ninety nine"
                current += _UNITS[tok]
            elif last_unit:
                current = current * 100 + _UNITS[tok]
            else:
                current += _UNITS[tok]
            run, last_unit = True, True
        elif tok in _HUNDRED:
            current = (current or 1) * 100
            run, last_unit = True, False
        elif tok in _BIG:
            total += (current or 1) * _BIG[tok]
            current = 0.0
            run, last_unit = True, False
        else:
            close()
    close()
    return out


def terms(text: str) -> set[str]:
    """The words that carry meaning: no stop words, Latin words of 3+ letters, Devanagari words of 2+ letters."""
    out = set()
    for w in _TERM.findall(norm_text(text)):
        if w in _STOP or w.isdigit():
            continue
        if (w.isascii() and len(w) >= 3) or (not w.isascii() and len(w) >= 2):
            out.add(w)
    return out


def told_line(words: str, told: str) -> str | None:
    """A line of what she was told that holds every meaning word of `words` (None: no such line, or no words)."""
    want = terms(words)
    if not want or not told:
        return None
    for line in told.splitlines():
        if line.strip() and want <= terms(line):
            return line.strip()[:200]
    return None


# The parts of what she was told that hold facts she may tell customers (agent.agent_brief's section titles). Her
# built-in rules are left out here: their example lines ("आपने पाँच सौ pouches की बात की थी") and list numbers would
# excuse almost any number.
FACT_SECTIONS = ("Business knowledge", "Objection answers")
BRIEF_SECTIONS = ("Business knowledge", "Objection answers", "Call flow", "Qualification questions", "Learned rules",
                  "Lead-scoring rules", "Built-in rules of the agent")


def facts_part(told: str) -> str:
    """The fact sections of what she was told (all of it when it has no "## " sections)."""
    lines = (told or "").splitlines()
    if not any(line.startswith(tuple(f"## {t}" for t in BRIEF_SECTIONS)) for line in lines):
        return told or ""
    keep, out = False, []
    for line in lines:
        if line.startswith(tuple(f"## {t}" for t in BRIEF_SECTIONS)):  # (the knowledge's own "## Company" isn't one)
            keep = line.startswith(tuple(f"## {t}" for t in FACT_SECTIONS))
        elif keep:
            out.append(line)
    return "\n".join(out)


def claim_in_told(quote: str, told: str | None) -> str | None:
    """Why an "invented" claim is NOT invented: its words, or every number in it (as a value: "एक हज़ार" = "1,000"), or
    its terms, are in the facts she was told."""
    if not told or not quote:
        return None
    told = facts_part(told)
    if quote_in_turn(quote, told):
        return "her words are in what she was told"
    said = numbers(quote)
    if said and said <= numbers(told):
        return f"its number{'s' if len(said) > 1 else ''} ({', '.join(sorted(said))}) {'are' if len(said) > 1 else 'is'} in what she was told"
    line = told_line(quote, told) if not said else None
    if line:
        return f"its terms are in what she was told (\"{line[:80]}\")"
    return None


def _turn_ids(pack: dict[str, Any]) -> list[str]:
    return [t["id"] for t in pack["turns"]]


def answered_text(turn: str, pack: dict[str, Any]) -> str:
    """The customer's words this agent reply answers: the customer turns right before it (back to the previous agent
    turn). Lines carry roadmap D1's ids, so a reply that answered a joined line covers all of it."""
    ids = _turn_ids(pack)
    if turn not in ids:
        return ""
    words = []
    for t in reversed(pack["turns"][:ids.index(turn)]):
        if t["role"] == "agent":
            break
        words.append(t["text"])
    return " ".join(reversed(words))


def code_told(turn: str, pack: dict[str, Any]) -> str | None:
    """What of our code decided this agent reply, or None: a guard or ending-rule fact at that turn, or a customer
    line that our code hands to the expert (session.needs_expert, the check the call itself used)."""
    for f in pack["facts"]:
        if f.get("turn") == turn and f["type"] in CODE_FACTS:
            return f["text"]
    text = answered_text(turn, pack)
    if text:
        from ..session import needs_expert  # (imported here: the review never needs the call code otherwise)
        try:
            if needs_expert(text):
                return f"the customer's line asks what only our expert gives, so our code told her to hand it over (\"{text[:80]}\")"
        except Exception:  # noqa: BLE001  (a reading error must not stop a review)
            return None
    return None


def _measured(turn: str, pack: dict[str, Any], kinds: set[str]) -> str | None:
    near = {turn}
    ids = _turn_ids(pack)
    if turn in ids:  # also the customer turns it answers
        for t in reversed(pack["turns"][:ids.index(turn)]):
            if t["role"] == "agent":
                break
            near.add(t["id"])
    for f in pack["facts"]:
        if f.get("turn") in near and f["type"] in kinds:
            return f["text"]
    return None


def default_cause(item: dict[str, Any], kb_ok: bool, pack: dict[str, Any], technical: tuple[str, ...]) -> str:
    """The cause when the judge gave none (or none we know): from what the finding itself proves."""
    if item["category"] in technical:
        return "technical"
    if item["category"] == "misheard":
        return "speech_audio"
    if item.get("not_in_kb"):
        return "invented"
    if kb_ok:
        return "ignored"
    if code_told(item["turn"], pack):
        return "code_rule"
    return UNCLEAR


def check_cause(item: dict[str, Any], raw: dict[str, Any], pack: dict[str, Any], told: str | None,
                technical: tuple[str, ...]) -> tuple[str, str, str | None]:
    """(cause, what proves it, why the judge's cause was not kept or None). `item` is the finding as validated so far;
    `raw` the judge's own item (its "cause", "kb_quote" and "missing")."""
    turn, category = item["turn"], item["category"]
    kb_quote = str(raw.get("kb_quote") or "").strip()[:300]
    kb_ok = bool(told and kb_quote and quote_in_turn(kb_quote, told))
    claimed = str(raw.get("cause") or "").strip().lower()
    cause = claimed if claimed in CAUSES else default_cause(item, kb_ok, pack, technical)
    told_code = code_told(turn, pack)

    def unclear(why: str) -> tuple[str, str, str | None]:
        return UNCLEAR, "", f"cause \"{cause}\" for {category} at {turn} ({why})"

    # a hand-over our code asked for is our code's, not an evasion of the model (roadmap F3, with D1's line ids)
    if told_code and cause in ("ignored", "missing_fact", "invented") and category in HANDOVER_CATEGORIES:
        return "code_rule", told_code, (f"cause \"{cause}\" for {category} at {turn} became code_rule (our code told "
                                        "her to hand it over)")
    if cause == "technical":
        if category in technical:
            return cause, category.replace("_", " "), None
        proof = _measured(turn, pack, TECHNICAL_FACTS)
        return (cause, proof, None) if proof else unclear("no slow reply, talking over or line failure measured there")
    if cause == "speech_audio":
        if category == "misheard":
            return cause, "misheard", None
        proof = _measured(turn, pack, HEARING_FACTS)
        return (cause, proof, None) if proof else unclear("nothing shows the customer was misheard there")
    if cause == "code_rule":
        return (cause, told_code, None) if told_code else unclear("no code rule acted at that reply")
    if cause in ("ignored", "policy_blocks"):
        if item.get("not_in_kb"):
            return unclear("it also says the fact isn't in the knowledge")
        if not kb_ok:
            return unclear("the fact or rule isn't quoted from what she was told")
        return cause, kb_quote, None
    if cause == "invented":
        if category == "wrong_info" and item.get("not_in_kb"):
            return cause, "not in what she was told", None
        return unclear("only a wrong_info finding marked \"not in the knowledge\" can be invented")
    if cause == "missing_fact":
        missing = str(raw.get("missing") or raw.get("topic") or "").strip()[:120]
        if kb_ok:
            return unclear("a fact is quoted from what she was told, so it isn't missing")
        if not missing:
            return unclear("the missing fact isn't named")
        if not (answered_text(turn, pack) or item.get("earlier")):
            return unclear("no customer line asks for it")
        line = told_line(missing, told or "")
        if line:
            return unclear(f"\"{missing}\" is in what she was told: \"{line[:80]}\"")
        return cause, missing, None
    return UNCLEAR, "", None
