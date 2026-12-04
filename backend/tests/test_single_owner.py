"""Roadmap D2 (4 Dec 2026): one owner for what the call knows.

Before: 14+ session attributes and 4 reading dictionaries, Do-Not-Call decided in the call and again after it (only the
analysis marked the lead, so a skipped or failed analysis lost it), and the in-call plan never saw what earlier calls had
learnt. Now call_state.Owner keeps it all (the old attribute names read and write it, and a flag remembers the line that
set it), one decision marks a lead Do-Not-Call, and the facts of earlier calls reach the call notes when "Remember earlier
calls" is on. The phone, the AI and the voice are fakes here.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from sqlalchemy import select

from app.db import SessionLocal
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.models import ActivityLog, Call, CallStateRecord, Lead
from app.services import call_memory, call_state
from app.services.analysis import analyze_call
from app.services.call_manager import manager
from app.services.call_memory import EMPTY, Earlier, memory_note
from app.services.memory import Remembered, caller_memory
from app.services.session import call_plan

from .fakes import ScriptedLLM
from .test_conversation_memory import NOW, PAST, TALK, _call, _fake_analysis, _lead, _session
from .test_line_dispositions import fakes  # noqa: F401  (an autouse fixture: fake speech, voice and AI)
from .test_session import _cfg, _wait

CFG = dict(DEFAULT_AGENT_SETTINGS)
SAID_IT = "मुझे दोबारा call मत करना"


def _lead_row(lead_id: int) -> Lead:
    with SessionLocal() as db:
        return db.get(Lead, lead_id)


def _dnc_entries(lead_id: int) -> list[dict]:
    with SessionLocal() as db:
        return [e.details or {} for e in db.scalars(select(ActivityLog).where(
            ActivityLog.action == "lead.dnc", ActivityLog.target_id == str(lead_id))).all()]


# ---------------------------------------------------------------- the owner
def test_the_old_names_read_and_write_the_one_owner_and_a_flag_remembers_why(monkeypatch):
    async def make():
        s, _ = await _session("+919826200001", _cfg(), ScriptedLLM([]), monkeypatch)
        return s

    s = asyncio.run(make())
    assert s.owned.no_calls is False and s.owned.why == {}  # the starting values set no evidence
    s._reply_lines = [3]
    s.turns = 3
    s._flag("no_calls", True, "words")
    assert s.no_calls is True and s.owned.why["no_calls"] == call_state.Why(3, "words", 3)
    s._reply_lines = [4]
    s.no_calls = True  # the same value again: the line that set it stays
    assert s.owned.why["no_calls"].line == 3
    s.mood = "busy"  # an old name, written by any other code: still the owner's, with its line
    assert s.owned.mood == "busy" and s.owned.why["mood"] == call_state.Why(4, "set", 3)
    s.notes = EMPTY._replace(upto=2)
    s.meant[("हाँ", "")] = "no"
    assert s.owned.notes.upto == 2 and s.owned.meant == {("हाँ", ""): "no"}


# ---------------------------------------------------------------- Do-Not-Call: one decision
def test_dont_call_me_on_the_call_marks_the_lead_when_the_call_ends(monkeypatch):
    """The lead is marked when the call ends, with the line that said it, and an analysis that reads it differently
    doesn't undo it (before: only the analysis marked it, so a skipped or failed one lost it)."""
    _fake_analysis(monkeypatch, {"summary": "Asked us not to call", "interest": "cold", "rating": 2,
                                 "asked_not_to_be_called": False})

    async def scenario():
        llm = ScriptedLLM(["जी, हम custom printed pouches बनाते हैं। आपका product क्या है?", "जी, माफ़ कीजिए।"])
        s, _ = await _session("+919826200002", _cfg(), llm, monkeypatch, direction="outbound", channel="phone")
        s.on_finished = manager.session_finished
        manager.register(s)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        from .fakes import FakeSTT

        stt = FakeSTT.instances[-1]
        for i, said in enumerate(("हाँ जी बताइए", SAID_IT), 1):
            await stt.say(said)
            await _wait(lambda: len(llm.calls) == i and s.state == "listening")
        await s.end("user_hangup")
        await asyncio.wait_for(run, timeout=5)
        await analyze_call(s.uuid)
        return s

    s = asyncio.run(scenario())
    lead_id = s.lead["id"]
    assert _lead_row(lead_id).status == "dnc"
    entries = _dnc_entries(lead_id)
    assert len(entries) == 1 and entries[0]["decided_by"] == "the call" and entries[0]["call_uuid"] == s.uuid
    assert entries[0]["heard"]["line"] == 2 and entries[0]["heard"]["source"] == "words"
    with SessionLocal() as db:
        metrics = db.scalar(select(Call).where(Call.uuid == s.uuid)).metrics
    assert metrics["flags_why"]["no_calls"]["line"] == 2
    assert metrics["analysis_no_calls"] is False and metrics["asked_not_to_be_called"] is True  # one decision


