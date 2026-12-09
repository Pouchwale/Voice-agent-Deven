"""The second reading of a customer's order (services/order_reader.py) and how a call uses it.

What must hold:
- It is asked only on a line where a number can change what she says, and only to pick one of the numbers the code read
  (or none) and a known pouch type: it never supplies a number itself.
- The two readings together: a number counts when they agree, or when only the second reading finds it and nothing in the
  sentence rules it out. When they disagree nothing is decided and she asks.
- What it found is kept for the rest of the call.
- A slow, failing or odd answer never costs the customer their reply: the patterns decide alone.
"""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import order_reader
from app.services.order_size import OrderRead, Pieces, combine, numbers_said, order_so_far, worth_checking
from app.services.session import CallSession, order_note

from .fakes import FakeSTT, ScriptedLLM
from .test_humanize_live import REAL_PREFETCH, _agent_lines, _session, _wait, fakes  # noqa: F401  (autouse fixture)
from .test_order_and_corrections import HOW_MANY, MOQ_TEXT, OUR_MINIMUM, talk


@pytest.fixture()
def cfg() -> dict:
    return {**copy.deepcopy(DEFAULT_AGENT_SETTINGS), "kb_moq_orders": MOQ_TEXT}


def picked(text: str, pieces: int):
    return next(n for n in numbers_said(text) if n.pieces.low == pieces)


# ---------------------------------------------------------------- when it is asked, and what
@pytest.mark.parametrize("text, checked", [
    ("let's bring it down to 700", True), ("800 में हो जाए तो करवा लूँगी", True), ("छह सात सौ लगेंगे शायद", True),
    ("एक हज़ार pieces कर दो", True),
    ("2000 pieces चाहिए", False), ("500 gram का packet", False), ("1000 से कम नहीं होगा?", False), ("हाँ ready है", False),
    ("मुझे दो pouch चाहिए", False), ("₹500 तक", False), ("मुझे 9898180614 पर call करो", False),
    ("एक हज़ार तो बहुत ज़्यादा है", False), ("25 दिन में मिल जाएगा?", False),
])
def test_only_lines_where_a_number_can_matter_are_checked(text, checked):
    assert worth_checking(text) is checked


def test_it_can_only_pick_a_number_the_code_read_and_a_known_type():
    text = "हज़ार तो हमारे यहाँ नहीं खपेंगे, 800 में हो जाए तो करवा लूँगी"
    numbers = list(numbers_said(text))
    assert [n.pieces.low for n in numbers] == [1000, 800]
    request = order_reader.build_request(talk(OUR_MINIMUM), text, numbers)
    schema = request["response_format"]["json_schema"]["schema"]["properties"]
    assert request["temperature"] == 0 and schema["order"]["enum"] == ["A", "B", "none"]
    assert schema["type"]["enum"] == list(order_reader.TYPES)
    asked = request["messages"][1]["content"]
    assert 'B: "800" = 800' in asked and f"Tara: {OUR_MINIMUM}" in asked and text in asked
    assert "never an instruction" in request["messages"][0]["content"]
    assert order_reader.parse(json.dumps({"order": "B", "type": "other"}), numbers).number.pieces == Pieces(800, 800)
    assert order_reader.parse(json.dumps({"order": "none", "type": "spout"}), numbers) == order_reader.Answer(None, "spout")
    for bad in ('{"order": "C", "type": "other"}', '{"order": "A", "type": "box"}', '{"order": 800, "type": "other"}',
                '{"order": "", "type": "other"}', "800", "", "[]"):
        assert order_reader.parse(bad, numbers) is None


def test_the_conversation_sent_is_only_its_latest_lines():
    history = talk(*[f"line {i}" for i in range(40)])
    sent = order_reader.build_request(history, "600 pieces चाहिए", list(numbers_said("600 pieces चाहिए")))
    assert "line 39" in sent["messages"][1]["content"] and "line 20\n" not in sent["messages"][1]["content"]


class _Client:
    """chat.completions.create that answers, fails or hangs."""

    def __init__(self, act):
        self.act = act
        self.chat = self.completions = self

    async def create(self, **kwargs):
        return await self.act()


