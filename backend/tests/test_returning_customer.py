"""Remember earlier calls: the six situations a returning customer brings (the plan of 7 Dec 2026), decided by code.

"Remember earlier calls" (Settings, caller_memory) is OFF for testing since 21 Nov and must be ON before real
customers. With it on, a call starts with what earlier calls learnt: a text for her prompt (memory.caller_memory) and
the facts of the saved call states (roadmap D2), which settle her questions. These tests fix what the code itself must
decide in each situation; how well she words her reply is the AI's part and needs real calls.

Found while writing them (failed before the fix):
- they take back what the earlier call settled ("standup pouch नहीं चाहिए इस बार", "namkeen नहीं, इस बार मसाले के
  लिए") and her notes still said "from an earlier call: ..., settled, never ask for it again";
- nothing told her that an earlier call's fact gives way to what they say now.
"""
from __future__ import annotations

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import endings, pressing
from app.services.call_memory import EMPTY, Earlier, Known, memory_note
from app.services.memory import Remembered, caller_memory
from app.services.session import answer_kind, call_plan, says_already_told

from .test_conversation_memory import NOW, PAST, _call, _lead
from .test_single_owner import _fact, _with_state

CFG = dict(DEFAULT_AGENT_SETTINGS)
EARLIER = (Earlier("product", "namkeen", "c1", 2), Earlier("company", "Shree Foods", "c1", 3),
           Earlier("type", "standup pouch", "c1", 4), Earlier("pieces", "5,000", "c1", 5),
           Earlier("size", "250 gram", "c1", 6), Earlier("design", "ready", "c1", 7),
           Earlier("date", "next week", "c1", 8))
NOTES = EMPTY._replace(earlier=EARLIER)
HELLO = [{"role": "assistant", "content": "नमस्ते जी, Pouch Wale से Heer बोल रही हूँ, बताइए?"}]


def _plan(text: str, before=None, notes=NOTES):
    return call_plan(HELLO if before is None else before, text, CFG, notes)


def _open(plan) -> list[str]:
    return [k for k in (plan.next, *plan.later) if k]


def _after(line: str, reply: str = "ठीक है जी।") -> list[dict]:
    return [*HELLO, {"role": "user", "content": line}, {"role": "assistant", "content": reply}]


# ---------------------------------------------------------------- 1. the same requirement again
def test_1_the_same_requirement_again_is_not_asked_again():
    plan = _plan("हाँ जी, वही namkeen वाले pouches के लिए call किया था")
    for topic in ("product", "company", "type", "pieces", "size", "design"):
        assert topic in plan.settled and topic not in _open(plan), topic
    assert "date" not in plan.settled and "date" in _open(plan)  # "next week" was said on another day: asked again
    note = memory_note(plan, CFG, english=False)
    assert "from an earlier call: namkeen" in note and "Shree" not in note  # their company's name is never in her notes


# ---------------------------------------------------------------- 2. they change the quantity
def test_2_a_new_quantity_replaces_the_earlier_one():
    assert _plan("इस बार 10,000 pieces चाहिए").settled["pieces"] == "10,000"
    assert _plan("पिछली बार 5000 बोला था, अब 8000 चाहिए").settled["pieces"] == "8,000"
    for text in ("quantity बढ़ानी है", "quantity कम करके 2000 कर दो"):  # they want it changed: the old number is not "settled"
        assert "earlier" not in _plan(text).settled.get("pieces", "")


def test_2_the_next_call_starts_from_the_newest_number():
    lead = _lead("+919826210011")
    old, new = _call(lead, PAST, words=20), _call(lead, NOW, words=15)
    _with_state(old, [_fact("pieces", "5,000", line=5), _fact("product", "namkeen")])
    _with_state(new, [_fact("pieces", "10,000", line=2)])
    facts = {e.topic: e.value for e in caller_memory(lead, None, now=NOW).earlier}
    assert facts == {"pieces": "10,000", "product": "namkeen"}


# ---------------------------------------------------------------- 3. they change the pouch type
def test_3_a_new_pouch_type_replaces_the_earlier_one():
    assert _plan("इस बार zipper pouch चाहिए").settled["type"] == "zipper"
    assert "type" not in _plan("pouch type change करना है").settled


def test_3_a_type_they_turn_down_is_no_longer_settled():
    line = "standup pouch नहीं चाहिए इस बार"
    refused = _plan(line)
    assert "type" not in refused.settled          # failed before the fix: "from an earlier call: standup pouch"
    assert "type" not in _open(refused)           # they are talking about it: no type question in the same breath
    assert refused.settled["product"] == "from an earlier call: namkeen"  # everything else stays
    later = _plan("हाँ", before=_after(line))
    assert "type" not in later.settled and "type" in _open(later)  # still open: now she may ask which one