def test_the_analysis_alone_can_mark_it_and_a_persons_undo_stays(monkeypatch):
    """What only the whole call shows still marks the lead; when a person changes it back, analysing the same call
    again leaves their choice alone (one call marks a lead at most once)."""
    _fake_analysis(monkeypatch, {"summary": "Not interested, asked never to call", "interest": "cold", "rating": 1,
                                 "asked_not_to_be_called": True})
    lead_id = _lead("+919826200003")
    uuid = _call(lead_id, PAST, words=8, analysis="pending", turns=TALK)
    asyncio.run(analyze_call(uuid))
    assert _lead_row(lead_id).status == "dnc"
    assert [e["decided_by"] for e in _dnc_entries(lead_id)] == ["the analysis"]
    with SessionLocal() as db:
        db.get(Lead, lead_id).status = "called"  # a person: the lead's edit form
        db.commit()
    asyncio.run(analyze_call(uuid))
    assert _lead_row(lead_id).status == "called" and len(_dnc_entries(lead_id)) == 1


def test_the_decision_and_who_may_take_it():
    assert call_state.wants_no_calls({"no_calls": True}) and call_state.wants_no_calls({}, True)
    assert not call_state.wants_no_calls({"no_calls": False}, False) and not call_state.wants_no_calls(None)
    with SessionLocal() as db:  # a browser rehearsal never changes a lead
        lead = Lead(phone="+919826200004", name="Test")
        db.add(lead)
        db.flush()
        rehearsal = SimpleNamespace(channel="browser", uuid="x", metrics={})
        assert not call_state.mark_do_not_call(db, lead, rehearsal, by="the call") and lead.status != "dnc"
        db.rollback()


# ---------------------------------------------------------------- earlier calls
def _with_state(call_uuid: str, facts: list[dict]) -> None:
    with SessionLocal() as db:
        call_id = db.scalar(select(Call.id).where(Call.uuid == call_uuid))
        db.add(CallStateRecord(call_id=call_id, version="v1", data={"facts": facts}))
        db.commit()


def _fact(topic: str, value: str, status: str = "told", source: str = "call_notes", line: int = 2) -> dict:
    return {"topic": topic, "value": value, "status": status, "line": line, "source": source}


def test_earlier_facts_come_from_the_saved_states_newest_call_first():
    lead_id = _lead("+919826200005")
    old = _call(lead_id, PAST, words=12)
    new = _call(lead_id, NOW, words=9)
    silent = _call(lead_id, NOW, words=0)  # no conversation: never a source
    _with_state(old, [_fact("product", "rice"), _fact("company", "Annapurna Foods", line=4),
                      _fact("pieces", "", status="unsure")])
    _with_state(new, [_fact("product", "basmati rice", line=3), _fact("type", "zipper", source="plan")])
    _with_state(silent, [_fact("size", "1 kg")])
    mem = caller_memory(lead_id, None, now=NOW)
    assert isinstance(mem, Remembered) and mem.startswith("# What we already know")
    assert {e.topic: (e.value, e.call, e.line) for e in mem.earlier} == {
        "product": ("basmati rice", new, 3), "company": ("Annapurna Foods", old, 4)}
    plain = _lead("+919826200006")  # no saved states (every call before D1): the plain text, as before
    _call(plain, PAST, words=5)
    assert type(caller_memory(plain, None, now=NOW)) is str


