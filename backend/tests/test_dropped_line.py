"""Call 100 (2026-12-01): this PC's Wi-Fi failed during the call. Nothing reached Tara any more, and she took it for a silent
customer: "can you hear me?", a goodbye, and the call was saved as "Customer hung up". Plivo's own record says that our
audio stream had stopped. The call was saved 18 s too long and never scored, and the request to hang up, which failed
too, wasn't tried again."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError
from sqlalchemy import select
from websockets.asyncio.server import serve

from app.db import SessionLocal, utcnow
from app.main import app
from app.models import Call, Lead
from app.routers import telephony as telephony_router
from app.services import analysis as analysis_mod
from app.services import call_manager as cm_mod
from app.services import phone_line, plivo, sarvam, steady_voice, telephony, vobiz
from app.services import session as session_mod
from app.services.analysis import BROKE_OFF, SUMMARY_LINE_DROPPED, SUMMARY_OUR_FAILURE, analyze_call
from app.services.audio import pcm16_to_ulaw
from app.services.call_manager import manager
from app.services.phone_line import PhoneLine
from app.services.prompts import ENGLISH_LINES, LINE_BACK
from app.services.reporting import END_REASON_LABELS
from app.services.review.evidence import build_evidence

from .fakes import FakeSTT, FakeTransport, FakeTTSStream, ScriptedLLM, fake_tts_rest, tone
from .test_session import _call, _cfg, _lead, _turns, _wait

LOCAL = ("127.0.0.1", 50000)
QUIET = b"\x00\x00" * 160       # 20 ms of silence, as the phone sends it
LOUD = tone(20, 8000, amp=9000)  # 20 ms of a voice


class PhoneTransport(FakeTransport):
    channel = "phone"
    in_rate = out_rate = 8000
    stt_encoding = "mulaw"


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeSTT.instances.clear()
    FakeTTSStream.sentences.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(cm_mod, "tts_rest", fake_tts_rest)


# ---------------------------------------------------------------- the line itself (exact times, no waiting)
class Clock:
    """Plays packets and clock looks (every 0.25 s) to a PhoneLine."""

    def __init__(self):
        self.line, self.now, self._tick_at = PhoneLine(), 100.0, 100.0
        self.went_down: list[float] = []

    def run(self, seconds: float, packets: str = "quiet") -> float:
        """`seconds` of time: "quiet" or "loud" packets every 20 ms, or "none". How long the line had been down when a
        packet brought it back (0 otherwise)."""
        back = 0.0
        for _ in range(round(seconds / 0.02)):
            self.now += 0.02
            if packets != "none":
                back = self.line.packet(self.now, quiet=packets == "quiet") or back
            if self.now - self._tick_at >= 0.25:
                self._tick_at = self.now
                if self.line.tick(self.now):
                    self.went_down.append(self.now)
        return back


def test_a_line_that_sends_quiet_sound_goes_down_when_nothing_comes():
    c = Clock()
    c.run(5)
    assert c.line.proven and not c.line.down
    assert not c.line.breaking(c.now) and not c.line.stopped(c.now)
    start = c.now
    c.run(0.9, "none")
    assert not c.line.breaking(c.now)
    c.run(0.4, "none")
    assert c.line.breaking(c.now) and not c.line.stopped(c.now) and not c.line.down  # odd, not down yet
    c.run(2.0, "none")
    assert c.line.down and c.line.stopped(c.now) and len(c.went_down) == 1
    assert 2.4 <= c.went_down[0] - start <= 3.0
    c.run(6, "none")
    assert len(c.went_down) == 1 and c.line.silent_for(c.now) == pytest.approx(9.3, abs=0.05)
    assert c.run(0.02) == pytest.approx(9.32, abs=0.05)  # the first packet says how long it was
    assert not c.line.down and c.run(3) == 0
    c.run(4, "none")
    assert c.line.drops == 2 and c.line.longest_gap == pytest.approx(9.32, abs=0.05)
    c.run(20, "none")
    c.line.close(c.now)
    assert c.line.longest_gap == pytest.approx(24, abs=0.1)  # the end of the call counts too


def test_a_line_that_sends_nothing_in_silence_never_goes_down():
    """A provider that stops sending while nobody speaks (even with two seconds of quiet after each word)."""
    c = Clock()
    for _ in range(8):
        c.run(1.5, "loud")
        c.run(2.0, "quiet")
        c.run(6, "none")
    assert not c.line.proven and not c.went_down and not c.line.stopped(c.now) and not c.line.breaking(c.now)
    only_voice = Clock()  # a loud place: no quiet sound at all
    only_voice.run(20, "loud")
    only_voice.run(6, "none")
    assert not only_voice.line.proven and not only_voice.went_down
    assert PhoneLine().silent_for(5.0) == 0.0  # before the first packet


def test_quiet_sound_between_words_proves_the_line_too():
    c = Clock()
    for _ in range(5):
        c.run(1.0, "loud")
        c.run(0.8, "quiet")
    assert c.line.proven


def test_sound_that_comes_all_at_once_proves_nothing():
    line = PhoneLine()
    for i in range(500):  # 10 s of sound that was held up
        line.packet(100.0 + i * 0.0001, quiet=True)
    assert not line.proven


def test_only_time_in_which_we_were_running_counts():
    """This PC was busy or asleep for a minute: the packets are there, we just haven't read them."""
    c = Clock()
    c.run(5)
    c.now += 60
    assert not c.line.tick(c.now) and not c.line.down
    c._tick_at = c.now
    assert c.run(0.5) == 0 and not c.went_down  # they come: nothing was down
    assert c.line.longest_gap > 59              # (but the gap is kept for the log)
    c.now += 60                                 # this time they don't come
    assert not c.line.tick(c.now)
    c._tick_at = c.now
    c.run(3, "none")
    assert len(c.went_down) == 1


