"""Pushback and the team's own answer to it (SUPER S1-4), behind OBJECTION_POLICY (off).

The team already writes how Heer answers pushback in the knowledge base ("Objection answers": one line per kind, "- Price
too high / what is the rate: ..."). Her prompt carries the whole section, and she has to notice by herself which line
fits. Roadmap C's message reading now names the pushback a message raises (message_reading.OBJECTION_KINDS, each with
the customer's words, checked by code). This module finds the team's line for that kind, by the words of its label, so a
turn note can point her at it. Nothing new to fill in: the section stays the one table, and a kind it has no line for is
reported (`missing`) so the team can add one.

Off (the default) nothing she says changes: the session only records, per call, which objections the reading found and
whether the team's section answers each (metrics "objections_heard"). On (needs MESSAGE_READING for the readings),
the note goes with her reply to that message.
"""
from __future__ import annotations

import re
from typing import Any

# what a line's label must say to answer a kind (its words before the first ":"); the team's labels as written
LABEL_WORDS: dict[str, tuple[str, ...]] = {
    "price": ("price", "rate", "costly", "expensive", "per kg"),
    "moq": ("moq", "quantity", "minimum"),
    "existing_supplier": ("supplier", "vendor"),
    "timeline": ("urgent", "lead time", "delivery", "time"),
    "quality": ("quality", "undecided", "see the"),
    "trust": ("trust", "genuine", "fraud", "scam", "reference", "review"),
    "not_interested": ("not interested", "think about", "no need"),
    "need_details": ("details", "catalogue", "catalog", "brochure"),
}
LABELS = {"price": "the price", "moq": "our minimum quantity", "existing_supplier": "their present supplier",
          "timeline": "the time it takes", "quality": "the quality", "trust": "whether they can trust us",
          "not_interested": "not being interested", "need_details": "wanting details first"}
_BULLET = re.compile(r"^\s*[-•*]\s*(?P<label>[^:]{2,120}):\s*(?P<answer>.+)$")


def answer_for(kind: str, cfg: dict[str, Any]) -> list[str]:
    """The team's lines for this kind of pushback (whole lines, as written), in their order; [] when none."""
    words = LABEL_WORDS.get(kind, ())
    out = []
    for line in str(cfg.get("objection_handling") or "").splitlines():
        m = _BULLET.match(line)
        if m and any(w in m.group("label").lower() for w in words):
            out.append(line.strip().lstrip("-•* ").strip())
    return out


def missing(cfg: dict[str, Any]) -> list[str]:
    """The kinds the team's section has no line for."""
    return [k for k in LABEL_WORDS if not answer_for(k, cfg)]


def note(kinds: list[str], cfg: dict[str, Any], *, english: bool = False) -> str | None:
    """Her turn note for the pushback this message raises: the team's line for each kind, to follow (acknowledge,
    answer, then one step forward). None when the section answers none of them (her prompt still has the section)."""
    parts = []
    for kind in dict.fromkeys(kinds):
        lines = answer_for(kind, cfg)
        if lines:
            parts.append(f"about {LABELS.get(kind, kind)}: " + " / ".join(lines))
    if not parts:
        return None
    return ("They are pushing back " + "; ".join(parts) + ". Answer with the team's objection answer above: "
            "acknowledge it, answer it, then one step forward. Never argue." + (" Reply in English." if english else ""))


def heard(readings: dict[int, dict[str, Any]], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Per call: every objection the message readings found, with the team's line for it or none."""
    out = []
    for line, entry in sorted((readings or {}).items()):
        reading = (entry or {}).get("reading") or {}
        for o in reading.get("objections") or ():
            if isinstance(o, dict) and o.get("kind") in LABEL_WORDS:
                out.append({"line": line, "kind": o["kind"], "quote": str(o.get("quote") or "")[:120],
                            "team_answer": bool(answer_for(o["kind"], cfg))})
    return out
