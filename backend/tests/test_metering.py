"""Roadmap F1 (4 Dec 2026): what each call and each review run used.

One record per AI request, failed and stopped ones too; usage on streamed replies; per call the AI tokens, the seconds of
sound sent to speech recognition and the voice's characters; the cost per call and per run. Review run 10 showed 0
tokens for 4 paid judgments, and 8 live AI call sites recorded nothing. The AI, speech recognition and the voice are
fakes here: nothing is paid."""
from __future__ import annotations

import asyncio
import base64
import uuid as uuidlib
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import AiUsage, Call, ReviewRun
from app.services import ai_prices, analysis, call_memory, line_reader, metering, sarvam
from app.services.call_manager import manager
from app.services import llm as llm_mod
from app.services import session as session_mod
from app.services.repo import get_call_detail_dict
from app.services.review import agent as review

from .fakes import FakeSTT, FakeTTSStream, tone
from .test_review_agent import REAL_ASK, _manual, _pitch_call, fresh  # noqa: F401  (fresh: a fixture)
from .test_session import _cfg, _lead, _new_session, _wait


def _usage(inp: int = 1000, cached: int = 200, out: int = 50, thinking: int = 0) -> SimpleNamespace:
    """OpenAI's usage, as the SDK gives it."""
    return SimpleNamespace(prompt_tokens=inp, completion_tokens=out, total_tokens=inp + out,
                           prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
                           completion_tokens_details=SimpleNamespace(reasoning_tokens=thinking))


def _answer(content: str = "{}", usage=None) -> SimpleNamespace:
    return SimpleNamespace(usage=usage, choices=[SimpleNamespace(finish_reason="stop",
                                                                 message=SimpleNamespace(content=content))])


def _client(completions) -> SimpleNamespace:
    return SimpleNamespace(chat=SimpleNamespace(completions=completions))


def _rows(**where) -> list[AiUsage]:
    with SessionLocal() as db:
        q = select(AiUsage).order_by(AiUsage.id)
        for key, value in where.items():
            q = q.where(getattr(AiUsage, key) == value)
        return list(db.scalars(q).all())


class _Stream:
    """A streamed reply: its words, then (as with stream_options include_usage) a last chunk with only the tokens."""

    def __init__(self, words: list[str], usage=None, wait_after: int | None = None):
        self.words, self.usage, self.wait_after = words, usage, wait_after
        self.i = 0
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.wait_after is not None and self.i == self.wait_after:
            await asyncio.sleep(30)  # the next words are slow: the reader stops waiting
        self.i += 1
        if self.i <= len(self.words):
            return SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(content=self.words[self.i - 1]))])
        if self.i == len(self.words) + 1 and self.usage is not None:
            return SimpleNamespace(usage=self.usage, choices=[])
        raise StopAsyncIteration

    async def close(self):
        self.closed = True


# ------------------------------------------------------------------------------------------------ prices
def test_a_request_costs_what_its_model_cost_that_day(monkeypatch):
    # a dated snapshot costs what its model does; cached input is cheaper
    assert ai_prices.cost("gpt-4.1-mini-2025-04-14", 1000, 200, 100) == pytest.approx(
        (800 * 0.40 + 200 * 0.10 + 100 * 1.60) / 1e6)
    assert ai_prices.cost(" GPT-6-Luna ", 1_000_000, 0, 0) == pytest.approx(0.10)
    assert ai_prices.cost("gpt-9-unknown", 1000, 0, 10) is None  # no price: none is guessed
    assert ai_prices.cost("gpt-4.1-mini", None, None, None) is None  # its tokens were never told (stopped)
    # a new price applies from its day on; a request from before keeps the old one
    monkeypatch.setitem(ai_prices.PRICES, "model-x", (ai_prices.Price(date(2027, 1, 1), 2.0, 1.0, 4.0),
                                                      ai_prices.Price(date(2026, 1, 1), 1.0, 0.5, 2.0)))
    assert ai_prices.cost("model-x", 1_000_000, 0, 0, date(2026, 12, 31)) == pytest.approx(1.0)
    assert ai_prices.cost("model-x", 1_000_000, 0, 0, date(2027, 1, 1)) == pytest.approx(2.0)
    assert ai_prices.cost("model-x", 1_000_000, 0, 0) == pytest.approx(2.0)


