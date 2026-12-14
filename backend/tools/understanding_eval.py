r"""Phase 3 (14 Dec 2026): how well Tara understands each customer line, on the TEAM'S labels. Free: nothing is sent
anywhere and no key is read; the database is only read, through a copy made here.

For every customer line the team labelled on the labelling page (/review/labels, kind "reading"), it compares three
answers with the label, meaning by meaning:
  rules    today's word rules (message_reading.rules_view), worked out now from the stored conversation;
  reading  the AI message reading stored with the call, when MESSAGE_READING ran in shadow on it;
  would    the shadow policy weighing both (message_reading.arbiter), stored beside the reading.
Meanings: asks, corrects, told, interest, urgent, callback, busy_now, no_calls, ending, cant_hear, line_check.

Only lines where every labeller agrees on a meaning count for it (disagreements are reported apart). A meaning offered on
the page only from labels version 2 is never read from an older label. Calls 95-105 are "seen" (the rules were built on
them), every other call is "held out": the switch decisions go by the held-out numbers.

The decision rule a switch needs (the defaults; SUPER.md "Decisions waiting" holds the agreed ones): on the held-out
lines, for Do-Not-Call and ending the call, NO false alarm the rules don't also make and recall at least the rules';
for every other meaning, precision and recall both at least the rules' and at least 30 labelled lines with 5 positives.

    .venv/Scripts/python.exe tools/understanding_eval.py --db "D:\GP3 Voice Agent\backend\data\voice_agent.db" [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
MEANINGS = ("asks", "corrects", "told", "interest", "urgent", "callback", "busy_now", "no_calls", "ending",
            "cant_hear", "line_check")
NEW_IN_V2 = frozenset({"corrects", "interest", "urgent", "callback", "busy_now", "ending"})
SEEN_CALLS = frozenset(range(95, 106))
HIGH_IMPACT = ("no_calls", "ending")
MIN_LINES, MIN_POSITIVE = 30, 5


def _copy(db: str) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="understanding_eval_")) / "copy.db"
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dst = sqlite3.connect(tmp)
    src.backup(dst)
    src.close()
    dst.close()
    return tmp


def agreed_labels(rows: list[tuple[str, str, str, int | None]]) -> tuple[dict[str, dict[str, bool]], dict[str, int]]:
    """rows: (item, labeller, data json, call_id), newest last. -> {item: {meaning: agreed value}}, disagreements per
    meaning. A person's newest label for an item is theirs; a skipped line has no label."""
    newest: dict[tuple[str, str], dict] = {}
    for item, who, data, _ in rows:
        newest[(item, who.casefold())] = json.loads(data) if isinstance(data, str) else data
    per_item: dict[str, list[dict]] = defaultdict(list)
    for (item, _), d in newest.items():
        if isinstance(d, dict) and not d.get("skip"):
            per_item[item].append(d)
    out: dict[str, dict[str, bool]] = {}
    split: dict[str, int] = defaultdict(int)
    for item, labels in per_item.items():
        got: dict[str, bool] = {}
        for m in MEANINGS:
            values = {bool(d.get(m)) for d in labels if m not in NEW_IN_V2 or int(d.get("v") or 1) >= 2}
            if len(values) == 1:
                got[m] = values.pop()
            elif len(values) > 1:
                split[m] += 1
        out[item] = got
    return out, dict(split)


