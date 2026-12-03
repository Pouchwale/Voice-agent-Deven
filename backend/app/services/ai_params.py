"""The settings an AI request carries, in the names its model takes (roadmap A4, 3 Dec 2026).

OpenAI turns off gpt-4.1-mini, Heer's model, and every other gpt-4 model on 14 Jan 2027. The models that replace them
(gpt-5 and later, and the o-series) think before they answer: they refuse `max_tokens` and a `temperature`, take
`max_completion_tokens` instead, and think at "medium" unless told otherwise, which would put a pause before every reply
on a call. Every request to the AI takes its settings from here, for the model named in OPENAI_MODEL, so switching the
model is that one line in backend/.env. A gpt-4 model gets exactly the settings it got before.

(A module of its own: the readers build their requests here without importing llm.py, which imports the prompts.)
"""
from __future__ import annotations

from typing import Any

from ..config import get_settings

# the families that take max_tokens and a temperature (OpenAI shuts every one of them down on 14 Jan 2027)
CLASSIC = ("gpt-4", "gpt-3.5", "chatgpt-")
# a model that thinks first spends tokens on it before the answer: room for that, as a multiple of the answer's limit
THINKING_ROOM = 4


def thinks(model: str) -> bool:
    """A model that reasons before it answers: everything after the gpt-4 family (gpt-5, gpt-6, o1, o3, o4 ...)."""
    return not (model or "").strip().lower().startswith(CLASSIC)


def request_settings(max_out: int, temperature: float | None = None, *, model: str | None = None,
                     effort: str | None = None) -> dict[str, Any]:
    """`model`, the answer's limit and (for a gpt-4 model) the temperature, for one chat request to the AI.

    max_out: the most tokens the answer may have. temperature: sent to a gpt-4 model only; a thinking model keeps its
    own (it refuses any other). effort: how much a thinking model thinks first; LLM_REASONING_EFFORT in backend/.env
    unless given. "none" (the default) means no thinking at all, so the limit is the answer's own; an empty value is not
    sent (the model's own default), and anything but "none" gets THINKING_ROOM times the limit.
    """
    settings = get_settings()
    model = model or settings.openai_model
    if not thinks(model):
        out: dict[str, Any] = {"model": model, "max_tokens": max_out}
        if temperature is not None:
            out["temperature"] = temperature
        return out
    if effort is None:
        effort = settings.llm_reasoning_effort
    effort = (effort or "").strip().lower()
    out = {"model": model, "max_completion_tokens": max_out if effort == "none" else max_out * THINKING_ROOM}
    if effort:
        out["reasoning_effort"] = effort
    return out
