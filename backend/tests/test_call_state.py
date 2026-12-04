"""Roadmap D1 (4 Dec 2026): one typed record of what a call knows, built in shadow.

Nothing owned the call's state: 14+ attributes and 4 reading dictionaries, guard events re-attached to turns by
matching text, and every reading gone when the call ended. The CallState is a read-only projection rebuilt after every
reply and saved when the call ends; every customer line (discarded ones too) is one message with a stable id that the
transcript rows, the guard events and the review all use. It changes nothing a call does. The phone, the AI and the
voice are fakes here.
"""
from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Call, CallStateRecord, TranscriptTurn
from app.services import call_memory, call_state
from app.services.review.evidence import build_evidence

from .fakes import ScriptedLLM
from .test_blind_calls import NEXT_STEP
from .test_endings import _talk
from .test_line_dispositions import _hang_up, _metrics, _start, fakes  # noqa: F401  (fakes: an autouse fixture)
from .test_session import _wait

settings = get_settings()


def _saved(call_uuid: str) -> tuple[dict | None, list[tuple[str, int | None, str]]]:
    with SessionLocal() as db:
        call_id = db.scalar(select(Call.id).where(Call.uuid == call_uuid))
        record = db.scalars(select(CallStateRecord).where(CallStateRecord.call_id == call_id)).first()
        rows = [(t.role, t.line_n, t.text) for t in db.scalars(select(TranscriptTurn).where(
            TranscriptTurn.call_id == call_id).order_by(TranscriptTurn.id)).all()]
        return (record.data if record else None), rows


def _joined_and_discarded(phone: str, monkeypatch):
    async def scenario():
        llm = ScriptedLLM(["जी, हम pouch बनाते हैं। आपका product क्या है?", "जी, 500 zipper pouch बन जाएँगे।"])
        s, run, stt = await _start(phone, llm, monkeypatch)
        await stt.say("हमें pouch चाहिए")
        await _wait(lambda: s._reply_heard and s.state == "listening", timeout=6)
        await stt.on_event("speech_start", {})  # two breaths, one answer
        await stt.on_event("final", {"text": "मुझे 500 pieces चाहिए"})
        await stt.on_event("speech_start", {})
        await stt.on_event("final", {"text": "zipper वाला pouch"})
        await _wait(lambda: len(llm.calls) == 2 and s._reply_heard and s.state == "listening", timeout=8)
        s._is_background = lambda level: True
        await stt.say("दूर से कोई बोल रहा है")  # near-silent: never answered, still a message
        await _hang_up(s, run)
        return s

    return asyncio.run(scenario())


def test_every_line_is_one_message_and_the_transcript_names_it(monkeypatch):
    s = _joined_and_discarded("+919811300001", monkeypatch)
    state, rows = _saved(s.uuid)
    assert state is not None and state["version"] == "v1"
    assert [(m["id"], m["status"], m["into"]) for m in state["messages"]] == [
        (1, "answered", None), (2, "joined", 3), (3, "answered", None), (4, "near_silent", None)]
    assert state["unanswered"] == 0 and state["line_counts"] == {"answered": 2, "joined": 1, "near_silent": 1}
    customer = sorted((n, text) for role, n, text in rows if role == "user")
    assert customer == [(1, "हमें pouch चाहिए"), (2, "मुझे 500 pieces चाहिए"), (3, "zipper वाला pouch")]
    assert [n for role, n, _ in rows if role == "agent"] == [None, 1, 3]  # the greeting answers nothing
    summary = _metrics(s.uuid)["call_state"]
    assert summary["messages"] == 4 and summary["differences"] == []
    assert set(state["plan_settled"]) <= {f["topic"] for f in state["facts"]}
    assert s._plan is not None and state["plan_settled"] == sorted(s._plan.settled)  # the plan the call used


def test_a_guard_event_names_the_message_it_answered(monkeypatch):
    s, said = _talk(monkeypatch, "+919811300002", [f"जी, समझ गई। {NEXT_STEP}", f"जी, print साफ़ रहेगी। {NEXT_STEP}"],
                    ["डेढ़ लाख pieces चाहिए", "print रगड़ने से मिटना नहीं चाहिए"], qualification_questions=[])
    assert said[1] == "जी, print साफ़ रहेगी।"
    assert [(e["kind"], e["line"]) for e in s.guard_events] == [("repeated", 2)]


