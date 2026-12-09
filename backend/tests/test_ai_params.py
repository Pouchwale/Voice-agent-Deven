"""Every request to the AI carries settings its model takes (roadmap A4, 3 Dec 2026).

OpenAI turns off gpt-4.1-mini, Tara's model, and every other gpt-4 model on 14 Jan 2027. The replacements think before
they answer: they refuse `max_tokens` and a `temperature`, and think at "medium" unless told otherwise. Tara sent both
with every request, so naming a new model in backend/.env would have failed every reply of every call. Nothing here
reaches OpenAI: the client is a fake that keeps what it was asked."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.routers import settings as settings_router
from app.services import ask_reader, call_memory, end_reader, line_reader, llm, order_reader, telephony
from app.services.ai_params import THINKING_ROOM, request_settings, thinks
from app.services.order_size import numbers_said
from app.services.review import agent as review_agent

settings = get_settings()
APP = Path(__file__).resolve().parents[1] / "app"
LIVE, NEXT = "gpt-4.1-mini", "gpt-6-luna"  # today's model and OpenAI's suggested replacement


def test_which_models_think():
    for model in ("gpt-4.1-mini", "gpt-4.1-mini-2025-04-14", "gpt-4o-mini", "gpt-4o", "gpt-4.1", "gpt-3.5-turbo"):
        assert not thinks(model), model
    for model in ("gpt-5.5", "gpt-6-luna", "gpt-6.1-terra", "gpt-5.6-sol", "o3-mini", "o4-mini", " GPT-6-Luna"):
        assert thinks(model), model
    assert review_agent._is_reasoning("gpt-6-luna")  # the review agent knew only gpt-5 and the o-series


def test_a_gpt4_model_gets_exactly_what_it_got_before(monkeypatch):
    monkeypatch.setattr(settings, "openai_model", LIVE)
    assert request_settings(120, 0.6) == {"model": LIVE, "max_tokens": 120, "temperature": 0.6}
    assert request_settings(30, 0) == {"model": LIVE, "max_tokens": 30, "temperature": 0}
    assert request_settings(5) == {"model": LIVE, "max_tokens": 5}
    assert request_settings(50, 0, model="gpt-4o-mini", effort="low") == {"model": "gpt-4o-mini", "max_tokens": 50,
                                                                         "temperature": 0}


def test_a_thinking_model_gets_its_own_names_and_does_not_think_on_a_call(monkeypatch):
    monkeypatch.setattr(settings, "openai_model", NEXT)
    assert request_settings(120, 0.6) == {"model": NEXT, "max_completion_tokens": 120, "reasoning_effort": "none"}
    monkeypatch.setattr(settings, "llm_reasoning_effort", "low")  # it thinks a little: room for that before the answer
    assert request_settings(120, 0.6) == {"model": NEXT, "max_completion_tokens": 120 * THINKING_ROOM,
                                          "reasoning_effort": "low"}
    monkeypatch.setattr(settings, "llm_reasoning_effort", "")  # not sent: the model's own default
    assert request_settings(120, 0.6) == {"model": NEXT, "max_completion_tokens": 120 * THINKING_ROOM}
    assert request_settings(9, effort="none") == {"model": NEXT, "max_completion_tokens": 9, "reasoning_effort": "none"}


# ---------------------------------------------------------------- every request Tara sends
class FakeAI:
    """Stands in for the OpenAI client: keeps each request's keyword arguments and answers like the API."""

    def __init__(self) -> None:
        self.asked: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kw):
        self.asked.append(kw)
        if kw.get("stream"):
            return _Stream()
        message = SimpleNamespace(content='{"ok": true}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=None)


class _Stream:
    def __aiter__(self):
        return self._chunks()

    async def _chunks(self):
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="जी"))])

    async def close(self) -> None:
        return None


def _requests(monkeypatch) -> dict[str, dict]:
    """The request each part of Tara that asks the AI would send right now, by its name."""
    fake = FakeAI()
    monkeypatch.setattr(llm, "client", lambda: fake)
    monkeypatch.setattr(settings_router, "client", lambda: fake)

    async def fine(*a, **k):
        return True, "ok", 1

    async def fine2(*a, **k):
        return True, "ok"

    for name in ("check_tts", "check_tts_stream", "check_stt_stream"):
        monkeypatch.setattr(settings_router, name, fine)
    monkeypatch.setattr(telephony.active(), "check_auth", fine2)

    async def ask_all() -> None:
        _ = [t async for t in llm.stream_reply([{"role": "system", "content": "नमस्ते"}])]
        await llm.complete_json([{"role": "user", "content": "score this call"}])
        await settings_router.test_providers()

    asyncio.run(ask_all())
    reply, scoring, button = fake.asked
    cfg = dict(DEFAULT_AGENT_SETTINGS)
    talk = [{"role": "assistant", "content": "आपका product क्या है?"}, {"role": "user", "content": "namkeen"}]
    return {
        "reply": reply, "scoring": scoring, "test providers": button,
        "ask_reader": ask_reader.build_request(talk, "rate कितना है?", ["rate कितना है?"]),
        "call_memory": call_memory.build_request(talk, cfg),
        "end_reader": end_reader.build_request(talk, "बस इतना ही"),
        "line_reader": line_reader.build_request(talk, "हमें 500 pouch चाहिए", cfg),
        "order_reader": order_reader.build_request(talk, "600 pieces चाहिए", list(numbers_said("600 pieces चाहिए"))),
    }


def _limit(request: dict) -> int:
    return request.get("max_tokens") or request.get("max_completion_tokens")


def test_every_request_heer_sends_takes_the_new_models_names(monkeypatch):
    """Regression for A4: the reply, the scoring, the Test providers button and all five readers."""
    monkeypatch.setattr(settings, "openai_model", LIVE)
    before = _requests(monkeypatch)
    monkeypatch.setattr(settings, "openai_model", NEXT)
    after = _requests(monkeypatch)
    assert set(after) == set(before) and len(after) == 8
    for name, request in after.items():
        assert request["model"] == NEXT and request["reasoning_effort"] == "none", name
        assert "max_tokens" not in request and "temperature" not in request, name
        assert _limit(request) == _limit(before[name]), name  # no thinking, so the answer keeps the same limit
        assert request["messages"] == before[name]["messages"], name
    for name, request in before.items():  # today's model: the same settings as before this change
        assert request["model"] == LIVE and "temperature" in request and "max_tokens" in request, name
        assert "max_completion_tokens" not in request and "reasoning_effort" not in request, name
    assert before["reply"]["temperature"] == settings.llm_temperature and before["scoring"]["temperature"] == 0.2


def test_no_request_to_the_ai_names_its_own_limit_or_temperature():
    """A new reader that wrote max_tokens or a temperature itself would break on the next model: they all go through
    services/ai_params.py (the review agent picks its own, by the same thinks())."""
    own = re.compile(r"""["']max_tokens["']\s*:|\bmax_tokens\s*=|["']temperature["']\s*:|\btemperature\s*=""")
    # (since roadmap F1 most send through metering.metered(), which records each request)
    sends = re.compile(r"completions\.create\(|\bmetered\(")
    senders = [p for p in APP.rglob("*.py") if sends.search(p.read_text(encoding="utf-8"))]
    assert len(senders) >= 9, senders  # llm.py, metering.py, the five readers, the settings router, the review agent
    offenders = [f"{p.relative_to(APP)}: {m.group(0)}" for p in senders
                 for m in own.finditer(p.read_text(encoding="utf-8"))]
    assert offenders == []
