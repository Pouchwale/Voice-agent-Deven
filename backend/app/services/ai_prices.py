"""What each AI model costs (roadmap F1): US$ per million tokens, with the day each price was read, so every request
gets a cost that stays what it was when a price changes later (a new row with a later date; old rows keep theirs).

A model that isn't here has no cost (None): the dashboard says "price not set" rather than guessing. Speech recognition
and the voice (Sarvam) and phone minutes (Plivo) have no price here yet: their dated prices come from the team.

tools/ai_budget.py keeps its own copy of the prices it allows (it must run without the app and never reads its key); a
test keeps the two the same.
"""
from __future__ import annotations

import re
from datetime import date
from typing import NamedTuple


class Price(NamedTuple):
    since: date     # the day this price was read from OpenAI's own pages
    input: float    # US$ per 1M input tokens
    cached: float   # US$ per 1M cached input tokens
    output: float   # US$ per 1M output tokens (thinking tokens are output tokens)


# Newest first for each model. 2026-11-20: list prices noted for tools/ai_budget.py. 2026-12-01: OpenAI's model and
# pricing pages (the gpt-4.1-mini shutdown check).
PRICES: dict[str, tuple[Price, ...]] = {
    "gpt-4.1-mini": (Price(date(2026, 11, 20), 0.40, 0.10, 1.60),),
    "gpt-4.1": (Price(date(2026, 11, 20), 2.00, 0.50, 8.00),),
    "gpt-4o-mini": (Price(date(2026, 11, 20), 0.15, 0.075, 0.60),),
    "gpt-5.5": (Price(date(2026, 12, 1), 5.00, 0.50, 30.00),),
    "gpt-6-luna": (Price(date(2026, 12, 1), 0.10, 0.01, 0.50),),
    "gpt-6.1-terra": (Price(date(2026, 12, 1), 1.00, 0.05, 5.00),),
}

_SNAPSHOT = re.compile(r"-\d{4}-\d{2}-\d{2}$")  # a dated snapshot ("gpt-4.1-mini-2025-04-14") costs what its model does


def base_model(model: str | None) -> str:
    return _SNAPSHOT.sub("", (model or "").strip().lower())


def price(model: str | None, on: date | None = None) -> Price | None:
    """The price in force on `on` (default: the newest one), or None for a model with no price."""
    rows = PRICES.get(base_model(model))
    if not rows:
        return None
    if on is not None:
        for row in rows:  # newest first
            if row.since <= on:
                return row
        return rows[-1]  # older than the first price we noted: that one is still the best we know
    return rows[0]


def cost(model: str | None, input_tokens: int | None, cached_tokens: int | None, output_tokens: int | None,
         on: date | None = None) -> float | None:
    """US$ for one request; None when the model has no price or its tokens aren't known."""
    p = price(model, on)
    if p is None or input_tokens is None or output_tokens is None:
        return None
    cached = min(max(cached_tokens or 0, 0), input_tokens)
    return ((input_tokens - cached) * p.input + cached * p.cached + output_tokens * p.output) / 1e6