# ---------------------------------------------------------------- a call
@pytest.fixture()
def fast_line(monkeypatch):
    """The same rules, with shorter times."""
    for name, value in (("STEADY_GAP_SEC", 0.2), ("PROOF_SEC", 0.4), ("BREAKING_SEC", 0.3), ("LOST_AFTER_SEC", 0.6),
                        ("MAX_TICK_SEC", 0.4)):
        monkeypatch.setattr(phone_line, name, value)
    for name, value in (("GIVE_UP_SEC", 3.0), ("LINE_SORRY_SEC", 1.2), ("LINE_BACK_WAIT_SEC", 0.5)):
        monkeypatch.setattr(session_mod, name, value)


class Phone:
    """The customer's phone: sends a packet every 20 ms while `sound` is set."""

    first: bytes | None = QUIET

    def __init__(self, s):
        self.s, self.sound = s, self.first
        self.task = asyncio.create_task(self._send())

    async def _send(self):
        while not self.s.ending:
            if self.sound:
                self.s.on_user_audio(self.sound)
            await asyncio.sleep(0.02)


async def _phone_call(monkeypatch, number: str, llm=None, *, transport=None, **cfg):
    monkeypatch.setattr(session_mod, "stream_reply", llm or ScriptedLLM([]))
    call, lead = await manager.create_browser_call(_lead(number), None, None)
    with SessionLocal() as db:
        call_id = db.scalar(select(Call.id).where(Call.uuid == call["uuid"]))
    t = transport or PhoneTransport()
    s = session_mod.CallSession(call_id=call_id, call_uuid=call["uuid"], lead=lead, cfg=_cfg(**cfg), transport=t,
                                on_finished=manager.session_finished)
    manager.register(s)
    run = asyncio.create_task(s.run())
    await _wait(lambda: s.greeted and s.state == "listening")
    return s, t, run, Phone(s)


def _hers(uuid: str) -> list[str]:
    return [text for role, text, _ in _turns(uuid) if role == "agent"]


def test_a_dead_line_is_no_silent_customer(monkeypatch, fast_line):
    """No "can you hear me?" and no goodbye into a dead line, and the call isn't the customer's hang-up."""
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000001", silence_timeout_sec=2.0)
        await asyncio.sleep(0.7)
        phone.sound = None
        stopped_at = time.monotonic()
        await asyncio.wait_for(run, timeout=10)
        return s, t, time.monotonic() - stopped_at

    s, t, took = asyncio.run(scenario())
    assert s.end_reason == t.closed_reason == "connection_lost" and 2.9 < took < 4.5
    assert len(_hers(s.uuid)) == 1  # the greeting
    call = _call(s.uuid)
    assert call.end_reason == "connection_lost" and call.status == "completed"
    assert call.metrics["line_drops"] == 1 and call.metrics["line_gap_ms"] >= 2900


def test_she_waits_as_soon_as_nothing_comes(monkeypatch, fast_line):
    """They had been quiet for a while when the line broke: her line check is due before the line is known to be down."""
    monkeypatch.setattr(phone_line, "LOST_AFTER_SEC", 1.4)

    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000013", silence_timeout_sec=1.6)
        await asyncio.sleep(1.0)
        phone.sound = None
        await asyncio.sleep(1.2)  # (her line check was due after 0.6 s)
        hers, down = _hers(s.uuid), s.phone_line.down
        await s.end("user_hangup")
        await run
        return hers, down

    hers, down = asyncio.run(scenario())
    assert len(hers) == 1 and not down


def test_a_customer_who_says_nothing_is_still_asked_and_then_let_go(monkeypatch, fast_line):
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000002")
        await asyncio.wait_for(run, timeout=10)
        return s

    s = asyncio.run(scenario())
    assert s.end_reason == "silence_timeout"
    assert _hers(s.uuid)[1] == _cfg()["silence_prompt_text"] and len(_hers(s.uuid)) == 3
    assert _call(s.uuid).metrics["line_drops"] == 0


def test_a_line_that_never_sent_quiet_sound_works_as_before(monkeypatch, fast_line):
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000003")
        phone.sound = None  # (nothing had come before either)
        await asyncio.wait_for(run, timeout=10)
        return s

    s = asyncio.run(scenario())
    assert s.end_reason == "silence_timeout" and _hers(s.uuid)[1] == _cfg()["silence_prompt_text"]


def test_the_line_comes_back_and_nobody_speaks(monkeypatch, fast_line):
    """She says sorry once and asks whether they can hear her; then the usual line check and goodbye follow."""
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000004", silence_timeout_sec=2.5)
        await _wait(lambda: "line_back" in s.clips)
        spare = s._spare_tts
        await asyncio.sleep(0.7)
        phone.sound = None
        await asyncio.sleep(1.8)
        assert s.phone_line.down and not s.ending
        before = len(t.audio)
        phone.sound = QUIET
        await _wait(lambda: len(_hers(s.uuid)) == 2, timeout=3)
        heard, checks = len(t.audio) > before, FakeSTT.instances[-1].checks
        await asyncio.wait_for(run, timeout=10)
        return s, heard, checks, spare

    s, heard, checks, spare = asyncio.run(scenario())
    assert _hers(s.uuid)[1:] == [LINE_BACK, _cfg()["silence_prompt_text"],
                                 _cfg()["silence_goodbye_text"].replace("{company_name}", _cfg()["company_name"])]
    assert heard and checks == 1 and s._spare_tts is not spare  # her voice, and fresh connections
    assert s.end_reason == "silence_timeout" and _call(s.uuid).metrics["line_drops"] == 1