def test_the_paid_tools_and_the_app_use_the_same_prices():
    from tools import ai_budget

    for model, (inp, cached, out) in ai_budget.PRICES.items():
        p = ai_prices.price(model)
        assert p is not None and (p.input, p.cached, p.output) == (inp, cached, out), model


# ------------------------------------------------------------------------------------------------ one request
def test_usage_is_read_from_the_sdk_object_or_a_dict():
    assert metering.tokens_of(_usage(1000, 200, 50, 30)) == (1000, 200, 50, 30)
    assert metering.tokens_of({"prompt_tokens": 10, "completion_tokens": 2}) == (10, 0, 2, 0)  # no details: 0 cached
    assert metering.tokens_of(None) == (None, None, None, None)
    assert metering.tokens_of(SimpleNamespace(total_tokens=42)) == (None, None, None, None)  # nothing it can split


def test_every_request_is_recorded_answered_refused_or_timed_out():
    run_id = 900_000 + uuidlib.uuid4().int % 99_999  # this test's records only

    class Refused(Exception):
        status_code = 429

    class Completions:
        mode = "ok"

        async def create(self, **kw):
            if self.mode == "refused":
                raise Refused("You exceeded your current quota")
            if self.mode == "slow":
                await asyncio.sleep(30)
            return _answer(usage=_usage(1000, 200, 50))

    completions = Completions()
    request = {"model": "gpt-4.1-mini", "messages": [{"role": "user", "content": "x"}]}

    async def go():
        with metering.scope(review_run_id=run_id):
            await metering.metered("review", request, client=_client(completions))
            completions.mode = "refused"
            with pytest.raises(Refused):  # the caller still gets the error
                await metering.metered("review", request, client=_client(completions))
            completions.mode = "slow"
            with pytest.raises(TimeoutError):
                await metering.metered("review", request, 0.05, client=_client(completions))

    asyncio.run(go())
    ok, refused, slow = _rows(review_run_id=run_id)
    assert (ok.status, ok.input_tokens, ok.cached_tokens, ok.output_tokens) == ("ok", 1000, 200, 50)
    assert ok.cost_usd == pytest.approx(ai_prices.cost("gpt-4.1-mini", 1000, 200, 50)) and ok.ms is not None
    assert (refused.status, refused.error, refused.input_tokens, refused.cost_usd) == ("failed", "Refused 429", None, None)
    assert (slow.status, slow.error) == ("stopped", "timeout")  # OpenAI may charge for it, but never says the tokens
    assert all(r.kind == "review" and r.model == "gpt-4.1-mini" and r.call_uuid is None for r in (ok, refused, slow))


def test_a_reader_that_fails_still_records_its_request(monkeypatch, real_end_ask):
    class Completions:
        async def create(self, **kw):
            raise ConnectionError("no route")

    monkeypatch.setattr(llm_mod, "client", lambda: _client(Completions()))
    meter = metering.CallMeter("test-reader-call")

    async def go():
        metering.attach(meter)
        return await real_end_ask([], "ठीक है, bye")

    assert asyncio.run(go()) is False  # the call goes on, as before
    assert [(u.kind, u.status, u.error, u.call_uuid) for u in meter.uses] == [
        ("end_reader", "failed", "ConnectionError", "test-reader-call")]


def test_a_request_that_ends_after_its_call_is_written_on_its_own():
    meter = metering.CallMeter(f"late-{uuidlib.uuid4().hex[:12]}")

    async def go():
        metering.attach(meter)
        await metering.keep(metering.record("call_notes", "gpt-4.1-mini", _usage(500, 0, 9)))
        kept = meter.take()  # the call ends: its records are written by the call
        await metering.keep(metering.record("call_notes", "gpt-4.1-mini", _usage(700, 0, 9)))  # still running then
        return kept

    kept = asyncio.run(go())
    assert [u.input_tokens for u in kept] == [500] and meter.uses == []
    assert [(r.call_uuid, r.input_tokens) for r in _rows(call_uuid=meter.call_uuid)] == [(meter.call_uuid, 700)]