def score(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    """(label, answer) pairs -> counts, precision and recall (None where they can't be computed)."""
    tp = sum(1 for lab, ans in pairs if lab and ans)
    fp = sum(1 for lab, ans in pairs if not lab and ans)
    fn = sum(1 for lab, ans in pairs if lab and not ans)
    return {"lines": len(pairs), "positive": tp + fn, "tp": tp, "false_alarms": fp, "missed": fn,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "recall": round(tp / (tp + fn), 3) if tp + fn else None}


def verdict(meaning: str, rules: dict[str, Any], other: dict[str, Any]) -> str:
    """Whether `other` (the reading or the policy) may take this decision over from the rules, by the rule above."""
    if other["lines"] < MIN_LINES or other["positive"] < MIN_POSITIVE:
        return f"NOT ENOUGH LABELS ({other['lines']} lines, {other['positive']} positive; needs {MIN_LINES} and {MIN_POSITIVE})"
    if meaning in HIGH_IMPACT:
        ok = other["false_alarms"] <= rules["false_alarms"] and (other["recall"] or 0) >= (rules["recall"] or 0)
    else:
        ok = (other["precision"] or 0) >= (rules["precision"] or 0) and (other["recall"] or 0) >= (rules["recall"] or 0)
    return "MEETS THE RULE" if ok else "BELOW THE RULES"


def evaluate(db_path: Path) -> dict[str, Any]:
    os.environ["HEER_ENV_FILE"] = os.devnull
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    sys.path.insert(0, str(BACKEND))
    from app.services import message_reading as mr  # noqa: PLC0415  (after the copy is the database)

    con = sqlite3.connect(db_path)
    rows = con.execute("select item, labeller, data, call_id from team_labels where kind = 'reading' order by id").fetchall()
    labels, split = agreed_labels(rows)
    turns = con.execute("select id, call_id, role, text from transcript_turns order by call_id, id").fetchall()
    history: dict[int, list[dict]] = defaultdict(list)
    line_of: dict[int, tuple[int, list[dict], str]] = {}
    for tid, cid, role, text in turns:
        if role == "user":
            line_of[tid] = (cid, list(history[cid]), text or "")
        history[cid].append({"role": "assistant" if role == "agent" else "user", "content": text or ""})
    stored: dict[tuple[int, str], dict] = {}
    for cid, data in con.execute("select call_id, data from call_states"):  # (call_state.CallState.to_dict)
        try:
            state = json.loads(data) if isinstance(data, str) else data
        except (TypeError, ValueError):
            continue
        for line in (state or {}).get("messages") or []:
            msg = ((line or {}).get("reading") or {}).get("message") if isinstance(line, dict) else None
            if isinstance(msg, dict) and msg.get("text"):
                stored[(cid, msg["text"])] = msg
    pairs: dict[str, dict[str, dict[str, list]]] = {s: {k: defaultdict(list) for k in ("rules", "reading", "would")}
                                                   for s in ("held_out", "seen")}
    for item, got in labels.items():
        if not item.startswith("turn:") or int(item[5:]) not in line_of:
            continue
        cid, before, text = line_of[int(item[5:])]
        part = "seen" if cid in SEEN_CALLS else "held_out"
        rules = mr.rules_view(before, text)
        shadow = stored.get((cid, text)) or {}
        reading = shadow.get("reading")
        would = shadow.get("would") or {}
        for m, lab in got.items():
            if m in rules and rules[m] is not None:
                pairs[part]["rules"][m].append((lab, bool(rules[m])))
            if reading:
                pairs[part]["reading"][m].append((lab, bool(mr.decision(reading, m))))
            if m in would:
                pairs[part]["would"][m].append((lab, bool(would[m])))
    report: dict[str, Any] = {"labelled_lines": len(labels), "labellers_disagree": split, "parts": {}}
    for part, by in pairs.items():
        rep: dict[str, Any] = {}
        for m in MEANINGS:
            r = score(by["rules"][m]) if by["rules"][m] else None
            entry = {"rules": r}
            for who in ("reading", "would"):
                if by[who][m]:
                    s = score(by[who][m])
                    entry[who] = s
                    if r and part == "held_out":
                        s["verdict"] = verdict(m, r, s)
            rep[m] = entry
        report["parts"][part] = rep
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--json")
    args = ap.parse_args()
    copy = _copy(args.db)
    try:
        report = evaluate(copy)
    finally:
        shutil.rmtree(copy.parent, ignore_errors=True)
    if not report["labelled_lines"]:
        print("NOT MEASURED: no customer line is labelled yet (labelling page /review/labels).")
    for part, rep in report["parts"].items():
        print(f"\n== {part}")
        for m, e in rep.items():
            cells = []
            for who in ("rules", "reading", "would"):
                s = e.get(who)
                if s:
                    cells.append(f"{who}: P {s['precision']} R {s['recall']} (n {s['lines']}, false alarms "
                                 f"{s['false_alarms']}){' ' + s['verdict'] if s.get('verdict') else ''}")
            print(f"  {m:11} " + (" | ".join(cells) if cells else "NOT MEASURED"))
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