def test_the_line_comes_back_and_they_are_talking(monkeypatch, fast_line):
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000005", ScriptedLLM(["जी बिल्कुल, बताइए।"]),
                                             silence_timeout_sec=30)
        await asyncio.sleep(0.7)
        phone.sound = None
        await asyncio.sleep(1.8)
        phone.sound = QUIET
        await asyncio.sleep(0.2)
        await FakeSTT.instances[-1].say("हमें spices के लिए pouch चाहिए")
        await _wait(lambda: len(_hers(s.uuid)) == 2, timeout=3)
        await asyncio.sleep(1.5)
        hers = _hers(s.uuid)
        await s.end("user_hangup")
        await run
        return s, hers

    s, hers = asyncio.run(scenario())
    assert hers[1] == "जी बिल्कुल, बताइए।" and len(hers) == 2  # answered, with no "sorry for the line"


def test_a_short_break_needs_no_words(monkeypatch, fast_line):
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000006", silence_timeout_sec=1.6)
        await asyncio.sleep(0.7)
        phone.sound = None
        await _wait(lambda: s.phone_line.down)
        back_at = time.monotonic()
        phone.sound = QUIET
        await _wait(lambda: len(_hers(s.uuid)) == 2, timeout=4)
        waited = time.monotonic() - back_at
        await s.end("user_hangup")
        await run
        return s, waited

    s, waited = asyncio.run(scenario())
    assert _hers(s.uuid)[1] == _cfg()["silence_prompt_text"]
    assert waited > 1.5 and s.phone_line.drops == 1  # their silence began again when the line came back


def test_her_own_words_after_the_break_need_no_sorry(monkeypatch, fast_line):
    """She was talking when the line came back: what she says is only arriving late."""
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000007", silence_timeout_sec=30)
        await asyncio.sleep(0.7)
        phone.sound = None
        await asyncio.sleep(1.8)
        s.play_until = time.monotonic() + 0.8
        phone.sound = QUIET
        await asyncio.sleep(2.2)
        hers = _hers(s.uuid)
        await s.end("user_hangup")
        await run
        return hers

    assert len(asyncio.run(scenario())) == 1


def test_sorry_for_the_line_is_said_twice_at_most(monkeypatch, fast_line):
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000008", silence_timeout_sec=30)
        await asyncio.sleep(0.7)
        for _ in range(3):
            phone.sound = None
            await asyncio.sleep(1.8)
            phone.sound = QUIET
            await asyncio.sleep(1.5)
        hers, drops = _hers(s.uuid), s.phone_line.drops
        await s.end("user_hangup")
        await run
        return hers, drops

    hers, drops = asyncio.run(scenario())
    assert drops == 3 and hers[1:] == [LINE_BACK] * session_mod.MAX_LINE_SORRIES


def test_in_an_english_call_she_says_it_in_english(monkeypatch, fast_line):
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000009", silence_timeout_sec=30)
        s._set_language("english", auto=False)
        await _wait(lambda: "en_line_back" in s.clips)
        await asyncio.sleep(0.7)
        phone.sound = None
        await asyncio.sleep(1.8)
        phone.sound = QUIET
        await _wait(lambda: len(_hers(s.uuid)) == 2, timeout=3)
        hers = _hers(s.uuid)
        await s.end("user_hangup")
        await run
        return hers

    assert asyncio.run(scenario())[1] == ENGLISH_LINES["line_back"]


def test_the_line_goes_down_during_the_silence_goodbye(monkeypatch, fast_line):
    """She had started the goodbye for a silent customer: if the line goes down meanwhile, it wasn't their silence."""
    async def long_goodbye(text, cfg, rate):
        return tone(1500 if text.startswith("लगता है line") else 200, rate)

    monkeypatch.setattr(session_mod, "tts_rest", long_goodbye)

    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000010")
        await _wait(lambda: "silence_goodbye" in s.clips)
        await _wait(lambda: len(_hers(s.uuid)) == 3, timeout=6)  # greeting, line check, goodbye
        phone.sound = None
        await asyncio.sleep(2.0)
        still_on = not s.ending
        await asyncio.wait_for(run, timeout=8)
        return s, still_on

    s, still_on = asyncio.run(scenario())
    assert still_on and s.end_reason == "connection_lost"


HISS = b"\x08\x00" * 160  # 20 ms of a quiet room: far below a voice, but not zeros


@pytest.mark.parametrize("n,provider,sound,reason,expected", [
    (1, "plivo", None, "silence_timeout", "connection_lost"),   # not one packet
    (2, "plivo", QUIET, "silence_timeout", "connection_lost"),  # call 102: nothing but zeros
    (3, "plivo", QUIET, "user_hangup", "connection_lost"),
    (4, "plivo", HISS, "silence_timeout", "silence_timeout"),   # their room was there: they said nothing
    (5, "vobiz", None, "silence_timeout", "silence_timeout"),   # (another provider may send nothing in silence)
    (6, "plivo", QUIET, "agent_ended", "agent_ended"),
])
def test_a_call_without_any_sound_is_the_connection(monkeypatch, n, provider, sound, reason, expected):
    monkeypatch.setattr(session_mod.settings, "telephony_provider", provider)
    monkeypatch.setattr(session_mod, "NEVER_SEC", 0.5)
    monkeypatch.setattr(Phone, "first", sound)

    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, f"+91981000002{n}", silence_timeout_sec=30)
        await asyncio.sleep(0.2)
        await s.end(reason)
        await run
        return s

    s = asyncio.run(scenario())
    assert s.end_reason == expected == _call(s.uuid).end_reason
    assert (_call(s.uuid).metrics["line_packets"] > 0) is (sound is not None)