def test_a_phone_calls_greeting_made_before_it_connects_counts_for_it(monkeypatch):
    sent: list[str] = []

    class Http:
        async def post(self, path, json=None, headers=None):
            sent.append(json["text"])
            audio = base64.b64encode(tone(200, json["speech_sample_rate"])).decode()
            return SimpleNamespace(status_code=200, text="", json=lambda: {"audios": [audio]})

    monkeypatch.setattr(sarvam, "http", lambda: Http())
    monkeypatch.setattr(sarvam, "_clip_cache", sarvam._LRU(400))
    call_uuid = f"greet-{uuidlib.uuid4().hex[:12]}"

    async def go():
        return await manager._tts_task("नमस्ते जी, मैं PouchWale से बोल रही हूँ।", {}, call_uuid=call_uuid)

    assert asyncio.run(go())  # the greeting's sound
    meter = metering.call_meter(call_uuid)  # what the call's session picks up when it connects
    assert meter.voice_chars == sum(len(text) for text in sent) > 0
    manager._drop_prepared(call_uuid)  # nobody answered: its meter isn't kept
    assert metering.end_call(call_uuid) is None


def test_a_streamed_reply_records_its_tokens_or_that_it_stopped(monkeypatch):
    seen: list[dict] = []
    streams: list[_Stream] = []

    class Completions:
        wait_after: int | None = None

        async def create(self, **kw):
            seen.append(kw)
            streams.append(_Stream(["जी, ", "बताइए।"], usage=_usage(900, 800, 12), wait_after=self.wait_after))
            return streams[-1]

    completions = Completions()
    monkeypatch.setattr(llm_mod, "client", lambda: _client(completions))
    meter = metering.CallMeter("test-stream-call")
    msgs = [{"role": "user", "content": "x"}]

    async def go():
        metering.attach(meter)
        words = [w async for w in llm_mod.stream_reply(msgs)]  # read to the end
        cut = llm_mod.stream_reply(msgs)
        await anext(cut)
        await cut.aclose()  # a reply cut off after its first words
        completions.wait_after = 1

        async def race_loser():
            async for _ in llm_mod.stream_reply(msgs):
                pass

        task = asyncio.create_task(race_loser())
        await asyncio.sleep(0.05)
        task.cancel()  # the losing request of a race, or an early reply no longer wanted
        with pytest.raises(asyncio.CancelledError):
            await task
        return words

    assert asyncio.run(go()) == ["जी, ", "बताइए।"]
    assert seen[0]["stream_options"] == {"include_usage": True} and seen[0]["stream"] is True
    ok, cut, lost = meter.uses
    assert (ok.kind, ok.status, ok.input_tokens, ok.cached_tokens, ok.output_tokens) == ("reply", "ok", 900, 800, 12)
    assert (cut.status, cut.error, cut.input_tokens) == ("stopped", "closed early", None)
    assert (lost.status, lost.error) == ("stopped", "cancelled")
    assert all(s.closed for s in streams)  # every HTTP stream still ends, as before


def test_the_voice_counts_what_it_is_sent_and_speech_what_it_hears(monkeypatch):
    meter = metering.CallMeter("test-voice-call")

    class Socket:
        async def send(self, data):
            pass

    class Http:
        status = 200

        async def post(self, path, json=None, headers=None):
            return SimpleNamespace(status_code=self.status, text="refused", json=lambda: {"audios": []})

    http = Http()
    monkeypatch.setattr(sarvam, "http", lambda: http)

    async def go():
        metering.attach(meter)
        voice = sarvam.TTSStream({}, 8000, on_audio=None)
        voice.ws = Socket()
        await voice.send_sentence("जी, बताइए")
        await sarvam._synthesize("नमस्ते जी", {}, 8000)
        http.status = 500
        with pytest.raises(RuntimeError):
            await sarvam._synthesize("नमस्ते", {}, 8000)  # refused: nothing to charge

    asyncio.run(go())
    assert meter.voice_chars == len(sarvam.speakable("जी, बताइए", {})) + len("नमस्ते जी")