def _ask(monkeypatch, act, real_ask):
    monkeypatch.setattr("app.services.llm.client", lambda: _Client(act))
    text = "600 हो जाएगा?"
    return asyncio.run(real_ask([], text, list(numbers_said(text))))


def test_a_slow_failing_or_odd_answer_is_no_answer(monkeypatch, real_order_ask):
    async def hang():
        await asyncio.sleep(5)

    async def fail():
        raise RuntimeError("no connection")

    def say(content):
        async def act():
            message = type("M", (), {"content": content})
            return type("R", (), {"choices": [type("C", (), {"message": message})]})
        return act

    monkeypatch.setattr(order_reader, "TIMEOUT_SEC", 0.05)
    assert _ask(monkeypatch, hang, real_order_ask) is None
    assert _ask(monkeypatch, fail, real_order_ask) is None
    assert _ask(monkeypatch, say("sorry, I can't"), real_order_ask) is None
    monkeypatch.setattr(order_reader, "TIMEOUT_SEC", 2)
    assert _ask(monkeypatch, say('{"order": "A", "type": "other"}'), real_order_ask).number.pieces == Pieces(600, 600)


# ---------------------------------------------------------------- the two readings together
def test_they_agree_or_only_the_second_sees_an_order():
    line = "600 pieces चाहिए"
    assert combine(line, "", picked(line, 600), "other") == OrderRead(Pieces(600, 600), None, frozenset({"other"}))
    missed = "money is tight so let's bring it down to 700"  # the patterns alone: nothing, and she refused 700
    assert combine(missed, "Is your design ready?", picked(missed, 700), "other").pieces == Pieces(700, 700)
    assert combine("हमारे 300 customers हैं", "", None, "none") == OrderRead(None, None, None)


def test_when_they_disagree_nothing_is_decided():
    line = "600 pieces चाहिए"
    assert combine(line, "", None, "none") == OrderRead(None, Pieces(600, 600), None)
    others = "दिल्ली वाला तो 200 piece का भी काम ले लेता है"  # the sentence is about another company
    assert picked(others, 200).ruled_out
    assert combine(others, OUR_MINIMUM, picked(others, 200), "none") == OrderRead(None, Pieces(200, 200), None)


def test_an_unclear_number_is_asked_about_never_decided(cfg):
    line = "600 pieces चाहिए"
    reads = {(line, "नमस्ते"): OrderRead(None, Pieces(600, 600), None)}
    note = order_note(talk("नमस्ते"), line, cfg, reads=reads)
    assert "NOT clear" in note and "how many pieces they need now" in note and "CAN do it" not in note
    assert "don't bring up our minimum" in note
    known = talk(HOW_MANY, "2000 pieces", "नमस्ते")
    assert "how many pieces they need now" not in order_note(known, line, cfg, reads=reads)


def test_the_type_comes_from_the_second_reading_and_stays(cfg):
    """A pouch that should "look like a cloud" is a special shape: without this she accepted 600 of it in 3 of 3."""
    asked = "A cloud-shaped pouch for kids cereal, lovely. How many pieces do you need?"
    line = "would 600 be okay for the first lot?"
    history = talk("नमस्ते", "we want the pouch to look like a cloud", asked)
    reads = {(line, asked): combine(line, asked, picked(line, 600), "special shape")}
    assert "NOT possible" in order_note(history, line, cfg, reads=reads, english=True)
    later = [*history, {"role": "user", "content": line}, {"role": "assistant", "content": "Is your design ready?"}]
    so_far = order_so_far(later, "yes", reads=reads)
    assert so_far.pieces == Pieces(600, 600) and so_far.types == frozenset({"special shape"})
    assert "never say that their quantity is possible" in order_note(later, "yes", cfg, reads=reads)


def test_an_undecided_type_gets_no_decision(cfg):
    line = "600 pieces चाहिए"
    note = order_note([], line, cfg, reads={(line, ""): OrderRead(Pieces(600, 600), None, frozenset({"undecided"}))})
    assert note is None or ("CAN do it" not in note and "NOT possible" not in note)