def test_a_short_call_without_sound_stays_what_it_was(monkeypatch):
    """They picked up and hung up at once."""
    monkeypatch.setattr(session_mod.settings, "telephony_provider", "plivo")
    monkeypatch.setattr(Phone, "first", None)

    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000028", silence_timeout_sec=30)
        await s.end("user_hangup")
        await run
        return s.end_reason

    assert asyncio.run(scenario()) == "user_hangup"


def test_a_browser_test_call_has_no_phone_line():
    s = session_mod.CallSession(call_id=0, call_uuid="b" * 32, lead=None, cfg=_cfg(), transport=FakeTransport())
    assert s.phone_line is None and not s._line_breaking() and s.stream_end_reason(False) == "user_hangup"


def test_why_the_stream_ended():
    s = session_mod.CallSession(call_id=0, call_uuid="c" * 32, lead=None, cfg=_cfg(), transport=PhoneTransport())
    now = time.monotonic()
    assert s.stream_end_reason(False) == "user_hangup"  # nothing ever came
    s.phone_line.proven, s.phone_line._last = True, now
    assert s.stream_end_reason(False) == "user_hangup" and not s._line_breaking()  # sound until the end: they hung up
    s.phone_line._last = now - 1.5
    assert s._line_breaking() and s.stream_end_reason(False) == "user_hangup"
    s.phone_line._last = now - 16
    assert s.stream_end_reason(False) == "connection_lost"  # call 100
    assert s.stream_end_reason(True) == "user_hangup"       # the provider said that the call was over
    s.phone_line.proven = False
    assert s.stream_end_reason(False) == "user_hangup"      # a line that may just send nothing in silence


def test_speech_recognition_keeps_trying_while_the_line_is_down(monkeypatch, fast_line):
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000011", silence_timeout_sec=30)
        stt = FakeSTT.instances[-1]
        await asyncio.sleep(0.7)
        fine = stt.keep_trying()
        phone.sound = None
        await asyncio.sleep(0.5)
        down = stt.keep_trying()
        await s.end("user_hangup")
        await run
        return fine, down

    assert asyncio.run(scenario()) == (False, True)


# ---------------------------------------------------------------- the end of a call
def test_closing_dead_connections_doesnt_make_the_call_longer(monkeypatch):
    """Call 100 ended after 40.5 s and was saved as 59.3 s: the rest was waiting for two dead sockets, one by one."""
    async def slow_close(self):
        await asyncio.sleep(1.2)

    monkeypatch.setattr(FakeSTT, "close", slow_close)
    monkeypatch.setattr(FakeTTSStream, "close", slow_close)

    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, "+919810000012", silence_timeout_sec=30)
        ended_at, ended, talked = utcnow(), time.monotonic(), time.monotonic() - s.t0
        await s.end("user_hangup")
        return s, talked, time.monotonic() - ended, ended_at

    s, talked, closing, ended_at = asyncio.run(scenario())
    call = _call(s.uuid)
    assert 1.1 < closing < 2.2  # both at once
    assert call.duration_sec == pytest.approx(talked, abs=0.4)
    assert abs(call.ended_at - ended_at) < timedelta(seconds=0.5)


class FakeWS:
    def __init__(self, stuck: bool = False):
        self.sent: list[dict] = []
        self.stuck = stuck

    async def send_text(self, text: str):
        if self.stuck:
            await asyncio.sleep(60)
        self.sent.append(json.loads(text))


@pytest.mark.parametrize("answers,tries", [([True], 1), ([False, False, True], 3), ([False] * 9, 4)])
def test_the_hang_up_is_tried_again(monkeypatch, caplog, answers, tries):
    asked: list[str] = []

    async def hangup(pid):
        asked.append(pid)
        return answers[len(asked) - 1]

    monkeypatch.setattr(vobiz, "hangup_call", hangup)
    monkeypatch.setattr(telephony_router, "HANGUP_TRIES_SEC", (0.01, 0.01, 0.01, 0.01))

    async def scenario():
        ws = FakeWS()
        t = telephony_router.PhoneStreamTransport(ws, "st", "pid-1", "d" * 32)
        await t.close("agent_ended")
        assert t.closed and ws.sent == [{"event": "stop", "streamId": "st"}]
        await asyncio.sleep(0.3)

    with caplog.at_level(logging.ERROR):
        asyncio.run(scenario())
    assert asked == ["pid-1"] * tries
    assert ("could not hang up" in caplog.text) is (not any(answers[:tries]))


def test_no_hang_up_once_the_provider_says_the_call_is_over(monkeypatch):
    asked: list[str] = []

    async def hangup(pid):
        asked.append(pid)
        manager.mark_hangup_received("e" * 32, {"HangupCauseCode": "4010"})  # its message comes after the first try
        return False

    monkeypatch.setattr(vobiz, "hangup_call", hangup)
    monkeypatch.setattr(telephony_router, "HANGUP_TRIES_SEC", (0.01, 0.01, 0.01))

    async def scenario():
        for uuid in ("e" * 32, "e" * 32):
            ws = FakeWS()
            await telephony_router.PhoneStreamTransport(ws, "st", "pid-2", uuid).close("agent_ended")
            await asyncio.sleep(0.15)
            yielded.append(len(ws.sent))

    yielded: list[int] = []
    asyncio.run(scenario())
    assert asked == ["pid-2"] and yielded == [1, 0]  # the second one was over already: nothing is sent or asked