def test_speech_recognition_counts_the_sound_it_sends():
    class Socket:
        def __init__(self):
            self.messages = 0

        async def send(self, data):
            self.messages += 1

    async def go():
        stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN", on_event=None)
        socket = Socket()
        for _ in range(50):  # one second of phone sound, in 20 ms frames
            stt.send_audio(b"\xff" * 160)
        writer = asyncio.create_task(stt._writer(socket))
        await _wait(lambda: stt._queue.empty() and stt.sent_bytes == 8000, timeout=3)
        writer.cancel()
        return stt, socket

    stt, socket = asyncio.run(go())
    assert stt.audio_sec == 1.0 and socket.messages > 1  # (sent in ~60 ms pieces, all of it counted)
    stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN", on_event=None)
    stt.sent_bytes = 16_000
    assert stt.audio_sec == 2.0  # 8 kHz mu-law: one byte a sample
    stt = sarvam.RealtimeSTT(sample_rate=16000, encoding="linear16", language_code="hi-IN", on_event=None)
    stt.sent_bytes = 16_000
    assert stt.audio_sec == 0.5


# ------------------------------------------------------------------------------------------------ a review run
def test_a_review_run_whose_judgments_fail_keeps_what_they_used(fresh, monkeypatch):
    """Run 10 showed 0 tokens for 4 paid judgments: a judgment's tokens counted only once it succeeded."""

    class Completions:
        async def create(self, **kw):
            return _answer("not json", usage=_usage(1000, 200, 50, 30))  # twice: then the judgment fails

    class Client:
        chat = SimpleNamespace(completions=Completions())

        def with_options(self, **kw):
            return self

    monkeypatch.setattr(review, "review_client", lambda: Client())
    monkeypatch.setattr(review, "_ask_json", REAL_ASK)
    _pitch_call()
    out = asyncio.run(_manual(1))
    assert out["status"] == "failed"
    assert out["tokens"] == 2 * 1050  # was 0
    usage = out["usage"]
    assert (usage["ai_requests"], usage["input_tokens"], usage["cached_tokens"], usage["reasoning_tokens"]) == (
        2, 2000, 400, 60)
    model = _rows(review_run_id=out["id"])[0].model
    assert usage["by_kind"] == {"review": 2} and usage["models"] == [model]
    assert usage["ai_usd"] == pytest.approx(2 * ai_prices.cost(model, 1000, 200, 50), abs=1e-6)
    assert review.list_runs(1)[0]["usage"]["ai_requests"] == 2  # the list shows it too


def test_a_run_cut_off_by_a_restart_keeps_the_tokens_it_used(fresh):
    with SessionLocal() as db:
        run = ReviewRun(trigger="auto", status="running", model="gpt-4o-mini", call_count=3)
        db.add(run)
        db.commit()
        run_id = run.id
    metering.save([  # written as each request ended, before the restart
        metering.Use(kind="review", model="gpt-4o-mini", input_tokens=4000, cached_tokens=0, output_tokens=300,
                     reasoning_tokens=0, review_run_id=run_id),
        metering.Use(kind="review", model="gpt-4o-mini", status="stopped", error="cancelled", review_run_id=run_id)])
    assert review.recover_on_startup() == 1
    out = review.run_summary_by_id(run_id)
    assert out["status"] == "failed" and out["tokens"] == 4300  # was 0
    assert (out["usage"]["ai_requests"], out["usage"]["ai_stopped"]) == (2, 1)


def test_a_new_run_given_a_deleted_runs_id_counts_only_its_own_requests(fresh):
    """SQLite gives a deleted newest run's id to the next run, and the records of what the old one spent are kept."""

    def new_run() -> int:
        with SessionLocal() as db:
            run = ReviewRun(trigger="manual", status="done", model="gpt-4o-mini", call_count=1)
            db.add(run)
            db.commit()
            return run.id

    old = new_run()
    metering.save([metering.Use(kind="review", model="gpt-4o-mini", input_tokens=9000, cached_tokens=0,
                                output_tokens=900, reasoning_tokens=0, review_run_id=old,
                                at=datetime.now(timezone.utc) - timedelta(seconds=1))])
    with SessionLocal() as db:
        db.query(ReviewRun).filter(ReviewRun.id == old).delete()
        db.commit()
    new = new_run()
    assert new == old  # the case itself: the id is given again
    metering.save([metering.Use(kind="review", model="gpt-4o-mini", input_tokens=1000, cached_tokens=0,
                                output_tokens=100, reasoning_tokens=0, review_run_id=new)])
    usage = review.run_summary_by_id(new)["usage"]
    assert (usage["ai_requests"], usage["input_tokens"]) == (1, 1000)


