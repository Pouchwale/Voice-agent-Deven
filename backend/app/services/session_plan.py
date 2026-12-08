"""The call's plan for one turn: what kind of answer, what is still to ask, pressing, refusals.

Moved unchanged out of session.py (SUPER wave 3, step 1); session.py imports these names back.
"""
from __future__ import annotations

import functools
import re
from typing import Any, NamedTuple

from ..config import get_settings
from . import call_memory, earlier_calls, pressing
from .endings import (asked_no_calls, Ending, maybe_no, no_calls_if, not_now, nothing_more, only_agrees, says_bye,
    turns_us_down, wants_to_end_call, wrong_number)
from .knowledge import moq_rule, special_types
from .line_reader import products_said, worth_reading
from .line_talk import cant_hear as didnt_get_it
from .off_topic import asks_off_topic, off_topic_line
from .order_size import order_so_far, OrderRead, suggested_types, types_named, types_refused
from .prompts import hello_check, language_request, misheard_note, says_already_told, understood_note
from .refused import Drug, just_heard, names_drug, new_product, refusal, refused_drug, rule_on, says_more_products
from .session_asks import (_refused_product, asks_about_us, asks_for_a_call, asks_for_info, asks_to_delete,
    asks_what_we_make, kit_was_offered, says_a_time, wants_our_expert, wants_to_speak)
from .session_words import is_backchannel, is_cut_off


# ---------------------------------------------------------------- what is settled, and the last check before her voice
@functools.lru_cache(maxsize=4096)  # the whole call is read again on every turn
def answer_kind(text: str) -> str:
    """What a line of theirs can be (call_memory): "" nothing (a line check, words nobody could make out, "I didn't
    understand", a language request), "asks" (a question), "yes" (only a reaction), "full" (anything else, also "I already
    told you")."""
    if misheard_note(text) or is_cut_off(text) or hello_check(text) or language_request(text) or didnt_get_it(text):
        return ""
    if says_already_told(text):
        return "full"
    if asks_for_info(text):
        return "asks"
    return "yes" if is_backchannel(text) else "full"

def call_plan(before: list[dict[str, Any]], text: str, cfg: dict[str, Any], notes: call_memory.Memory = call_memory.EMPTY,
              reads: dict[tuple[str, str], OrderRead] | None = None) -> call_memory.Plan:
    """What this call has settled and what she asks next, for the customer's line `text` (`before`: all before it)."""
    order = order_so_far(before, text, skip=lambda said: bool(misheard_note(said)), reads=reads)
    theirs = [str(m.get("content") or "") for m in before if m.get("role") == "user"] + [text]
    hers = [str(m.get("content") or "") for m in before if m.get("role") == "assistant"]
    suggested = (not any(order.types & types_named(said) for said in theirs)
                 and any(order.types <= suggested_types(said) for said in hers))
    pieces = None
    if order.pieces:
        low, high = order.pieces
        pieces = f"{low:,}" if low == high else f"{low:,} to {high:,}"
    first, skip = (), frozenset()
    if get_settings().next_question_v1:
        first = call_memory.DECIDING_FIRST
        if below_smallest_order(order.pieces, order.types, order.unclear is not None, cfg):
            skip = call_memory.DETAIL_TOPICS
    return call_memory.plan(
        cfg, before, text, notes, kind=answer_kind, pieces=pieces, types=order.types, suggested=suggested,
        refused=types_refused(text), repeat=bool(hello_check(text)) or didnt_get_it(text),
        check_pieces=order.unclear is not None, kit_offered=kit_was_offered(before),
        time_given=any(says_a_time(said) for said in theirs), new_product=new_product(theirs),
        items=their_products(theirs, notes), first=first, skip=skip,
        **(dict(zip(("gone", "gone_now"), earlier_calls.taken_back(theirs, notes.earlier))) if notes.earlier else {}))


def below_smallest_order(pieces: tuple[int, int] | None, types: frozenset[str], unclear: bool,
                         cfg: dict[str, Any]) -> bool:
    """NEXT_QUESTION_V1: their whole order, even at its highest, is below the smallest order the knowledge base says we
    make, so no more detail is worth asking. Never when the number is in doubt, when the knowledge base states no MOQ
    the usual way, or for a pouch type with its own minimum (our expert decides those: lead_engine.quantity_check).
    The whole order is compared (not per design): if all of it is below the smallest order, every design is too."""
    rule = moq_rule(cfg)
    if not pieces or unclear or rule is None:
        return False
    special = special_types(cfg)
    if special and types & special[0]:
        return False
    return pieces[1] < rule[0]

