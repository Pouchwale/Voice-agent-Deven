"""CHAT_3's requests to CHAT_1 (S3-4 resilience report, 5 Dec 2026).

G1: a reply that failed after part of it was said ended mid-sentence: the "say it again" line played only when nothing
had been said. With REPLY_REPAIR on (default off: it changes what she says) she adds one short repair line.
G5: a canned line whose voice failed was kept in the history and the transcript as said.
G9: the after-call scoring was tried again only when OpenAI could not be reached; a server error (5xx), a timeout or a
rate limit (429, not the out-of-credit kind) is just as temporary. A manual re-run still fails at once, on purpose: the
person who pressed it sees the result (test_dropped_line.test_scoring_gives_up_after_the_last_try).
"""
from __future__ import annotations

import asyncio

import httpx
import openai

from app.config import get_settings
from app.services import analysis as analysis_mod
from app.services.analysis import analyze_call
from app.services.session import CUT_LINE, REPAIR_LINE

from .test_dropped_line import _call, _with_words
from .test_provider_failures import _agent_lines, _quota, _server, _session, _wait, fakes  # noqa: F401
from .fakes import FakeSTT, fake_tts_rest

settings = get_settings()


class BreaksMidway:
    """The first reply says one sentence, then the AI fails; later replies answer normally."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, messages, cache_key=None):
        self.calls += 1
        if self.calls == 1:
            for word in "जी, हम हर तरह के pouch बनाते हैं। और".split(" "):
                await asyncio.sleep(0.005)
                yield word + " "
            raise _server()
        for word in "जी, बताइए आपका product क्या है?".split(" "):
            await asyncio.sleep(0.005)
            yield word + " "


VOICED: list[str] = []


async def _recorded_tts(text: str, cfg: dict, sample_rate: int) -> bytes:
    VOICED.append(text)
    return await fake_tts_rest(text, cfg, sample_rate)


def _broken_reply(monkeypatch, phone: str) -> list[str]:
    from app.services import session as session_mod

    VOICED.clear()
    monkeypatch.setattr(session_mod, "tts_rest", _recorded_tts)
    async def scenario():
        s, _ = await _session(phone, BreaksMidway(), monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening" and "error" in s.clips)
        await FakeSTT.instances[-1].say("आप कौन से pouch बनाते हो?")
        await _wait(lambda: any("pouch बनाते हैं" in x for x in _agent_lines(s.uuid)) and s.state == "listening",
                    timeout=8)
        await asyncio.sleep(0.3)
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return _agent_lines(s.uuid)

    return asyncio.run(scenario())


def test_a_reply_cut_by_a_failure_gets_a_repair_line_when_switched_on(monkeypatch):
    monkeypatch.setattr(settings, "reply_repair", True)
    lines = _broken_reply(monkeypatch, "+919471500301")
    broken = next(x for x in lines if "pouch बनाते हैं" in x)
    assert broken.endswith(REPAIR_LINE) and not any(CUT_LINE in x for x in lines)  # (one row: what she said + repair)
    assert REPAIR_LINE in VOICED  # voiced (the live voice request), not only written down


def test_off_by_default_nothing_is_added(monkeypatch):
    assert get_settings().reply_repair is False
    lines = _broken_reply(monkeypatch, "+919471500302")
    assert not any(REPAIR_LINE in x or CUT_LINE in x for x in lines)


def _scored_after(monkeypatch, uuid: str, errors: list[BaseException]) -> tuple[int, str | None]:
    tries: list[int] = []

    async def score(messages, max_tokens=None):
        tries.append(1)
        if len(tries) <= len(errors):
            raise errors[len(tries) - 1]
        return {"summary": "Scored after all.", "rating": 5, "interest": "warm"}

    monkeypatch.setattr(analysis_mod, "complete_json", score)

    async def scenario():
        await analyze_call(uuid, (0.05, 0.05, 0.05))
        await _wait(lambda: _call(uuid).analysis_status in ("done", "failed"), timeout=3)

    asyncio.run(scenario())
    return len(tries), _call(uuid).analysis_status


def test_a_server_error_timeout_or_rate_limit_is_tried_again(monkeypatch):
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    limited = openai.RateLimitError("Rate limit reached", response=httpx.Response(429, request=req),
                                    body={"code": "rate_limit_exceeded", "message": "slow down"})
    errors = [_server(), openai.APITimeoutError(request=req), limited]
    assert _scored_after(monkeypatch, _with_words("retry-5xx", "user_hangup"), errors) == (4, "done")


def test_out_of_credit_is_not_tried_again(monkeypatch):
    assert _scored_after(monkeypatch, _with_words("retry-quota", "user_hangup"), [_quota()] * 3) == (1, "failed")


def test_a_system_line_that_could_not_be_voiced_is_not_recorded_as_said(monkeypatch):
    from app.services import session as session_mod

    async def no_voice(text, cfg, rate):
        raise RuntimeError("voice down")

    async def scenario():
        s, _ = await _session("+919471500303", BreaksMidway(), monkeypatch)
        monkeypatch.setattr(session_mod, "tts_rest", no_voice)
        before = len(s.history)
        assert await s._speak_system("no_such_clip", "क्या आप line पर हैं?") is True
        return s, before

    s, before = asyncio.run(scenario())
    assert len(s.history) == before and "क्या आप line पर हैं?" not in _agent_lines(s.uuid)
