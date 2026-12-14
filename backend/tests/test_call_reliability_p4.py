"""Phase 4 (14 Dec 2026): an error in our own code must never end a customer's call or leave it without its record.

1. an error in the per-frame audio work (the early reply) used to reach the media loop and end the call as "user
   hangup": the frame's extra work is skipped and the call goes on;
2. one error inside the watchdog used to stop the silence prompts, the time limit and the line-down end for the rest of
   the call: it starts again;
3. a failed database write of the greeting left greeting_playing on, so no line of theirs was ever answered;
4. a failed finalize left the call row "in progress" with nothing saved: a minimal save closes it."""
from __future__ import annotations

import asyncio

from app.services import repo

from .fakes import FakeSTT, ScriptedLLM, tone
from .test_line_dispositions import fakes  # noqa: F401  (autouse: fake speech, voice and AI)
from .test_session import _call, _cfg, _lead, _new_session, _wait


async def _started(phone: str, monkeypatch, llm=None, **cfg):
    s, t = await _new_session(_lead(phone), _cfg(**cfg), llm or ScriptedLLM(["जी, बताइए।"]), monkeypatch)
    run = asyncio.create_task(s.run())
    await _wait(lambda: s.greeted and s.state == "listening")
    return s, t, run


def _answered(s) -> bool:
    return any(m["role"] == "assistant" and "बताइए" in m["content"] for m in s.history)


def test_an_error_in_our_audio_work_never_ends_the_call(monkeypatch):
    async def scenario():
        s, _, run = await _started("+919811390001", monkeypatch)

        def broken(*_a, **_k):
            raise RuntimeError("a bug in the early reply")

        original = s._maybe_listening_sound
        monkeypatch.setattr(s, "_maybe_listening_sound", broken)  # runs on every frame
        for _ in range(20):
            s.on_user_audio(tone(20, 16000))
        await asyncio.sleep(0.2)
        assert not s.ending and s._audio_errors == 20
        monkeypatch.setattr(s, "_maybe_listening_sound", original)
        await FakeSTT.instances[-1].say("हमें pouch चाहिए")  # and she still answers them
        await _wait(lambda: _answered(s))
        await s.end("manual_hangup")
        await run

    asyncio.run(scenario())


def test_the_watchdog_starts_again_after_an_error(monkeypatch):
    async def scenario():
        s, _, run = await _started("+919811390002", monkeypatch)
        real = s._watchdog_loop
        calls = {"n": 0}

        async def flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("a database write failed")
            await real()

        monkeypatch.setattr(s, "_watchdog_loop", flaky)
        task = asyncio.create_task(s._watchdog())
        await _wait(lambda: calls["n"] >= 2, timeout=3)
        await s.end("manual_hangup")
        await asyncio.wait_for(task, 3)
        await run

    asyncio.run(scenario())


def test_a_failed_greeting_write_still_lets_her_answer(monkeypatch):
    real_add = repo.add_turn
    failed = {"yes": False}

    def add_turn(call_id, role, text, *a, **k):
        if role == "agent" and not failed["yes"]:
            failed["yes"] = True
            raise RuntimeError("database locked")
        return real_add(call_id, role, text, *a, **k)

    monkeypatch.setattr(repo, "add_turn", add_turn)

    async def scenario():
        s, _, run = await _started("+919811390003", monkeypatch)
        assert failed["yes"] and not s.greeting_playing
        await FakeSTT.instances[-1].say("हमें pouch चाहिए")
        await _wait(lambda: _answered(s))
        await s.end("manual_hangup")
        await run

    asyncio.run(scenario())


def test_a_failed_finalize_still_closes_the_call(monkeypatch):
    async def scenario():
        s, _, run = await _started("+919811390004", monkeypatch)

        async def broken():
            raise RuntimeError("metrics failed")

        monkeypatch.setattr(s, "_finalize", broken)
        await s.end("manual_hangup")
        await run
        return s.uuid

    call = _call(asyncio.run(scenario()))
    assert call.status == "completed" and call.ended_at is not None and call.duration_sec is not None
    assert (call.metrics or {}).get("finalize_failed") is True
