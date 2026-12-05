"""How the message reading (services/message_reading.py, roadmap C) compares with the word rules, and with labels.

Two inputs:
- --calls 95-105 --db <a COPY of the database>: every customer message of those calls (rebuilt from the transcript, each
  with the conversation before it). Shows, per decision (asks, expert topic, told, no_calls, line_check, cant_hear),
  how often the reading and the word rules disagree, and the lines where they do.
- --lines <file.json>: a frozen labelled set ([{"text": ..., "before": [...], "labels": {"asks": true, ...}}]). Shows
  recall and precision of the reading and of the word rules against the labels (roadmap C's acceptance), and the
  objection scores (services/objection_scoring.py: per pushback kind, budget and role; no extra request: the same
  readings). --save-readings keeps each line's reading (PRIVATE: customer lines; keep it outside the repo) so the
  scores can be rebuilt later for free with --score.
- --score <saved readings>: FREE, no key is read and nothing is sent: the objection scores from a saved run.
  --db <a COPY of the database> adds her next reply per line and checks the team's "Objection answers" section.

usage: python tools/message_reading_eval.py --calls 95-105 --db <copy>                 (free: the plan only)
       python tools/message_reading_eval.py --score <saved readings> [--db <copy>] [--objections-report out.md]  (free)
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
from app.services import objection_scoring  # noqa: E402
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


def _settings_of(db_path: str | None) -> dict:
    if not db_path:
        return dict(DEFAULT_AGENT_SETTINGS)
    db = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    row = db.execute("select data from agent_settings order by id desc limit 1").fetchone()
    return {**DEFAULT_AGENT_SETTINGS, **(json.loads(row[0]) if row else {})}


def her_replies(db_path: str, items: list[dict]) -> None:
    """Her next line after each labelled customer line (None when the customer spoke again first), read only."""
    db = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    for item in items:
        if item.get("call") is None or item.get("turn_id") is None:
            continue
        rows = db.execute("select role, text from transcript_turns where call_id = ? and id > ? and role in "
                          "('agent', 'user') order by id limit 4", (item["call"], item["turn_id"])).fetchall()
        for role, text in rows:
            if (text or "").strip():
                item["reply"] = " ".join(text.split()) if role == "agent" else None
                break


def report_objections(items: list[dict], cfg: dict | None, report: str | None) -> dict:
    """Score, print the table and one machine line (numbers only: tools/paid_run.py reads it), write the report."""
    result = objection_scoring.score(items, cfg)
    for line in objection_scoring.summary_lines(result):
        print(line)
    numbers = {k: v for k, v in result.items() if k not in ("examples", "replies")}
    numbers["replies"] = {k: v for k, v in result["replies"].items() if k != "items"}
    print("OBJECTION_SCORES " + json.dumps(numbers, ensure_ascii=False))
    if report:
        Path(report).write_text(objection_scoring.report_markdown(result), encoding="utf-8")
        Path(report).with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"objection report (PRIVATE: customer lines): {report}")
    return result


def score_saved(path: str, db_path: str | None, report: str | None) -> None:
    """--score: the objection scores of a saved run, free."""
    items = json.loads(Path(path).read_text(encoding="utf-8"))
    if db_path:
        her_replies(db_path, items)
    report_objections(items, _settings_of(db_path) if db_path else None, report)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", help="first-last call ids, from a COPY of the database (--db)")
    ap.add_argument("--db")
    ap.add_argument("--lines", help="a labelled JSON set")
    ap.add_argument("--score", help="FREE: objection scores from readings saved by --save-readings")
    ap.add_argument("--save-readings", help="with --lines: write each line's reading here (PRIVATE: customer lines)")
    ap.add_argument("--objections-report", help="write the objection report (markdown, plus .json) here (PRIVATE)")
    add_arguments(ap)
    args = ap.parse_args()
    if args.score:
        score_saved(args.score, args.db, args.objections_report)
        return
    if args.lines:
        rows = json.loads(Path(args.lines).read_text(encoding="utf-8"))
        items = [{"call": r.get("call"), "turn_id": r.get("turn_id"), "text": r["text"],
                  "before": r.get("before") or [], "numbers": [], "labels": r.get("labels") or {}} for r in rows]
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
        item["reading"] = reading.to_dict() if reading is not None else None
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
    if args.lines:
        scored = [{k: item.get(k) for k in ("call", "turn_id", "text", "labels", "reading")} for item in items]
        if args.save_readings:
            Path(args.save_readings).write_text(json.dumps(scored, ensure_ascii=False, indent=1), encoding="utf-8")
        if args.db:
            her_replies(args.db, scored)
        report_objections(scored, _settings_of(args.db) if args.db else None, args.objections_report)
    print(budget.summary())


if __name__ == "__main__":
    try:
        main()
    except BudgetStop as e:
        print(f"stopped: {e}")
        sys.exit(2)
