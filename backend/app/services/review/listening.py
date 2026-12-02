"""How well the agent listened on a call, measured from its transcript (no AI).

The user (2026-12-01): she asked again for what customers had told her, and told somebody who kept asking for the rate
"our expert will tell you" in nearly every reply. The review agent found neither. Three kinds of facts for its evidence
(evidence.py):

- asked_known: she asks for something the customer's own words plainly give already;
- repeated_handover: from the third reply on in which she leaves something to our expert or team;
- kept_asking: the customer asks for the rate, a delivery date, or our number or where to send the design, for the third
  time or more.

These are word patterns, the same ones the live call uses. They miss what is said in other words, so the judge looks for
that itself (prompts.call_review_messages), and they can misread a line, so each fact names the turn to check.
"""
from __future__ import annotations

import re
from typing import Any

from ..call_memory import ALSO, TOPICS, asks_to_repeat, best_kind, plainly_tells, topics_asked
from ..line_reader import products_said
from ..pressing import CLOSE_AT, OUR_LINES, PRESSED_FOR, asked_for, passes_on
from ..session import answer_kind, asks_what_we_make

HANDOVERS = 3
QUOTE_CHARS = 160


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[।.!?？])\s+", text.strip()) if s]


def _join(ids: list[str]) -> str:
    return ", ".join(ids[-4:])


def measure(turns: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """(kind, what happened, the turn's id), in the call's order. turns: evidence.py's numbered turns."""
    out: list[tuple[str, str, str]] = []
    told: dict[str, dict[str, Any]] = {}       # topic -> the customer's turn that gave it first
    handed: list[str] = []                     # her turns that leave something to our expert or team
    asked: dict[str, list[str]] = {}           # what they ask for -> the turns, once for each time they speak
    waiting: set[str] = set()                  # ... since she last spoke
    for t in turns:
        text = str(t.get("text") or "")
        if t["role"] == "customer":
            if best_kind(text, answer_kind) == "full" and not asks_what_we_make(text):  # (a question tells nothing)
                for key in plainly_tells(text) | ({"product"} if len(products_said(text)) > 1 else set()):
                    told.setdefault(key, t)
            for key in sorted(asked_for(text) - waiting):
                waiting.add(key)
                asked.setdefault(key, []).append(t["id"])
                if len(asked[key]) >= CLOSE_AT:
                    out.append(("kept_asking", f"The customer asks for {PRESSED_FOR[key]}, time number {len(asked[key])} "
                                f"(earlier: {_join(asked[key][:-1])}).", t["id"]))
            continue
        waiting = set()
        if not asks_to_repeat(text):  # (she may ask again for what she couldn't hear)
            known = next((found for s in _sentences(text) if (found := topics_asked(s)) and found <= told.keys()), None)
            if known:
                labels = " and ".join(sorted((TOPICS[k].label if k in TOPICS else ALSO[k][0]) for k in known))
                first = told[sorted(known)[0]]
                out.append(("asked_known", f"The agent asks for {labels}, but {first['id']} seems to say it already: "
                            f"\"{str(first['text'])[:QUOTE_CHARS]}\".", t["id"]))
        if not any(line in text for line in OUR_LINES) and any(passes_on(s) for s in _sentences(text)):
            handed.append(t["id"])
            if len(handed) >= HANDOVERS:
                out.append(("repeated_handover", f"Reply number {len(handed)} in which the agent leaves something to our "
                            f"expert or team (earlier: {_join(handed[:-1])}).", t["id"]))
    return out
