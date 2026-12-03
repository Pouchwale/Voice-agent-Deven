"""The wait for her answer (audit 2026-12-02, L-2; WS1 of the P0 plan).

The dashboard's old response time started at speech recognition's end-of-speech event, about 0.65 s after the
customer's voice really stops, and the per-call average left out replies that were cut off: it showed a median of
1.93 s where customers waited 2.65 s. heard_ms counts from the voice end to the moment her answer itself plays, for every
reply that was heard, and the reports show its median and P95. The old latency_ms stays for older calls."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from sqlalchemy import select

from app.db import SessionLocal
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.models import Call, Lead, TranscriptTurn
from app.schemas import turn_out
from app.services import session as session_mod
from app.services.call_manager import manager
from app.services.review import evidence as ev
from app.services.session import CallSession, nearest_rank

import pytest

from .fakes import FakeSTT, FakeTransport, FakeTTSStream, ScriptedLLM, fake_tts_rest, tone


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeSTT.instances.clear()
    FakeTTSStream.sentences.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    yield


class PhoneTransport(FakeTransport):
    channel = "phone"
    in_rate = 8000
    out_rate = 8000
    stt_encoding = "mulaw"


def _cfg(**over) -> dict:
    cfg = dict(DEFAULT_AGENT_SETTINGS)
    cfg.update({"silence_timeout_sec": 30, "silence_final_wait_sec": 5, "filler_delay_ms": 5000})
    cfg.update(over)
    return cfg


async def _session(phone: str, llm: ScriptedLLM, monkeypatch) -> tuple[CallSession, PhoneTransport]:
    monkeypatch.setattr(session_mod, "stream_reply", llm)
    with SessionLocal() as db:
        lead = Lead(name="Prit Shah", phone=phone, company="Shah Foods", city="Surat")
        db.add(lead)
        db.commit()
        lead_id = lead.id
    call, lead_d = await manager.create_browser_call(lead_id, None, None)
    with SessionLocal() as db:
        call_id = db.scalar(select(Call.id).where(Call.uuid == call["uuid"]))
    t = PhoneTransport()
    s = CallSession(call_id=call_id, call_uuid=call["uuid"], lead=lead_d, cfg=_cfg(), transport=t,
                    greeting_pcm=tone(300, t.out_rate, amp=0) or None, on_finished=manager.session_finished)
    manager.register(s)
    return s, t


async def _wait(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time")


def _agent_waits(call_uuid: str) -> list[tuple[int | None, int | None, bool]]:
    """(heard_ms, latency_ms, interrupted) of each agent turn after the greeting."""
    with SessionLocal() as db:
        call = db.scalar(select(Call).where(Call.uuid == call_uuid))
        turns = db.scalars(select(TranscriptTurn).where(TranscriptTurn.call_id == call.id, TranscriptTurn.role == "agent")
                           .order_by(TranscriptTurn.id)).all()
        return [(t.heard_ms, t.latency_ms, t.interrupted) for t in turns[1:]]


def _metrics(call_uuid: str) -> dict:
    with SessionLocal() as db:
        return db.scalar(select(Call).where(Call.uuid == call_uuid)).metrics or {}


# ---------------------------------------------------------------- the measure itself
def test_the_wait_counts_from_their_voice_end_to_her_answer_heard():
    heard = SimpleNamespace(_turn_first_audio=12.0, _turn_heard_from=12.5)  # a filler played until 12.5
    assert CallSession._heard_wait(heard, 10.0, 10.65) == 2500
    # our audio missed their voice: speech recognition's end of speech stands in, as on the timing line
    assert CallSession._heard_wait(heard, 0.0, 10.65) == 1850
    # they heard nothing of this reply: no wait to record
    assert CallSession._heard_wait(SimpleNamespace(_turn_first_audio=0.0, _turn_heard_from=0.0), 10.0, 10.65) is None


def test_the_api_returns_both_measures_for_a_turn():
    t = TranscriptTurn(id=1, call_id=1, role="agent", text="जी", offset_ms=0, interrupted=False, latency_ms=1900,
                       heard_ms=2600, created_at=None)
    out = turn_out(t)
    assert (out["latency_ms"], out["heard_ms"]) == (1900, 2600)


def test_nearest_rank_matches_the_reports():
    assert nearest_rank([3000, 1000, 2000], 0.5) == 2000
    assert nearest_rank([1000, 2000, 3000, 4000], 0.95) == 4000
    assert nearest_rank([], 0.5) is None


# ---------------------------------------------------------------- on a call
def test_a_reply_records_the_wait_from_their_voice_end(monkeypatch):
    """Regression for L-2: speech recognition reports the end of speech 0.4 s after the voice stopped; the stored wait
    includes those 0.4 s, the old latency_ms does not."""
    async def scenario():
        llm = ScriptedLLM(["अच्छा जी, कितने pieces चाहिए?"])
        s, t = await _session("+919470000101", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        for _ in range(30):  # 0.6 s of their voice, loud as on a real call
            s.on_user_audio(tone(20, 8000, amp=9000))
            await asyncio.sleep(0)
        for _ in range(10):
            s.on_user_audio(tone(20, 8000, amp=40))
        await asyncio.sleep(0.4)  # speech recognition's end of speech comes later than the voice end
        await stt.on_event("speech_end", {})
        await stt.on_event("final", {"text": "हमें stand-up pouch चाहिए"})
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening", timeout=6)
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return s

    s = asyncio.run(scenario())
    (heard, latency, cut), = _agent_waits(s.uuid)
    assert heard is not None and latency is not None and not cut
    assert heard - latency >= 350  # the 0.4 s between their voice end and speech recognition's end of speech
    m = _metrics(s.uuid)
    assert (m["heard_turns"], m["heard_ms_p50"], m["heard_ms_p95"]) == (1, heard, heard)
    assert "avg_latency_ms" in m  # the old measure stays, for comparison with older calls


def test_a_reply_they_cut_off_keeps_its_wait(monkeypatch):
    """The old per-call average left out replies that were cut off; the wait they had before her answer still counts."""
    FakeTTSStream.ms_per_sentence = 1500

    async def scenario():
        llm = ScriptedLLM(["हमारे पास stand-up pouch है। Zipper pouch भी है। Spout pouch भी है।", "जी, बताइए।"])
        s, t = await _session("+919470000102", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.say("कौन से pouch हैं?")
        await _wait(lambda: s.state == "speaking" and s.agent_audible(), timeout=4)
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "रुकिए रुकिए एक minute"})
        await stt.on_event("final", {"text": "रुकिए रुकिए एक minute"})
        await _wait(lambda: len(llm.calls) == 2, timeout=4)
        await _wait(lambda: s.state == "listening", timeout=8)
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return s

    try:
        s = asyncio.run(scenario())
    finally:
        FakeTTSStream.ms_per_sentence = 300
    waits = _agent_waits(s.uuid)
    cut = [w for w in waits if w[2]]
    assert cut and cut[0][0] is not None  # cut off by the customer, and its wait is recorded all the same
    assert _metrics(s.uuid)["heard_turns"] == sum(1 for w in waits if w[0] is not None)


# ---------------------------------------------------------------- what the review agent is told
def _pack(turns: list[dict]) -> dict:
    return ev.build_evidence({"end_reason": "agent_ended", "duration_sec": 30}, turns, None)


def test_review_facts_use_the_new_wait_with_its_own_threshold():
    turns = [{"role": "user", "text": "कौन से pouch हैं?", "offset_ms": 0},
             {"role": "agent", "text": "Stand-up और zipper pouch हैं।", "offset_ms": 3000, "latency_ms": 2900, "heard_ms": 3600},
             {"role": "user", "text": "rate?", "offset_ms": 8000},
             {"role": "agent", "text": "Rate हमारे expert बताएंगे।", "offset_ms": 11000, "latency_ms": 2600, "heard_ms": 3200}]
    pack = _pack(turns)
    slow = [f for f in pack["facts"] if f["type"] == "slow_reply"]
    assert [f["turn"] for f in slow] == ["T2"]  # 3.6 s waited; 3.2 s is under the 3.5 s line for this measure
    assert "waited 3.6 s from finishing to hearing" in slow[0]["text"]
    agent = [t for t in pack["turns"] if t["role"] == "agent"]
    assert [t["reply_from"] for t in agent] == ["their voice end", "their voice end"]


def test_older_calls_keep_the_old_measure_and_threshold():
    turns = [{"role": "user", "text": "कौन से pouch हैं?", "offset_ms": 0},
             {"role": "agent", "text": "Stand-up pouch हैं।", "offset_ms": 3000, "latency_ms": 2600}]
    slow = [f for f in _pack(turns)["facts"] if f["type"] == "slow_reply"]
    assert len(slow) == 1 and "took 2.6 s to start answering" in slow[0]["text"]