def test_the_plan_never_asks_what_an_earlier_call_learnt():
    earlier = (Earlier("product", "coffee beans", "c1", 3), Earlier("company", "Brew Brothers", "c1", 4),
               Earlier("date", "next week", "c1", 5), Earlier("pieces", "5,000", "c1", 6))
    notes = EMPTY._replace(earlier=earlier)
    fresh = call_plan([], "हाँ बोलिए", CFG)
    p = call_plan([], "हाँ बोलिए", CFG, notes)
    assert fresh.next == "product"
    assert p.settled["product"] == "from an earlier call: coffee beans" and p.settled["company"] == "told on an earlier call"
    assert "date" not in p.settled  # a day-relative answer may be stale: asked again
    assert p.next not in ("product", "company", "pieces")
    shown = memory_note(p, CFG, english=False) or ""
    assert "from an earlier call: coffee beans" in shown and "Brew" not in shown  # her notes never carry the name
    ask = [{"role": "assistant", "content": "आपका product क्या है?"}]
    answered = call_plan(ask, "अब chips के लिए चाहिए", CFG, notes)  # this call's answer, never the earlier one beside it
    assert "earlier" not in answered.settled.get("product", "") and answered.next != "product"
    assert "pieces" not in call_plan([], "quantity बढ़ानी है", CFG, notes).settled  # they open it again
    drug = EMPTY._replace(earlier=(Earlier("product", "गांजा", "c1", 2),))
    assert "product" not in call_plan([], "हाँ बोलिए", CFG, drug).settled
    merged = call_memory.merge(notes, EMPTY._replace(upto=1))
    assert merged.earlier == earlier  # the call's own readings keep them


def test_with_remember_earlier_calls_off_the_call_starts_fresh(monkeypatch):
    earlier = (Earlier("product", "rice", "c1", 2),)
    mem = Remembered("# What we already know about this customer\nCustomer since 2019.", earlier)

    async def make(remember: bool):
        s, _ = await _session("+91982620000" + ("7" if remember else "8"), _cfg(caller_memory=remember),
                              ScriptedLLM([]), monkeypatch, memory=mem)
        return s

    assert asyncio.run(make(True)).notes.earlier == earlier
    assert asyncio.run(make(False)).notes.earlier == ()


def test_the_state_shows_earlier_facts_and_what_set_each_flag():
    owner = call_state.Owner(EMPTY._replace(earlier=(Earlier("product", "rice", "c1", 2),
                                                     Earlier("date", "Monday", "c1", 3))))
    owner.put("no_calls", True, line=5, turn=5, source="ai_reading")
    plan = call_memory.Plan({"product": "from an earlier call: rice"}, {}, "company", ())
    session = SimpleNamespace(owned=owner, notes=owner.notes, lines=[], _plan=plan, no_calls=True, turns=5)
    state = call_state.project(session)
    facts = {f.topic: (f.status, f.source, f.line) for f in state.facts}
    assert facts == {"product": ("earlier", "earlier_call:c1", 2), "date": ("earlier_dated", "earlier_call:c1", 3)}
    assert state.settled == frozenset({"product"}) and call_state.difference(state) is None
    assert state.why == {"no_calls": {"line": 5, "source": "ai_reading", "turn": 5}}
    assert state.to_dict()["why"]["no_calls"]["source"] == "ai_reading"