# ---------------------------------------------------------------- 4. "the last quotation was too expensive"
def test_4_a_complaint_about_the_earlier_quote_is_taken_as_what_it_is():
    for text in ("पिछली बार का quotation बहुत महंगा था", "आपका rate बहुत ज़्यादा था पिछली बार"):
        assert answer_kind(text) == "full"             # a statement, not a question
        assert not says_already_told(text)             # not "I already told you"
        assert not pressing.asked_for(text)            # not one more ask for the rate (that count ends in a closing message)
        assert not endings.wants_to_end_call(text)
        assert _plan(text).settled["product"] == "from an earlier call: namkeen"  # nothing is forgotten over it


def test_4_what_the_earlier_call_ended_with_reaches_her_prompt():
    lead = _lead("+919826210012")
    _call(lead, PAST, words=40, duration=200.0, summary="They asked for a quote for 5,000 standup pouches for namkeen.",
          next_action="Send the quotation on WhatsApp.", objections=["Price felt high compared with their supplier."],
          metrics={"promised_to_customer": "A quotation by tomorrow."})
    text = str(caller_memory(lead, None, now=NOW))
    assert "Our team planned: Send the quotation on WhatsApp." in text
    assert "We promised them: A quotation by tomorrow." in text
    assert "Concerns they raised before" in text and "Price felt high" in text


# ---------------------------------------------------------------- 5. they contradict the earlier call
def test_5_what_they_say_now_wins_over_the_earlier_call():
    assert "earlier" not in _plan("अब हम chips बेचते हैं").settled["product"]
    assert "earlier" not in _plan("design अभी ready नहीं है").settled["design"]
    assert "earlier" not in _plan("size अब 500 gram चाहिए").settled["size"]


def test_5_an_earlier_fact_they_take_back_is_no_longer_settled():
    line = "namkeen नहीं, इस बार मसाले के लिए"
    took_back = _plan(line)
    assert "product" not in took_back.settled      # failed before the fix: "from an earlier call: namkeen"
    assert "product" not in _open(took_back)       # they have just told her: no product question in this reply
    assert took_back.settled["type"] == "from an earlier call: standup pouch"  # only what they took back
    # the earlier product stays gone on later turns, and this call's own notes take its place once they have it
    assert "product" not in _plan("हाँ", before=_after(line)).settled
    noted = NOTES._replace(topics={"product": Known("told", "मसाले", 1)}, upto=1)
    assert _plan("हाँ", before=_after(line), notes=noted).settled["product"] == "मसाले"


def test_5_a_no_about_something_else_takes_nothing_back():
    for text in ("namkeen का rate नहीं बताया आपने", "नहीं, namkeen ही चाहिए", "नहीं namkeen ही चाहिए",
                 "namkeen के साथ chips भी चाहिए", "नहीं नहीं, सब वही है",
                 "पिछली बार जो आपने namkeen नहीं भेजा था उसका क्या हुआ बताइए"):  # (a long sentence proves nothing)
        assert _plan(text).settled["product"] == "from an earlier call: namkeen", text


def test_5_her_notes_say_that_what_they_say_now_wins():
    note = memory_note(_plan("हाँ जी बोलिए"), CFG, english=False)
    assert "what they say now" in note and "earlier call" in note
    ask = [{"role": "assistant", "content": "आप किस product के लिए packaging ढूंढ रहे हैं?"}]
    first_call = memory_note(call_plan(ask, "chips के लिए 2000 pieces चाहिए", CFG), CFG, english=False)
    assert first_call and "what they say now" not in first_call  # only when an earlier call's fact is shown


# ---------------------------------------------------------------- 6. another customer, another number
def test_6_another_customer_gets_nothing_of_this_one():
    a, b = _lead("+919826210001", name="Customer A"), _lead("+919826210002", name="Customer B")
    call_a = _call(a, PAST, words=40, summary="Wants namkeen pouches.", next_action="Send the quotation.")
    _with_state(call_a, [_fact("product", "namkeen"), _fact("pieces", "5,000", line=5)])
    mem_a = caller_memory(a, None, now=NOW)
    assert isinstance(mem_a, Remembered) and {e.topic for e in mem_a.earlier} == {"product", "pieces"}
    assert caller_memory(b, None, now=NOW) == ""          # no history of their own: nothing at all
    _call(b, PAST, words=12, summary="Asked about delivery time.")
    mem_b = caller_memory(b, None, now=NOW)
    assert mem_b and "namkeen" not in mem_b and "quotation" not in mem_b and not getattr(mem_b, "earlier", ())


def test_6_an_unknown_number_gets_only_its_own_calls_and_a_hidden_one_nothing():
    _call(None, PAST, direction="inbound", words=9, from_number="+919826210003", summary="Asked the MOQ.")
    own = caller_memory(None, None, from_number="+919826210003", direction="inbound", now=NOW)
    assert "Asked the MOQ." in own
    assert caller_memory(None, None, from_number="+919826210004", direction="inbound", now=NOW) == ""
    _call(None, PAST, direction="inbound", words=9, from_number="anonymous", summary="A stranger's call.")
    _call(None, PAST, direction="inbound", words=9, from_number="1234", summary="Another stranger's call.")
    for hidden in ("anonymous", "1234", "", None):  # no real number: such calls are never joined to each other
        assert caller_memory(None, None, from_number=hidden, direction="inbound", now=NOW) == ""