def test_a_dead_stream_never_holds_up_the_end_of_a_call(monkeypatch):
    asked: list[str] = []

    async def hangup(pid):
        asked.append(pid)
        return True

    monkeypatch.setattr(vobiz, "hangup_call", hangup)
    monkeypatch.setattr(telephony_router, "HANGUP_TRIES_SEC", (0.01,))
    monkeypatch.setattr(telephony_router, "STOP_SEC", 0.2)

    async def scenario():
        t = telephony_router.PhoneStreamTransport(FakeWS(stuck=True), "st", "pid-3", "f" * 32)
        start = time.monotonic()
        await t.close("connection_lost")
        took = time.monotonic() - start
        await asyncio.sleep(0.1)
        return took, t.closed

    took, closed = asyncio.run(scenario())
    assert took < 1 and closed and asked == ["pid-3"]


# ---------------------------------------------------------------- through the media stream
@pytest.fixture()
def client(monkeypatch):
    async def fake_make_call(call_uuid, to, max_sec, caller_name=""):
        return f"vobiz-{call_uuid[:8]}"

    async def fake_hangup(pid):
        return True

    async def fake_analysis(messages, max_tokens=None):
        return {"summary": "x", "rating": 3, "interest": "warm", "qualified": False}

    monkeypatch.setattr(vobiz, "make_call", fake_make_call)
    monkeypatch.setattr(vobiz, "hangup_call", fake_hangup)
    monkeypatch.setattr(analysis_mod, "complete_json", fake_analysis)
    monkeypatch.setattr(session_mod, "stream_reply", ScriptedLLM([]))
    with TestClient(app, client=LOCAL) as c:
        yield c


@pytest.mark.parametrize("phone,pause,stop,expected", [
    ("9460001001", 0.0, False, "user_hangup"),      # sound until the end: the customer hung up
    ("9460001002", 1.2, False, "connection_lost"),  # nothing had come for a while: our connection
    ("9460001003", 1.2, True, "user_hangup"),       # the provider says that the call is over
])
def test_how_the_stream_ended_decides_the_reason(client, fast_line, caplog, phone, pause, stop, expected):
    lead = client.post("/api/leads", json={"name": "Line", "phone": phone}).json()
    uuid = client.post("/api/calls", json={"lead_id": lead["id"]}).json()["uuid"]
    tok = vobiz.url_token(uuid)
    client.post(f"/vobiz/answer/{uuid}/{tok}", data={"CallUUID": f"prov-{phone}"})
    media = json.dumps({"event": "media", "streamId": "s1", "media": {
        "track": "inbound", "payload": base64.b64encode(pcm16_to_ulaw(QUIET)).decode()}})
    with caplog.at_level(logging.INFO), client.websocket_connect(f"/vobiz/stream/{uuid}/{tok}") as ws:
        ws.send_text(json.dumps({"event": "start", "start": {"callId": f"prov-{phone}", "streamId": "s1"}}))
        for _ in range(40):
            ws.send_text(media)
            time.sleep(0.02)
        time.sleep(pause)
        if stop:
            ws.send_text(json.dumps({"event": "stop"}))
            time.sleep(0.3)
    end = time.monotonic() + 8
    while time.monotonic() < end and _call(uuid).status != "completed":
        time.sleep(0.05)
    assert _call(uuid).end_reason == expected
    said = next(r.getMessage() for r in caplog.records if "audio stream of" in r.getMessage())
    assert ("stop message" in said) is stop and (stop or "closed, code" in said)


# ---------------------------------------------------------------- who ended the call: the provider knows
def _ended_call(uuid: str, *, reason="user_hangup", channel="phone", status="completed", pid: str | None = "pl-1",
                words: int = 0, direction: str = "outbound", lead_id: int | None = None) -> str:
    with SessionLocal() as db:
        db.add(Call(uuid=uuid, channel=channel, status=status, end_reason=reason, answered_at=utcnow(), ended_at=utcnow(),
                    provider_call_id=pid, direction=direction, lead_id=lead_id,
                    metrics={"user_words": words, "agent_audio_ms": 5000}))
        db.commit()
    return uuid


@pytest.fixture()
def on_plivo(monkeypatch):
    """Plivo is the provider; its record of a call is `answers` (a code, or an error to raise)."""
    state: dict = {"answer": "", "asked": []}

    async def end_code(pid):
        state["asked"].append(pid)
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return state["answer"]

    monkeypatch.setattr(telephony, "active", lambda: plivo)
    monkeypatch.setattr(plivo, "end_code", end_code)
    return state


@pytest.mark.parametrize("n,message,record,expected,asked", [
    (1, {"HangupCauseCode": "4000"}, "4010", "user_hangup", 0),      # its message says so: the record isn't asked
    (2, {"HangupCauseCode": "4010"}, "4000", "connection_lost", 0),
    (3, None, "4010", "connection_lost", 1),                         # call 100: no message, but a record
    (4, None, "4000", "user_hangup", 1),
    (5, None, "", "user_hangup", 1),                                 # no end in the record yet
    (6, {}, "4010", "connection_lost", 1),                           # a message without a code
    (7, None, plivo.PlivoError("Plivo could not be reached (ConnectError)"), "connection_lost", 1),
    (8, None, plivo.PlivoError("not found", 404), "user_hangup", 1),
])
def test_the_provider_says_who_hung_up(on_plivo, n, message, record, expected, asked):
    uuid = _ended_call(f"who-hung-up-{n}", pid=f"pl-who-{n}")
    on_plivo["answer"] = record

    async def scenario():
        check = asyncio.create_task(manager._check_who_hung_up(uuid))
        if message is not None:
            await asyncio.sleep(0.05)
            manager.mark_hangup_received(uuid, message)
        await check

    asyncio.run(scenario())
    assert _call(uuid).end_reason == expected
    assert on_plivo["asked"] == [f"pl-who-{n}"] * asked