# ------------------------------------------------------------------------------------------------ a call
@pytest.fixture()
def call_fakes(monkeypatch) -> list[str]:
    """Fake speech recognition and streamed voice; the REST voice (greeting, short clips) is the real code with a fake
    HTTP answer, so what it sends is counted as on a real call. Returns the texts it sent."""
    FakeSTT.instances.clear()
    FakeTTSStream.sentences.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(sarvam, "_clip_cache", sarvam._LRU(400))  # nothing kept from other tests: every take is made
    sent: list[str] = []

    class Http:
        async def post(self, path, json=None, headers=None):
            sent.append(json["text"])
            audio = base64.b64encode(tone(200, json["speech_sample_rate"])).decode()
            return SimpleNamespace(status_code=200, text="", json=lambda: {"audios": [audio]})

    monkeypatch.setattr(sarvam, "http", lambda: Http())
    return sent


def test_a_call_keeps_what_it_used_and_writes_it_when_it_ends(call_fakes, monkeypatch, real_message_read,
                                                               real_notes_read):
    monkeypatch.setattr(line_reader, "read", real_message_read)  # (the tests' default: no reader asks the AI)
    monkeypatch.setattr(call_memory, "read", real_notes_read)
    requests: list[dict] = []

    class Completions:
        async def create(self, **kw):
            requests.append(kw)
            if kw.get("stream"):  # her reply
                return _Stream(["जी, हम pouch बनाते हैं। ", "आपका product क्या है?"], usage=_usage(1500, 1200, 20))
            return _answer("{}", usage=_usage(600, 0, 8))  # a reader: an answer it can't use, the code decides

    monkeypatch.setattr(llm_mod, "client", lambda: _client(Completions()))

    async def scenario():
        s, _ = await _new_session(_lead("+919811200071"), _cfg(silence_timeout_sec=30), llm_mod.stream_reply,
                                  monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        stt.send_audio(b"\x00" * 64_000)  # two seconds of 16 kHz sound
        await stt.say("हमें pouch चाहिए")
        await _wait(lambda: any(r.get("stream") for r in requests) and s._reply_heard and s.state == "listening",
                    timeout=8)
        await asyncio.sleep(0.5)  # what the reply starts after it (the call notes) is over
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        await asyncio.sleep(0.2)
        return s

    s = asyncio.run(scenario())
    with SessionLocal() as db:
        usage = db.scalar(select(Call).where(Call.uuid == s.uuid)).metrics["usage"]
    rows = _rows(call_uuid=s.uuid)
    assert len(requests) == len(rows) == usage["ai_requests"] > 1  # every request, on this call, written at its end
    assert set(usage["by_kind"]) == {"reply", "call_notes"} and sum(usage["by_kind"].values()) == len(rows)
    assert usage["input_tokens"] == sum(r.input_tokens or 0 for r in rows) > 0
    assert usage["ai_usd"] == pytest.approx(sum(r.cost_usd or 0 for r in rows), abs=1e-6) and usage["ai_usd"] > 0
    assert usage["stt_sec"] == 2.0
    assert usage["voice_chars"] == sum(len(text) for text in call_fakes) > 0  # the greeting, made as the call started
    detail = get_call_detail_dict(s.uuid)["usage"]  # the call page
    assert detail["ai_requests"] == len(rows) and detail["stt_sec"] == 2.0


def test_the_after_call_analysis_is_the_calls(fresh, monkeypatch):
    class Completions:
        async def create(self, **kw):
            return _answer('{"summary": "Asked about zipper pouches.", "interest": "warm"}', usage=_usage(3000, 0, 120))

    monkeypatch.setattr(llm_mod, "client", lambda: _client(Completions()))
    monkeypatch.setattr(analysis, "complete_json", llm_mod.complete_json)  # (the tests' default: it never asks the AI)
    call_uuid = _pitch_call()
    asyncio.run(analysis.analyze_call(call_uuid))
    rows = _rows(call_uuid=call_uuid)
    assert [(r.kind, r.status, r.input_tokens, r.output_tokens) for r in rows] == [("analysis", "ok", 3000, 120)]
    assert get_call_detail_dict(call_uuid)["usage"]["by_kind"] == {"analysis": 1}  # the call page counts it too
