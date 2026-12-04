"""Roadmap C (4 Dec 2026): one AI reading per customer message, checked by code, in shadow first.

Before: about 424 word patterns understood the customer, and the AI readers saw 16-25% of their lines. The reading is a
fixed schema (intents, questions, facts with proof, the message it corrects, what they want, "I can't hear you"), and code
drops everything the message itself doesn't prove. The AI is a fake here: nothing reaches a provider.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import message_reading as mr

from .test_line_dispositions import fakes  # noqa: F401  (an autouse fixture: fake speech, voice and AI)

CFG = dict(DEFAULT_AGENT_SETTINGS)
HIST = [{"role": "assistant", "content": "आपका product क्या है?"}, {"role": "user", "content": "spices"},
        {"role": "assistant", "content": "जी, spices के लिए pouch बनते हैं।"}]
TEXT = "नहीं मैं spices के लिए नहीं पूछ रहा, chips के लिए rate क्या होगा? 5000 pieces चाहिए"


def _answer(**over) -> dict:
    data = {"intents": ["correction", "ask", "tell"],
            "questions": [{"quote": "chips के लिए rate क्या होगा", "topic": "rate", "kind": "expert"}],
            "facts": [{"topic": "product", "value": "chips", "proof": "chips के लिए"}],
            "corrects": 1, "wants": "talk", "wants_words": "", "cant_hear": False, "cant_hear_words": ""}
    data.update(over)
    return data


def test_code_keeps_only_what_the_message_proves():
    r = mr.check(_answer(
        questions=[{"quote": "chips के लिए rate क्या होगा", "topic": "rate", "kind": "expert"},
                   {"quote": "delivery कब होगी", "topic": "date", "kind": "expert"}],  # never said
        facts=[{"topic": "product", "value": "chips", "proof": "chips के लिए"},
               {"topic": "pieces", "value": "5000", "proof": "5000 pieces चाहिए"},  # numbers stay with code
               {"topic": "company", "value": "Lays", "proof": "Lays company"}],      # not in the message
        cant_hear=True, cant_hear_words="आवाज़ कट रही"), HIST, TEXT, CFG, earlier=[1])
    assert [q.topic for q in r.questions] == ["rate"] and r.asks
    assert [(f.topic, f.value) for f in r.facts] == [("product", "chips")]
    assert r.corrects == 1 and not r.cant_hear
    assert {d.split(":")[0] for d in r.dropped} == {"question not in the message", "number topic left to code",
                                                    "fact not proved", "cant_hear without their words"}


def test_a_correction_must_name_an_earlier_message_and_wants_need_their_words():
    assert mr.check(_answer(corrects=7), HIST, TEXT, CFG, earlier=[1]).corrects is None  # no such message
    assert mr.check(_answer(intents=["ask"]), HIST, TEXT, CFG, earlier=[1]).corrects is None  # not a correction
    r = mr.check(_answer(wants="no_calls", wants_words="call मत करना"), HIST, TEXT, CFG, earlier=[1])
    assert r.wants == "talk"  # their words don't say it
    said = "अब call मत करना मुझे"
    r = mr.check(_answer(intents=["tell"], questions=[], facts=[], corrects=None, wants="no_calls",
                         wants_words="call मत करना"), HIST, said, CFG)
    assert (r.wants, r.wants_words) == ("no_calls", "call मत करना")
    hear = "हेलो आपकी आवाज़ कट रही है"
    r = mr.check(_answer(intents=["line_check"], questions=[], facts=[], corrects=None, cant_hear=True,
                         cant_hear_words="आवाज़ कट रही है"), HIST, hear, CFG)
    assert r.cant_hear and "line_check" in r.intents
    sells = "हम chips बेचते हैं और गांजा भी"
    r = mr.check(_answer(intents=["tell"], questions=[], corrects=None, facts=[
        {"topic": "product", "value": "chips", "proof": "potato chips brand"}]), HIST, sells, CFG)
    assert r.facts == ()  # the proving words aren't in the message
    r = mr.check(_answer(intents=["tell"], questions=[], corrects=None, facts=[
        {"topic": "product", "value": "गांजा", "proof": "गांजा भी"}]), HIST, sells, CFG)
    assert r.facts == ()  # a product we refuse is never taken as theirs


def test_an_unusable_answer_is_none():
    assert mr.check([], HIST, TEXT, CFG) is None
    assert mr.check(_answer(intents=[]), HIST, TEXT, CFG) is None
    assert mr.check(_answer(intents=["shout"]), HIST, TEXT, CFG) is None


def test_the_request_numbers_their_messages_and_has_no_number_topics():
    req = mr.build_request(HIST, TEXT, CFG, numbers=[1])
    user = req["messages"][1]["content"]
    assert "Customer [1]: spices" in user and user.endswith(f"Customer (the NEWEST message): {TEXT}")
    schema = req["response_format"]["json_schema"]["schema"]
    topics = schema["properties"]["facts"]["items"]["properties"]["topic"]["enum"]
    assert not set(topics) & mr.NUMBER_TOPICS and "product" in topics


def test_read_fails_safe(monkeypatch):
    from app.services import metering

    async def slow(kind, request, timeout=None, **_):
        raise asyncio.TimeoutError

    async def good(kind, request, timeout=None, **_):
        assert kind == "message_reading"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(_answer())))])

    async def junk(kind, request, timeout=None, **_):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))])

    monkeypatch.setattr(metering, "metered", slow)
    assert asyncio.run(mr.read(HIST, TEXT, CFG, earlier=[1])) is None
    monkeypatch.setattr(metering, "metered", junk)
    assert asyncio.run(mr.read(HIST, TEXT, CFG, earlier=[1])) is None
    monkeypatch.setattr(metering, "metered", good)
    assert asyncio.run(mr.read(HIST, TEXT, CFG, earlier=[1])).corrects == 1


def test_the_comparison_names_each_decision_they_disagree_on():
    stated = "अभी decided नहीं है कब चाहिए"  # call 105: a statement the word rules took for a question
    reading = mr.check(_answer(intents=["tell"], questions=[], facts=[], corrects=None), HIST, stated, CFG)
    diff = mr.compare(reading, mr.rules_view(HIST, stated))
    assert set(diff) <= {"asks", "expert"}
    assert mr.compare(reading, {**mr.rules_view(HIST, stated), "asks": False, "expert": []}) == {}


# ---------------------------------------------------------------- on a call, in shadow (MESSAGE_READING)
def _scripted_readings(monkeypatch, answers: dict[str, dict]) -> list[tuple[str, list[int]]]:
    """message_reading.read with a fixed answer per message text (checked by code as usual); records what was read."""
    seen: list[tuple[str, list[int]]] = []

    async def fake_read(history, text, cfg, *, earlier=()):
        seen.append((text, list(earlier)))
        return mr.check(answers.get(text), history, text, cfg, earlier=earlier)

    monkeypatch.setattr(mr, "read", fake_read)
    return seen


def _call_with(monkeypatch, phone: str, said: list[str], answers: dict[str, dict], *, switch: bool):
    from app.config import get_settings

    from .test_line_dispositions import _hang_up, _start
    from .fakes import ScriptedLLM
    from .test_session import _wait

    monkeypatch.setattr(get_settings(), "message_reading", switch)
    seen = _scripted_readings(monkeypatch, answers)

    async def scenario():
        llm = ScriptedLLM(["जी, बताइए।"] * len(said))
        s, run, stt = await _start(phone, llm, monkeypatch)
        for i, line in enumerate(said, 1):
            await stt.say(line)
            await _wait(lambda: len(llm.calls) == i and s._reply_heard and s.state == "listening", timeout=8)
        await _hang_up(s, run)
        return s

    return asyncio.run(scenario()), seen


TELLS = {"intents": ["tell"], "questions": [], "facts": [], "corrects": None, "wants": "talk", "wants_words": "",
         "cant_hear": False, "cant_hear_words": ""}


def test_with_the_switch_off_nothing_is_read(monkeypatch):
    s, seen = _call_with(monkeypatch, "+919826400001", ["अभी decided नहीं है कब चाहिए"], {}, switch=False)
    assert seen == [] and s.owned.readings == {}


def test_each_message_is_read_beside_the_rules_and_kept_with_it(monkeypatch):
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Call, CallStateRecord

    said = ["आपका MOQ कितना है?", "अभी decided नहीं है कब चाहिए"]
    answers = {said[0]: {**TELLS, "intents": ["ask"],
                         "questions": [{"quote": "आपका MOQ कितना है", "topic": "minimum", "kind": "own"}]},
               said[1]: TELLS}  # call 105: a statement, not a question
    s, seen = _call_with(monkeypatch, "+919826400002", said, answers, switch=True)
    assert [t for t, _ in seen] == said and seen[1][1] == [1]  # the earlier message carries its id
    assert set(s.owned.readings) == {1, 2}
    assert s.owned.readings[2]["differs"]["asks"] == {"reading": False, "rules": True}
    with SessionLocal() as db:
        call = db.scalar(select(Call).where(Call.uuid == s.uuid))
        state = db.scalars(select(CallStateRecord).where(CallStateRecord.call_id == call.id)).first().data
        metrics = call.metrics
    by_id = {m["id"]: m for m in state["messages"]}
    assert by_id[2]["reading"]["message"]["reading"]["intents"] == ["tell"]
    assert metrics["message_readings"] == {"read": 2, "unusable": 0, "differs": {"asks": 1}}
    ledger = {q["id"]: q for q in state["ledger"]}
    assert set(ledger) == {1} and ledger[1]["read_by"] == "reading"  # the statement is no question any more


def test_the_ledger_takes_the_correction_the_reading_names():
    from app.services import question_ledger as ql
    from app.services.question_ledger import Reply

    lines = [{"n": 1, "text": "आप packet बना सकते हो?", "what": "answered"},
             {"n": 2, "text": "rate क्या है?", "what": "answered"},
             {"n": 3, "text": "नहीं वो वाला नहीं, मेरा मतलब packet machine से था", "what": "answered"}]
    replies = [Reply(1, (1,), False, "जी, spices के pouch बनते हैं।"), Reply(2, (2,), False, "Rate हमारे expert बताएंगे।"),
               Reply(3, (3,), False, "अच्छा, machine हम नहीं बनाते।")]
    reading = {"reading": {**TELLS, "intents": ["correction", "ask"], "corrects": 1,
                           "questions": [{"quote": "packet machine से था", "topic": "what_we_make", "kind": "own"}]}}
    q = {x.id: x for x in ql.build(lines, replies, {3: reading})}
    assert q[1].status == "superseded" and q[3].corrects == 1  # the reading's message, not the newest question
    assert q[2].status == "handed_over" and q[3].read_by == "reading"
    rules_only = {x.id: x for x in ql.build(lines, replies)}
    assert 3 not in rules_only or rules_only[3].corrects != 1  # (the words alone don't say which one)


def test_the_last_messages_reading_is_waited_for_when_the_call_ends(monkeypatch):
    """They hang up right after their last message: its reading, still on its way, is saved with the call."""
    from app.config import get_settings

    from .fakes import ScriptedLLM
    from .test_line_dispositions import _hang_up, _start
    from .test_session import _wait

    monkeypatch.setattr(get_settings(), "message_reading", True)

    async def slow_read(history, text, cfg, *, earlier=()):
        await asyncio.sleep(0.6)
        return mr.check(TELLS, history, text, cfg, earlier=earlier)

    monkeypatch.setattr(mr, "read", slow_read)

    async def scenario():
        llm = ScriptedLLM(["जी, बताइए।"])
        s, run, stt = await _start("+919826400003", llm, monkeypatch)
        await stt.say("अभी decided नहीं है कब चाहिए")
        await _wait(lambda: len(llm.calls) == 1, timeout=8)
        await _hang_up(s, run)  # (the reading takes 0.6 s more)
        return s

    s = asyncio.run(scenario())
    assert s.call_state is not None and list(s.call_state.messages[0].reading["message"]["reading"]["intents"]) == ["tell"]