@pytest.mark.parametrize("n,over", [(1, {"reason": "agent_ended"}), (2, {"channel": "browser"}), (3, {"pid": None}),
                                    (4, {"status": "failed"}), (5, {"reason": "connection_lost"})])
def test_only_a_customers_hang_up_on_the_phone_is_checked(on_plivo, n, over):
    on_plivo["answer"] = "4010"
    uuid = _ended_call(f"not-checked-{n}", **{"pid": f"pl-not-{n}", **over})
    asyncio.run(manager._check_who_hung_up(uuid))
    assert on_plivo["asked"] == [] and _call(uuid).end_reason == over.get("reason", "user_hangup")


def test_vobiz_has_no_such_record(monkeypatch):
    uuid = _ended_call("vobiz-no-record", pid="vb-1")
    asyncio.run(manager._check_who_hung_up(uuid))
    assert not hasattr(vobiz, "end_code") and _call(uuid).end_reason == "user_hangup"


def test_the_check_comes_before_the_scoring(on_plivo, monkeypatch):
    """A customer who said nothing and "hung up" is cold. When our own stream broke, they aren't."""
    with SessionLocal() as db:
        lead = Lead(name="Line", phone="+919810000031")
        db.add(lead)
        db.commit()
        lead_id = lead.id
    on_plivo["answer"] = "4010"
    uuid = _ended_call("check-then-score", pid="pl-order", lead_id=lead_id)
    asyncio.run(manager._analyze_then_hooks(uuid, "no_answer"))
    call = _call(uuid)
    assert (call.end_reason, call.analysis_status, call.interest) == ("connection_lost", "skipped", "unknown")
    assert call.summary == SUMMARY_LINE_DROPPED
    with SessionLocal() as db:
        assert (db.get(Lead, lead_id).interest, db.get(Lead, lead_id).rating) == ("unknown", None)


def test_plivo_end_code_reads_the_record(monkeypatch):
    records = {"pl-a": {"end_time": "2026-12-01 09:21:18+00:00", "hangup_cause_code": 4010},
               "pl-b": {"end_time": None, "hangup_cause_code": 4010}}  # (a code says nothing before the end)

    async def api(method, path, **kw):
        assert method == "GET"
        pid = path.strip("/").split("/")[1]
        if pid not in records:
            raise plivo.PlivoError("not found", 404)
        return records[pid]

    monkeypatch.setattr(plivo, "api", api)
    assert asyncio.run(plivo.end_code("pl-a")) == "4010" and asyncio.run(plivo.end_code("pl-b")) == ""
    with pytest.raises(plivo.PlivoError):
        asyncio.run(plivo.end_code("pl-c"))


@pytest.mark.parametrize("code,expected", [("4000", "user_hangup"), ("4010", "connection_lost")])
def test_a_hang_up_message_that_comes_first(monkeypatch, fast_line, code, expected):
    """The provider's message comes before we have noticed that the stream is over, and nothing had come for a while."""
    async def scenario():
        s, t, run, phone = await _phone_call(monkeypatch, f"+91981000{code}", silence_timeout_sec=30)
        await asyncio.sleep(0.7)
        phone.sound = None
        await asyncio.sleep(0.9)
        await manager.provider_hangup(s.uuid, {"HangupCauseCode": code})
        await run
        return s

    assert asyncio.run(scenario()).end_reason == expected


# ---------------------------------------------------------------- scoring
def test_a_dropped_call_is_never_a_cold_customer():
    for direction, summary in (("outbound", SUMMARY_LINE_DROPPED), ("inbound", SUMMARY_OUR_FAILURE)):
        uuid = _ended_call(f"dropped-{direction}", reason="connection_lost", direction=direction, pid=f"pl-{direction}")
        asyncio.run(analyze_call(uuid))
        call = _call(uuid)
        assert (call.analysis_status, call.interest, call.rating, call.summary) == ("skipped", "unknown", None, summary)


def _with_words(uuid: str, reason: str) -> str:
    from app.models import TranscriptTurn

    _ended_call(uuid, reason=reason, pid=f"pl-{uuid}", words=4)
    with SessionLocal() as db:
        call = db.scalar(select(Call).where(Call.uuid == uuid))
        db.add_all([TranscriptTurn(call_id=call.id, role="agent", text="आप किस product के लिए packaging ढूंढ रहे हैं?"),
                    TranscriptTurn(call_id=call.id, role="user", text="हाँ जरूर।")])
        db.commit()
    return uuid


def test_the_scoring_ai_is_told_that_the_call_broke_off(monkeypatch):
    seen: list[str] = []

    async def score(messages, max_tokens=None):
        seen.append(messages[1]["content"])
        return {"summary": "x", "rating": 5, "interest": "warm"}

    monkeypatch.setattr(analysis_mod, "complete_json", score)
    asyncio.run(analyze_call(_with_words("broke-off", "connection_lost")))
    asyncio.run(analyze_call(_with_words("hung-up", "user_hangup")))
    assert BROKE_OFF in seen[0] and BROKE_OFF not in seen[1]