def their_products(theirs: list[str], notes: call_memory.Memory = call_memory.EMPTY) -> tuple[str, ...]:
    """The separate products they named: from the notes, else from their newest plain list of them ("chilli and
    turmeric", not "आप chips और namkeen के लिए बनाते हो?"). None once they say that there are many more."""
    for line in range(len(theirs), 0, -1):
        said = theirs[line - 1]
        if says_more_products(said):
            return ()
        if notes.items and line <= notes.items_line:
            return notes.items
        if not notes.items and (found := products_said(said)) and not asks_what_we_make(said):
            return found
    return ()

def all_of_it(text: str, before: list[dict[str, Any]], notes: call_memory.Memory, cfg: dict[str, Any],
              english: bool) -> str | None:
    """The note for a message that tells two new things or more: she shows that she took in all of it."""
    if call_memory.best_kind(text, answer_kind) != "full":
        return None
    earlier = [str(m.get("content") or "") for m in before if m.get("role") == "user"]
    line = len(earlier) + 1
    here = notes.items if notes.items_line == line else () if asks_what_we_make(text) else products_said(text)
    if len(here) > 1 and any(set(here) == set(products_said(said)) for said in earlier):
        here = ()  # the same products again
    if len(call_memory.new_in(text, earlier, notes, here)) < 2 and len(here) < 2:
        return None
    return understood_note(call_memory.shown_now(line, notes, cfg), here, english)

def read_first(before: list[dict[str, Any]], text: str, cfg: dict[str, Any], notes: call_memory.Memory,
               reads: dict[tuple[str, str], OrderRead] | None = None) -> bool:
    """A message that may tell several things, while one of her questions is still open: it is read before she answers
    (line_reader)."""
    how = call_memory.best_kind(text, answer_kind)
    if not worth_reading(text, kind=how, product_open="product" not in notes.topics):
        return False
    return ((says_already_told(text) or call_plan(before, text, cfg, notes, reads).next is not None)
            and drug_refused(before, text, cfg, notes) is None)

def nothing_to_ask(plan: call_memory.Plan) -> call_memory.Plan:
    """The plan for a customer she asks none of her questions."""
    return plan._replace(settled={**dict.fromkeys(call_memory.TOPICS, ""), **plan.settled}, capped={}, next=None, later=())

def drug_refused(before: list[dict[str, Any]], text: str, cfg: dict[str, Any],
                 notes: call_memory.Memory = call_memory.EMPTY) -> Drug | None:
    """The illegal drug this customer wants packaging for (refused.py); None for everybody else."""
    if not rule_on(cfg):
        return None
    product = notes.topics.get("product")
    return refused_drug([*(str(m.get("content") or "") for m in before if m.get("role") == "user"), text],
                        *((product.value, product.line) if product else ()))

class Pressed(NamedTuple):
    """What to do with a line of a customer who keeps asking for what only our expert can give (pressing.py)."""
    step: str = ""                       # "closing", "short" or "goodbye": our own line; "" = her usual reply
    answer: bool = False                 # ... which comes after the AI's answer to what else their line says
    rest: str = ""                       # that part of their line
    quiet: bool = False                  # after the closing message: none of her questions
    again: frozenset[str] = frozenset()  # what this line asks for at least the third time

    @property
    def alone(self) -> bool:
        """Our own line is the whole reply: the AI isn't asked."""
        return bool(self.step) and not self.answer

Meant = dict[tuple[str, str], str]  # (their line, what she had said before it) -> what they want (line_reader.WANTS)

def wants_now(before: list[dict[str, Any]], text: str, meant: Meant | None) -> str:
    """What they want of the call with this line, as the AI read it; "" when it wasn't read or they just talk on."""
    last = next((str(m.get("content") or "") for m in reversed(before) if m.get("role") == "assistant"), "")
    wants = (meant or {}).get((text, last), "")
    return "" if wants == "no_calls" and no_calls_if(text) else wants  # ("... तो call मत करना": their worry comes first)

