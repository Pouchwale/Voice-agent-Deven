"""How the message reading (services/message_reading.py, roadmap C) compares with the word rules, and with labels.

Two inputs:
- --calls 95-105 --db <a COPY of the database>: every customer message of those calls (rebuilt from the transcript, each
  with the conversation before it). Shows, per decision (asks, expert topic, told, no_calls, line_check, cant_hear),
  how often the reading and the word rules disagree, and the lines where they do.
- --lines <file.json>: a frozen labelled set ([{"text": ..., "before": [...], "labels": {"asks": true, ...}}]). Shows
  recall and precision of the reading and of the word rules against the labels (roadmap C's acceptance).

usage: python tools/message_reading_eval.py --calls 95-105 --db <copy>                 (free: the plan only)
       python tools/message_reading_eval.py --calls 95-105 --db <copy> --max-requests 320 --max-usd 0.60
                                                                       (only with the user's OK, see ai_budget.py)
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.stdout.reconfigure(encoding="utf-8")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + (Path(tempfile.gettempdir()) / "reading-eval-unused.db").as_posix())

from openai import OpenAI  # noqa: E402

from app.defaults import DEFAULT_AGENT_SETTINGS  # noqa: E402
from app.services import message_reading as mr  # noqa: E402
from tools.ai_budget import BudgetStop, add_arguments, approved, guarded, openai_key  # noqa: E402

TOKENS_EACH = 2_000  # measured on the request size: about 1,800 in, up to 400 out
DECISIONS = ("asks", "told", "no_calls", "line_check", "cant_hear")


def _messages_of_calls(db_path: str, first: int, last: int) -> tuple[list[dict], dict]:
    db = sqlite3.connect(db_path)
    row = db.execute("select data from agent_settings order by id desc limit 1").fetchone()
    cfg = {**DEFAULT_AGENT_SETTINGS, **(json.loads(row[0]) if row else {})}
    out = []
    for call_id in range(first, last + 1):
        history: list[dict] = []
        numbers: list[int] = []
        for role, text in db.execute("select role, text from transcript_turns where call_id = ? and role in "
                                     "('agent', 'user') order by id", (call_id,)):
            text = " ".join((text or "").split())
            if not text:
                continue
            if role == "user":
                out.append({"call": call_id, "text": text, "before": list(history), "numbers": list(numbers)})
                numbers.append(len(numbers) + 1)
            history.append({"role": "user" if role == "user" else "assistant", "content": text})
    return out, cfg


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", help="first-last call ids, from a COPY of the database (--db)")
    ap.add_argument("--db")
    ap.add_argument("--lines", help="a labelled JSON set")
    add_arguments(ap)
    args = ap.parse_args()
    if args.lines:
        rows = json.loads(Path(args.lines).read_text(encoding="utf-8"))
        items = [{"call": None, "text": r["text"], "before": r.get("before") or [], "numbers": [],
                  "labels": r.get("labels") or {}} for r in rows]
        cfg = dict(DEFAULT_AGENT_SETTINGS)
    else:
        first, last = (int(x) for x in args.calls.split("-"))
        items, cfg = _messages_of_calls(args.db, first, last)
    budget = approved(args, "message_reading_eval",
                      f"{len(items)} customer messages: {len(items)} requests and about {len(items) * TOKENS_EACH:,} tokens")
    env = {}
    for line in open(BACKEND / ".env", encoding="utf-8"):
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    client = guarded(OpenAI(api_key=openai_key(env), max_retries=0), budget)
    disagree: Counter[str] = Counter()
    unusable = 0
    hits = {who: Counter() for who in ("reading", "rules")}
    for item in items:
        reply = client.chat.completions.create(**mr.build_request(item["before"], item["text"], cfg, item["numbers"]))
        try:
            data = json.loads(reply.choices[0].message.content or "")
        except ValueError:
            data = None
        reading = mr.check(data, item["before"], item["text"], cfg, earlier=item["numbers"])
        if reading is None:
            unusable += 1
            continue
        rules = mr.rules_view(item["before"], item["text"])
        diff = mr.compare(reading, rules)
        disagree.update(diff.keys())  # (the decisions that differ; diff's values are dicts, not counts)
        if diff:
            print(f"call {item['call']}: {sorted(diff)} | {item['text'][:120]}")
        for key, want in (item.get("labels") or {}).items():
            if key not in DECISIONS:
                continue
            got = {"reading": mr.compare(reading, {key: None}).get(key, {}).get("reading"), "rules": rules.get(key)}
            for who, value in got.items():
                hits[who][(key, bool(value), bool(want))] += 1
    print(f"{len(items)} messages, {unusable} unusable readings; disagreements by decision: {dict(disagree)}")
    for who, c in hits.items():
        for key in DECISIONS:
            tp, fp, fn = c[(key, True, True)], c[(key, True, False)], c[(key, False, True)]
            if tp + fp + fn:
                print(f"{who:7} {key:10} recall {tp / max(1, tp + fn):.0%} precision {tp / max(1, tp + fp):.0%}")
    print(budget.summary())


if __name__ == "__main__":
    try:
        main()
    except BudgetStop as e:
        print(f"stopped: {e}")
        sys.exit(2)