def _no_internet() -> APIConnectionError:
    return APIConnectionError(request=httpx.Request("POST", "https://x.invalid"))


def test_scoring_is_tried_again_when_openai_cant_be_reached(monkeypatch):
    """Call 100 was never scored: the Wi-Fi was down for the few seconds in which it was tried."""
    tries: list[float] = []

    async def score(messages, max_tokens=None):
        tries.append(time.monotonic())
        if len(tries) < 3:
            raise _no_internet()
        return {"summary": "Scored after all.", "rating": 5, "interest": "warm"}

    monkeypatch.setattr(analysis_mod, "complete_json", score)

    async def scenario(uuid):
        await analyze_call(uuid, (0.1, 0.2, 5))
        states = [(_call(uuid).analysis_status, _call(uuid).error)]  # waiting: neither failed nor done
        await _wait(lambda: _call(uuid).analysis_status == "done", timeout=3)
        return states

    states = asyncio.run(scenario(_with_words("scored-later", "connection_lost")))
    assert states == [("pending", None)] and len(tries) == 3
    assert tries[1] - tries[0] >= 0.09 and tries[2] - tries[1] >= 0.19
    assert _call("scored-later").summary == "Scored after all."


def test_scoring_gives_up_after_the_last_try(monkeypatch):
    tries: list[int] = []

    async def score(messages, max_tokens=None):
        tries.append(1)
        raise _no_internet()

    monkeypatch.setattr(analysis_mod, "complete_json", score)

    async def scenario(uuid):
        await analyze_call(uuid, (0.05, 0.05))
        await _wait(lambda: _call(uuid).analysis_status == "failed", timeout=3)

    asyncio.run(scenario(_with_words("never-scored", "connection_lost")))
    assert len(tries) == 3 and "Connection error" in _call("never-scored").error
    tries.clear()  # by hand ("Re-analyse"): the person sees at once that it failed
    asyncio.run(analyze_call(_with_words("by-hand", "connection_lost")))
    assert len(tries) == 1 and _call("by-hand").analysis_status == "failed"


def test_other_scoring_errors_are_not_tried_again(monkeypatch):
    tries: list[int] = []

    async def score(messages, max_tokens=None):
        tries.append(1)
        raise ValueError("bad answer")

    monkeypatch.setattr(analysis_mod, "complete_json", score)

    async def scenario(uuid):
        await analyze_call(uuid, (0.05, 0.05))
        await asyncio.sleep(0.3)

    asyncio.run(scenario(_with_words("bad-answer", "user_hangup")))
    assert len(tries) == 1 and _call("bad-answer").analysis_status == "failed"


def test_a_call_scored_by_hand_meanwhile_isnt_scored_again(monkeypatch):
    tries: list[int] = []

    async def score(messages, max_tokens=None):
        tries.append(1)
        if len(tries) == 1:
            raise _no_internet()
        return {"summary": "By hand.", "rating": 5, "interest": "warm"}

    monkeypatch.setattr(analysis_mod, "complete_json", score)

    async def scenario(uuid):
        await analyze_call(uuid, (0.2, 0.2))
        await analyze_call(uuid)
        await asyncio.sleep(0.5)

    asyncio.run(scenario(_with_words("hand-first", "connection_lost")))
    assert len(tries) == 2 and _call("hand-first").summary == "By hand."


def test_calls_are_scored_with_the_waits(monkeypatch):
    got: list[tuple] = []

    async def fake(uuid, waits=()):
        got.append((uuid, waits))

    monkeypatch.setattr(cm_mod, "analyze_call", fake)
    uuid = _ended_call("with-waits", reason="agent_ended", pid="pl-waits")
    asyncio.run(manager._analyze_then_hooks(uuid, "connected"))
    assert got == [(uuid, analysis_mod.RETRY_AFTER_SEC)] and len(analysis_mod.RETRY_AFTER_SEC) == 3


# ---------------------------------------------------------------- speech recognition's connection
class SttServer:
    """A local stand-in for Sarvam's speech recognition socket."""

    def __init__(self):
        self.deaf = False  # takes everything and answers nothing, like a dead connection
        self.got: list[list[dict]] = []

    async def __call__(self, ws):
        mine: list[dict] = []
        self.got.append(mine)
        async for raw in ws:
            msg = json.loads(raw)
            mine.append(msg)
            if msg.get("event") == "ping" and not self.deaf:
                await ws.send(json.dumps({"event": "pong"}))


def _sound(server: SttServer, n: int) -> bytes:
    return b"".join(base64.b64decode(m["audio"]) for m in server.got[n] if m["event"] == "audio_input")


async def _with_stt(monkeypatch, test):
    server = SttServer()
    events: list[tuple[str, dict]] = []

    async def on_event(kind, data):
        events.append((kind, data))

    async with serve(server, "127.0.0.1", 0) as srv:
        port = srv.sockets[0].getsockname()[1]
        monkeypatch.setattr(sarvam.settings, "sarvam_ws_url", f"ws://127.0.0.1:{port}")
        stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN", on_event=on_event)
        await stt.start()
        await asyncio.wait_for(stt.connected.wait(), 5)
        try:
            await test(server, stt, events)
        finally:
            await stt.close()


def test_a_live_recognition_connection_is_kept(monkeypatch):
    monkeypatch.setattr(sarvam, "ALIVE_SEC", 0.8)

    async def check(server, stt, events):
        stt.send_audio(b"\x01" * 480)
        await stt.check()
        stt.send_audio(b"\x02" * 480)
        await _wait(lambda: len(_sound(server, 0)) == 960)
        assert len(server.got) == 1  # it may be in the middle of their sentence

    asyncio.run(_with_stt(monkeypatch, check))


