"""Stage C (14 Dec 2026): switches 1-4, each tested ALONE by deliberate failure on a development copy, OFF then ON.

The four switches act only when something fails, so each trial breaks one thing on purpose (the AI, speech
recognition, the voice) and records what the customer would hear: the lines she says and how long the silence is.
Every switch also gets a "nothing fails" trial: with no failure, ON and OFF must say exactly the same.
Times are scaled down for the tests (a 5 s setting is tried as 0.5 s); the shape is what counts.

Nothing here turns a switch on anywhere but inside one test (monkeypatch), and nothing is sent anywhere.
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace as NS

import httpx
import pytest
from websockets.asyncio.server import serve

from app.config import get_settings
from app.services import llm as llm_mod
from app.services import sarvam
from app.services import session as session_mod
from app.services.session import CUT_LINE, REPAIR_LINE

from .fakes import FakeSTT, fake_tts_rest
from .test_provider_failures import _agent_lines, _server, _session, _wait, fakes  # noqa: F401  (autouse fixture)

settings = get_settings()
ASKED = "आप कौन से pouch बनाते हो?"
FULL = "जी, हम हर तरह के pouch बनाते हैं। आपका product क्या है?"
VOICED: list[tuple[float, str]] = []


async def _voiced(text: str, cfg: dict, sample_rate: int) -> bytes:
    VOICED.append((time.monotonic(), text))
    return await fake_tts_rest(text, cfg, sample_rate)


def _words(text: str) -> list[str]:
    return [w + " " for w in text.split(" ")]


class _Script:
    """A stand-in for the AI reply: per request, words with an optional failure or stall after `cut_after` words."""

    def __init__(self, plans: list[dict]):
        self.plans, self.calls = plans, 0

    async def __call__(self, messages, cache_key=None):
        plan = self.plans[min(self.calls, len(self.plans) - 1)]
        self.calls += 1
        for i, w in enumerate(_words(plan["text"])):
            if i == plan.get("cut_after"):
                if plan.get("fail"):
                    raise _server()
                await asyncio.sleep(plan.get("stall", 0))
            await asyncio.sleep(plan.get("gap", 0.005))
            yield w


def _one_turn(monkeypatch, phone: str, llm, settle: float = 0.6, timeout: float = 8.0) -> tuple[list[str], float]:
    """One customer question; -> her saved lines and how long from the question to the end of her answer."""
    VOICED.clear()
    monkeypatch.setattr(session_mod, "tts_rest", _voiced)

    async def scenario():
        s, _ = await _session(phone, llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening" and "error" in s.clips)
        asked = time.monotonic()
        await FakeSTT.instances[-1].say(ASKED)
        await _wait(lambda: s.state == "listening" and len(_agent_lines(s.uuid)) >= 2, timeout=timeout)
        took = time.monotonic() - asked
        await asyncio.sleep(settle)
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return _agent_lines(s.uuid), took

    return asyncio.run(scenario())


# ---------------------------------------------------------------- 1. REPLY_REPAIR
@pytest.mark.parametrize("on", [False, True])
def test_1_ai_fails_after_part_of_the_reply_was_said(monkeypatch, on):
    monkeypatch.setattr(settings, "reply_repair", on)
    lines, _ = _one_turn(monkeypatch, f"+91947160010{int(on)}", _Script([{"text": FULL, "cut_after": 8, "fail": True}]))
    answer = lines[1]
    assert answer.startswith("जी, हम हर तरह के pouch बनाते हैं।")
    if on:
        assert answer.endswith(REPAIR_LINE) and any(t == REPAIR_LINE for _, t in VOICED)  # said, not only written
    else:
        assert REPAIR_LINE not in answer  # OFF: the sentence is left hanging, nothing follows


@pytest.mark.parametrize("on", [False, True])
def test_1_ai_fails_before_any_word_is_the_same_either_way(monkeypatch, on):
    monkeypatch.setattr(settings, "reply_repair", on)
    lines, _ = _one_turn(monkeypatch, f"+91947160011{int(on)}", _Script([{"text": FULL, "cut_after": 0, "fail": True}]))
    assert CUT_LINE in lines[1] and REPAIR_LINE not in lines[1]  # the existing "say it again" line, unchanged


def test_1_the_repair_lines_own_voice_failing_breaks_nothing(monkeypatch):
    monkeypatch.setattr(settings, "reply_repair", True)

    async def no_voice_for_repair(text, cfg, rate):
        if text == REPAIR_LINE:
            raise RuntimeError("voice down")
        return await fake_tts_rest(text, cfg, rate)

    plans = [{"text": FULL, "cut_after": 8, "fail": True}, {"text": "जी, बताइए।"}]
    VOICED.clear()

    async def scenario():
        s, _ = await _session("+919471600120", _Script(plans), monkeypatch)
        monkeypatch.setattr(session_mod, "tts_rest", no_voice_for_repair)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening" and "error" in s.clips)
        await FakeSTT.instances[-1].say(ASKED)
        await _wait(lambda: s.state == "listening" and len(_agent_lines(s.uuid)) >= 2, timeout=8)
        await FakeSTT.instances[-1].say("makhana के लिए")  # the call goes on
        await _wait(lambda: any("बताइए" in x for x in _agent_lines(s.uuid)), timeout=8)
        assert not s.ending
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)

    asyncio.run(scenario())


@pytest.mark.parametrize("switch", ["reply_repair", "llm_stall_sec"])
def test_nothing_fails_on_and_off_say_exactly_the_same(monkeypatch, switch):
    said = {}
    for on in (False, True):
        monkeypatch.setattr(settings, switch, (0.5 if on else 0.0) if switch == "llm_stall_sec" else on)
        said[on], _ = _one_turn(monkeypatch, f"+9194716002{len(switch) % 10}{int(on)}", _Script([{"text": FULL}]))
    assert said[False] == said[True] and said[True][1] == FULL


# ---------------------------------------------------------------- 2. LLM_STALL_SEC (with REPLY_REPAIR on, its order)
def _real_stream_reply(monkeypatch, streams: list):
    """The real llm.stream_reply (so the stall rule runs) over stand-in OpenAI streams, one per request."""
    calls = {"n": 0}

    class _Stream:
        def __init__(self, words, stall_after, stall):
            self.words, self.stall_after, self.stall, self.sent = list(words), stall_after, stall, 0

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self.sent == self.stall_after:
                await asyncio.sleep(self.stall)
            if not self.words:
                raise StopAsyncIteration
            self.sent += 1
            await asyncio.sleep(0.005)
            return NS(usage=None, choices=[NS(delta=NS(content=self.words.pop(0)))])

        async def close(self):
            pass

    class Completions:
        async def create(self, **kw):
            spec = streams[min(calls["n"], len(streams) - 1)]
            calls["n"] += 1
            return _Stream(_words(spec["text"]), spec.get("stall_after", -1), spec.get("stall", 0))

    monkeypatch.setattr(llm_mod, "client", lambda: NS(chat=NS(completions=Completions())))
    return llm_mod.stream_reply


@pytest.mark.parametrize("stall_sec", [0.0, 0.5])
def test_2_a_reply_that_freezes_mid_sentence(monkeypatch, stall_sec):
    """The AI sends the first sentence, then nothing for 6 s (as for the real 20 s client timeout)."""
    monkeypatch.setattr(settings, "reply_repair", True)
    monkeypatch.setattr(settings, "llm_stall_sec", stall_sec)
    reply = _real_stream_reply(monkeypatch, [{"text": FULL, "stall_after": 8, "stall": 6.0}])
    lines, took = _one_turn(monkeypatch, f"+91947160030{int(stall_sec > 0)}", reply, timeout=12)
    if stall_sec:
        assert lines[1].endswith(REPAIR_LINE) and took < 3.0  # given up after 0.5 s, repaired at once
    else:
        assert took >= 5.5 and "आपका product क्या है?" in lines[1]  # OFF: 6 s of silence mid-reply, then the rest


@pytest.mark.parametrize("stall_sec", [0.0, 0.5])
def test_2_a_reply_that_freezes_inside_its_first_sentence(monkeypatch, stall_sec):
    """Nothing was said yet: ON she gives up after the limit and says the existing "say it again" line; OFF the customer
    hears the whole freeze first."""
    monkeypatch.setattr(settings, "reply_repair", True)
    monkeypatch.setattr(settings, "llm_stall_sec", stall_sec)
    reply = _real_stream_reply(monkeypatch, [{"text": FULL, "stall_after": 4, "stall": 6.0}])
    lines, took = _one_turn(monkeypatch, f"+91947160032{int(stall_sec > 0)}", reply, timeout=12)
    if stall_sec:
        assert CUT_LINE in lines[1] and took < 3.0
    else:
        # OFF: the whole freeze is heard (a filler plays meanwhile, so her own opening "जी," is left out)
        assert took >= 5.5 and lines[1].endswith("आपका product क्या है?") and CUT_LINE not in lines[1]


def test_2_a_slow_but_steady_reply_is_never_cut(monkeypatch):
    """No false alarm: words every 0.3 s with a 0.5 s stall limit come through whole."""
    monkeypatch.setattr(settings, "reply_repair", True)
    monkeypatch.setattr(settings, "llm_stall_sec", 0.5)

    class Steady(_Script):
        pass

    lines, _ = _one_turn(monkeypatch, "+919471600310", Steady([{"text": FULL, "gap": 0.3}]), timeout=15)
    assert lines[1] == FULL


# ---------------------------------------------------------------- 3. STT_SILENCE_CHECK
class _SttServer:
    """deaf_first: the first connection takes our sound and answers nothing (half-open); pongs: a healthy one answers."""

    def __init__(self, deaf_first: bool):
        self.deaf_first, self.connections = deaf_first, 0

    async def __call__(self, ws):
        self.connections += 1
        mine = self.connections
        async for raw in ws:
            if json.loads(raw).get("event") == "ping" and not (self.deaf_first and mine == 1):
                await ws.send(json.dumps({"event": "pong"}))


def _stt_trial(monkeypatch, *, on: bool, deaf_first: bool, seconds: float = 1.5) -> tuple[int, int]:
    monkeypatch.setattr(sarvam, "PING_SEC", 0.1)
    monkeypatch.setattr(sarvam, "QUIET_SEC", 0.5)
    monkeypatch.setattr(sarvam, "PROBE_SEC", 0.1)  # the ping-based check (14 Dec): 2 unanswered pings
    monkeypatch.setattr(sarvam, "ALIVE_SEC", 0.1)
    monkeypatch.setattr(sarvam.settings, "stt_silence_check", on)
    server = _SttServer(deaf_first)

    async def scenario():
        async with serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(sarvam.settings, "sarvam_ws_url", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN",
                                     on_event=lambda k, d: asyncio.sleep(0))
            await stt.start()
            for _ in range(int(seconds / 0.05)):
                stt.send_audio(b"\x7f" * 400)
                await asyncio.sleep(0.05)
            await stt.close()
            return server.connections, stt.replaced

    return asyncio.run(scenario())


@pytest.mark.parametrize("on, replaced", [(False, 0), (True, 1)])
def test_3_a_half_open_recognition_connection(monkeypatch, on, replaced):
    connections, got = _stt_trial(monkeypatch, on=on, deaf_first=True)
    assert got == replaced and connections == 1 + replaced  # OFF: kept (their words are lost); ON: replaced once


def test_3_a_healthy_connection_is_never_replaced(monkeypatch):
    """No false alarm: a connection that answers its pings is kept, however long the customer says nothing."""
    connections, replaced = _stt_trial(monkeypatch, on=True, deaf_first=False, seconds=2.0)
    assert (connections, replaced) == (1, 0)


# ---------------------------------------------------------------- 4. VOICE_REST_RETRY
def _rest_trial(monkeypatch, answers: list, *, on: bool, live: bool = True) -> tuple[list, object]:
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions.get("timeout", {}).get("read"))
        what = answers[min(len(seen), len(answers)) - 1]
        if isinstance(what, Exception):
            raise what
        return httpx.Response(what, json={"audios": []} if what < 300 else {"error": "x"})

    monkeypatch.setattr(sarvam, "_http", httpx.AsyncClient(base_url="http://sarvam.test", timeout=20.0,
                                                           transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(sarvam.settings, "voice_rest_retry", on)
    monkeypatch.setattr(sarvam.settings, "sarvam_api_key", "test")

    async def say():
        token = sarvam.LIVE_SENTENCE.set(live)
        try:
            return await sarvam.one_take("जी, बिल्कुल।", {"voice": "aparna_hi_customer"}, 8000)
        except Exception as e:  # noqa: BLE001
            return e
        finally:
            sarvam.LIVE_SENTENCE.reset(token)

    return seen, asyncio.run(say())


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("slow"), httpx.ConnectError("down"), 503])
def test_4_a_passing_voice_failure_on_a_live_sentence(monkeypatch, failure):
    seen, out = _rest_trial(monkeypatch, [failure, 200], on=False)
    assert len(seen) == 1 and not isinstance(out, bytes)  # OFF: that sentence is lost (after up to 20 s)
    seen, out = _rest_trial(monkeypatch, [failure, 200], on=True)
    assert len(seen) == 2 and out == b"" and all(t == sarvam.LIVE_REST_SEC for t in seen)  # ON: 5 s, then said


def test_4_a_refusal_is_not_tried_twice_and_clips_made_ahead_keep_their_time(monkeypatch):
    seen, out = _rest_trial(monkeypatch, [400], on=True)
    assert len(seen) == 1 and isinstance(out, RuntimeError)  # a refusal (no credit, a bad request): no second cost
    seen, out = _rest_trial(monkeypatch, [httpx.ReadTimeout("slow"), 200], on=True, live=False)
    assert seen == [20.0]  # a clip made before the call is not a live sentence: unchanged