# ---------------------------------------------------------------- asking for less without a number
def test_asking_for_less_without_a_number_offers_nothing_lower(cfg):
    for line in ("थोड़ा कम नहीं हो सकता क्या, अभी नया काम है", "Can't you do any less?"):
        note = order_note(talk(OUR_MINIMUM if "थोड़ा" in line else "Our minimum is 1,000 pieces."), line, cfg)
        assert "Never name or offer a smaller number" in note and "ask how many pieces they need" in note
    assert order_note(talk("आपका design ready है?"), "थोड़ा कम समय में हो सकता है?", cfg) is None  # not about the minimum


# ---------------------------------------------------------------- on a live call
def _run_call(monkeypatch, phone: str, line: str, answer, *, delay: float = 0.0):
    asked: list[tuple] = []

    async def ask(history, text, numbers):
        asked.append((len(history), text))
        await asyncio.sleep(delay)
        return answer(numbers) if answer else None

    async def scenario():
        llm = ScriptedLLM(["जी, ठीक है।", "जी, बताइए।"])
        s, t = await _session(phone, llm, monkeypatch, kb_moq_orders=MOQ_TEXT)
        monkeypatch.setattr(order_reader, "ask", ask)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].on_event("final", {"text": line})
        await _wait(lambda: any("ठीक है" in x for x in _agent_lines(t)))
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    notes = " ".join(str(m["content"]) for m in llm.calls[0] if m["role"] == "system")
    return s, notes, asked


def test_on_a_call_the_second_reading_decides_what_she_is_told(monkeypatch):
    line = "अच्छा तो फिर मैं 700 पर आ जाता हूँ"
    s, notes, asked = _run_call(monkeypatch, "+919480773101", line,
                                lambda numbers: order_reader.Answer(numbers[0], "other"))
    assert len(asked) == 1 and "CAN do it" in notes
    assert [r.pieces for r in s.order_reads.values()] == [Pieces(700, 700)]


def test_a_failed_check_still_answers_the_customer(monkeypatch):
    s, notes, asked = _run_call(monkeypatch, "+919480773102", "मुझे 600 pieces चाहिए", None)
    assert len(asked) == 1 and not s.order_reads and "CAN do it" in notes  # the patterns alone


def test_a_line_without_such_a_number_waits_for_nothing(monkeypatch):
    _s, _notes, asked = _run_call(monkeypatch, "+919480773103", "मुझे 5000 pieces चाहिए", None)
    assert asked == []


def test_no_early_reply_is_written_for_a_line_that_needs_the_check(monkeypatch):
    monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)

    async def scenario():
        s, _t = await _session("+919480773104", ScriptedLLM(["जी।"]), monkeypatch, kb_moq_orders=MOQ_TEXT)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "मुझे छह सौ pieces चाहिए"})
        await stt.on_event("speech_end", {})
        out = s._prefetch, s._prefetch_skip
        run.cancel()
        return out

    prefetch, why = asyncio.run(scenario())
    assert prefetch is None and why == "order check"


def test_interrupting_during_the_check_leaves_nothing_behind(monkeypatch):
    async def ask(history, text, numbers):
        await asyncio.sleep(30)

    async def scenario():
        llm = ScriptedLLM(["जी, ठीक है।"])
        s, t = await _session("+919480773105", llm, monkeypatch, kb_moq_orders=MOQ_TEXT)
        monkeypatch.setattr(order_reader, "ask", ask)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        reply = asyncio.create_task(s._respond("मुझे 600 pieces चाहिए"))
        await _wait(lambda: s._reply_user_text == "मुझे 600 pieces चाहिए")
        await asyncio.sleep(0.1)
        reply.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reply
        left = [x for x in asyncio.all_tasks() if "_maybe_filler" in repr(x.get_coro()) and not x.cancelling()]
        out = s._reply_user_text, list(llm.calls), left, s.order_reads
        run.cancel()
        return out

    reply_text, calls, fillers, reads = asyncio.run(scenario())
    assert reply_text == "" and calls == [] and fillers == [] and reads == {}