def test_a_dead_recognition_connection_is_replaced_at_once(monkeypatch):
    monkeypatch.setattr(sarvam, "ALIVE_SEC", 0.3)

    async def check(server, stt, events):
        server.deaf = True
        old, start = stt.ws, time.monotonic()
        await stt.check()
        stt.send_audio(b"\x03" * 480)  # what they say meanwhile waits for the new connection
        await _wait(lambda: len(server.got) == 2 and len(_sound(server, 1)) == 480, timeout=4)
        assert time.monotonic() - start < 3 and stt.ws is not old and not stt.failed and not events
        server.deaf = False
        await stt.check()
        assert len(server.got) == 2

    asyncio.run(_with_stt(monkeypatch, check))


def test_a_connection_that_came_back_on_its_own_is_kept(monkeypatch):
    """While the old one was being checked, recognition had connected again: that one is not cut off."""
    monkeypatch.setattr(sarvam, "ALIVE_SEC", 0.8)

    async def check(server, stt, events):
        server.deaf = True
        checking = asyncio.create_task(stt.check())
        await asyncio.sleep(0.1)
        stt.ws.transport.abort()
        await _wait(lambda: len(server.got) == 2 and stt.ws is not None)
        new = stt.ws
        await checking
        await asyncio.sleep(0.5)
        assert stt.ws is new and len(server.got) == 2

    asyncio.run(_with_stt(monkeypatch, check))


def test_a_check_after_the_end_connects_nothing(monkeypatch):
    monkeypatch.setattr(sarvam, "ALIVE_SEC", 0.1)

    async def check(server, stt, events):
        server.deaf = True
        await stt.close()
        await stt.check()
        await asyncio.sleep(0.3)
        assert len(server.got) == 1

    asyncio.run(_with_stt(monkeypatch, check))


@pytest.mark.parametrize("line_down", [True, False])
def test_recognition_gives_up_only_when_the_line_is_fine(monkeypatch, line_down):
    tries: list[float] = []
    real_sleep = asyncio.sleep

    class NoInternet:
        def __init__(self, *a, **kw):
            assert kw["close_timeout"] == sarvam.CLOSE_SEC

        async def __aenter__(self):
            tries.append(time.monotonic())
            raise OSError("no internet")

        async def __aexit__(self, *exc):
            return None

    async def quick_sleep(sec, *a):
        await real_sleep(min(sec, 0.01))

    monkeypatch.setattr(sarvam, "connect", NoInternet)
    monkeypatch.setattr(sarvam.asyncio, "sleep", quick_sleep)
    errors: list[dict] = []

    async def on_event(kind, data):
        errors.append(data)

    async def scenario():
        stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN", on_event=on_event)
        stt.keep_trying = lambda: line_down
        await stt.start()
        await real_sleep(0.6)
        failed = stt.failed
        await stt.close()
        return failed

    failed = asyncio.run(scenario())
    assert failed is not line_down and bool(errors) is not line_down
    assert len(tries) == 5 if not line_down else len(tries) > 10


def test_closing_never_waits_long_for_a_dead_socket(monkeypatch):
    monkeypatch.setattr(sarvam, "CLOSE_SEC", 0.2)

    class Transport:
        aborted = False

        def abort(self):
            self.aborted = True

    class DeadSocket:
        def __init__(self, stuck_in: str):
            self.transport, self.stuck_in = Transport(), stuck_in

        async def send(self, data):
            await asyncio.sleep(60 if self.stuck_in == "send" else 0)

        async def close(self):
            await asyncio.sleep(60 if self.stuck_in == "close" else 0)

    async def scenario():
        for stuck_in, aborted in (("send", True), ("close", True), ("nothing", False)):
            ws, start = DeadSocket(stuck_in), time.monotonic()
            await sarvam.close_quickly(ws, "bye")
            assert time.monotonic() - start < 1 and ws.transport.aborted is aborted, stuck_in

    asyncio.run(scenario())


# ---------------------------------------------------------------- what people and the review agent see
def test_the_new_reason_has_its_labels():
    assert END_REASON_LABELS["connection_lost"] == "Connection lost (our side)"
    call = {"uuid": "u", "direction": "outbound", "duration_sec": 40.5, "end_reason": "connection_lost",
            "metrics": {"line_drops": 1, "line_gap_ms": 16300}}
    turns = [{"role": "agent", "text": "आप किस product के लिए packaging ढूंढ रहे हैं?", "offset_ms": 22000}]
    pack = build_evidence(call, turns, None)
    assert "our own phone connection failed" in pack["call"]["ended"]
    fact = next(f for f in pack["facts"] if f["type"] == "our_line_failed")
    assert "up to 16 s" in fact["text"]
    came_back = build_evidence({**call, "end_reason": "agent_ended"}, turns, None)
    assert any(f["type"] == "our_line_failed" for f in came_back["facts"])
    fine = build_evidence({**call, "end_reason": "user_hangup", "metrics": {"line_drops": 0, "line_gap_ms": 60}}, turns, None)
    assert not any(f["type"] == "our_line_failed" for f in fine["facts"])
    unknown = build_evidence({**call, "metrics": {}}, turns, None)
    assert "up to" not in next(f for f in unknown["facts"] if f["type"] == "our_line_failed")["text"]


def test_the_new_line_gets_a_calm_take():
    assert LINE_BACK in steady_voice.lines(_cfg())