def test_the_switch_turns_the_shadow_state_off(monkeypatch):
    monkeypatch.setattr(settings, "call_state_v1", False)
    s = _joined_and_discarded("+919811300003", monkeypatch)
    state, rows = _saved(s.uuid)
    assert state is None and "call_state" not in _metrics(s.uuid) and s.call_state is None
    assert sorted(n for role, n, _ in rows if role == "user") == [1, 2, 3]  # (the message ids stay: they cost nothing)


def test_the_state_is_a_read_only_projection_of_the_call():
    notes = call_memory.Memory({"product": call_memory.Known("told", "chips", 2),
                                "pieces": call_memory.Known("unsure", "", 1)}, 2)
    s = SimpleNamespace(
        lines=[{"n": 1, "at_ms": 100, "what": "answered", "text": "हाँ"},
               {"n": 2, "at_ms": 900, "what": "joined", "into": 3, "text": "chips"},
               {"n": 3, "at_ms": 1500, "what": "answered", "text": "chips के लिए"},
               {"n": 4, "at_ms": 3000, "what": None, "text": ""}],
        speech_trace=[{"lines": [1]}, {"lines": [2, 3]}], notes=notes,
        _plan=call_memory.Plan({"product": "chips", "kit": ""}, {}, "pieces", ("size",)),
        history=[{"role": "assistant", "content": "कितने pieces चाहिए?"}, {"role": "user", "content": "हाँ"},
                 {"role": "assistant", "content": "कितने pieces चाहिए?"}],
        meant={}, ask_reads={"chips के लिए": frozenset({"price"})}, end_reads={}, no_calls=False,
        deletion_request=True, language_pref="hindi", mood="busy", turns=2, cut_answer="जी, हम")
    before = copy.deepcopy(vars(s))
    st = call_state.project(s)
    assert vars(s) == before  # read only
    assert [(m.id, m.status, m.into) for m in st.messages] == [
        (1, "answered", None), (2, "joined", 3), (3, "answered", None), (4, "open", None)]
    assert st.messages[2].reading == {"asks": ["price"]}
    facts = {f.topic: (f.status, f.value, f.line, f.source) for f in st.facts}
    assert facts["product"] == ("told", "chips", 3, "call_notes")  # the notes' 2nd line is the 2nd reply's lines 2-3
    assert facts["pieces"] == ("unsure", "", 1, "call_notes")
    assert facts["kit"] == ("settled", "", None, "plan")
    assert st.settled == {"product", "kit"} and call_state.difference(st) is None
    assert st.questions["pieces"] == 2 and st.next_topic == "pieces"
    assert st.flags == call_state.Flags(no_calls=False, deletion=True, language="hindi", mood="busy", busy=True)
    assert (st.unanswered, st.cut_answer, st.turn) == (0, "जी, हम", 2)
    # the notes say "told" about a topic the plan did not settle: written down, never acted on
    s.notes = call_memory.Memory({**notes.topics, "city": call_memory.Known("told", "Indore", 1)}, 2)
    assert call_state.difference(call_state.project(s)) == {"only_plan": [], "only_state": ["city"]}


def test_the_review_finds_a_guard_events_turn_by_its_message():
    call = {"direction": "outbound", "duration_sec": 60, "end_reason": "user_hangup",
            "metrics": {"guard": [{"line": 2, "turn": 2, "kind": "repeated", "said": NEXT_STEP, "spoken": ""}],
                        "call_state": {"unanswered": 1}}}
    turns = [{"role": "agent", "text": "नमस्ते जी।", "offset_ms": 0},
             {"role": "user", "text": "डेढ़ लाख pieces चाहिए", "offset_ms": 4000, "line_n": 1},
             {"role": "agent", "text": "जी, समझ गई।", "offset_ms": 6000, "line_n": 1},
             {"role": "user", "text": "print मिटना नहीं चाहिए", "offset_ms": 9000, "line_n": 2},
             {"role": "agent", "text": "जी, print साफ़ रहेगी।", "offset_ms": 11000, "line_n": 2}]
    pack = build_evidence(call, turns, None)
    assert [t.get("line") for t in pack["turns"]] == [None, 1, 1, 2, 2]
    stopped = [f for f in pack["facts"] if f["type"] == "guard_blocked"]
    assert len(stopped) == 1 and stopped[0]["turn"] == "T5"  # (by its words alone it had no turn: nothing was spoken)
    assert pack["call"]["unanswered_lines"] == 1