def told_already(before: list[dict[str, Any]], text: str, meant: Meant | None) -> bool:
    """"I already told you", in words the rules know or as the AI read it. That they want to stop, as the AI read it,
    always comes first: then she mustn't go on with her questions."""
    wants = wants_now(before, text, meant)
    return wants == "told" or (wants not in ("later", "no", "no_calls") and says_already_told(text))

def later_lines(meant: Meant | None) -> frozenset[tuple[str, str]]:
    return frozenset(line for line, wants in (meant or {}).items() if wants == "later")

def pressed(before: list[dict[str, Any]], text: str, notes: call_memory.Memory = call_memory.EMPTY, *,
            no_calls: bool = False, reads: pressing.Reads | None = None, meant: Meant | None = None) -> Pressed:
    """What the customer's line `text` gets (`before`: everything before it; reads: the lines the AI has read,
    _check_asks; meant: what it read that they want). Her usual reply goes on for words nobody could make out, a line
    check, the language, somebody who wants to stop, may be turning us down, can't talk now, wants to speak, wants a person or a call, or doesn't want calls, and
    for a product we refuse."""
    p = pressing.look(before, text, reads or {})
    if not p.again:
        return Pressed(quiet=p.quiet)
    if (no_calls or asked_no_calls(text) or misheard_note(text) or is_cut_off(text) or hello_check(text)
            or language_request(text) or wants_to_end_call(text) or says_bye(text) or turns_us_down(text) or maybe_no(text)
            or wrong_number(text) or not_now(before, text, later_lines(meant))
            or wants_now(before, text, meant) in ("no", "no_calls") or wants_to_speak(text) or asks_to_delete(text)
            or wants_our_expert(text) or asks_for_a_call(text) or _refused_product(before, text)):
        return Pressed(quiet=p.quiet)
    earlier = [str(m.get("content") or "") for m in before if m.get("role") == "user"]
    rest = pressing.rest_of(text, p.again, p.asks - pressing.asked_for(text))
    facts = call_memory.new_in(text, earlier, notes, ())
    # (what a new quantity or type means is for the order rules and the AI)
    answer = (p.asks != p.again or bool(facts & {"pieces", "type"})
              or (bool(rest) and asks_for_info(rest) and not says_already_told(rest)))
    step = pressing.step(p, new=answer or bool(facts) or pressing.says_more(text, earlier))
    if step in ("short", "goodbye"):
        return Pressed(step, quiet=True, again=p.again)
    if step:
        return Pressed(step, answer, rest if answer else "", True, p.again)
    return Pressed("", True, rest, p.quiet, p.again)  # (after the closing message, with something new)

_CAN_YOU_HEAR = re.compile(r"आवाज़?|सुनाई|\bhear\b", re.IGNORECASE)

def refusal_reply(before: list[dict[str, Any]], text: str, drug: Drug | None, ending: Ending, english: bool) -> str | None:
    """Her whole answer to a customer whose product is an illegal drug: our own line, without the AI. None for everybody
    else, and for what the AI answers: the end of the call (not "call me later": there is no call back), words nobody
    could make out, a line check, the language, a question about us."""
    if drug is None or (ending.ok and ending.why not in ("they are busy", "the call back is settled")):
        return None
    hers = [str(m.get("content") or "") for m in before if m.get("role") == "assistant"]
    if names_drug(text) is None:
        if (misheard_note(text) or is_cut_off(text) or hello_check(text) or _CAN_YOU_HEAR.search(text)
                or language_request(text) or wants_to_speak(text) or asks_to_delete(text) or asked_no_calls(text)
                or asks_about_us(text)):
            return None
        if only_agrees(text) or is_backchannel(text) or nothing_more(text):
            return just_heard(text, hers[-1] if hers else "", english)
    return refusal(drug, hers, english)

def off_topic_reply(before: list[dict[str, Any]], text: str, english: bool, company: str) -> str | None:
    """Her whole answer to a line that asks her for a joke, food or money (off_topic.py): our own line, without the AI,
    so a joke can't be told. None for every other line."""
    if asks_off_topic(text) is None:
        return None
    hers = [str(m.get("content") or "") for m in before if m.get("role") == "assistant"]
    return off_topic_line(hers, english, company)
