"""S2-4: where the time between the customer's last word and Tara's first word goes: P50 / P95 / P99 per step.

    python tools/latency_path.py --logs <folder with COPIES of data/logs/backend.log*> [--db <COPY of voice_agent.db>]
                                 [--since 2026-12-01] [--json out.json]

Free; reads copies only. Sources, all in ms after the customer's voice ended (or speech recognition's end of speech when
our audio missed the voice):
- the "timing on <call>, turn N" line the session logs for every answered turn (session._log_turn_timing);
- calls.metrics["speech_trace"] (roadmap B1; saved by releases from D1 on: the live release before that saves none);
- transcript_turns.heard_ms (the wait the dashboard shows) as a cross-check.

Steps (cumulative, from the voice end): speech end -> final transcript -> reply start -> AI first token -> words sent to the
voice -> first voice audio -> first audio heard. And each step's own share (the difference from the step before).
A step with no data says NOT MEASURED. Nearest-rank percentiles, as reporting._pct.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

STEPS = (("speech_end", "speech end"), ("final", "final transcript"), ("reply_start", "reply start"),
         ("first_token", "AI first token"), ("to_voice", "words sent to the voice"), ("first_audio", "first voice audio"),
         ("heard", "first audio heard"))
_LINE = re.compile(r"^(?P<day>\d{4}-\d\d-\d\d) [\d:,]+ INFO session: timing on (?P<call>\w+), turn (?P<turn>\d+) "
                   r"\(ms after (?P<base>[^)]*)\): speech end (?P<speech_end>-?\d+|-), final (?P<final>-?\d+|-), "
                   r"reply start (?P<reply_start>-?\d+|-), first word (?P<first_token>-?\d+|-)(?: \((?P<source>[^)]*)\))?, "
                   r"words to voice (?P<to_voice>-?\d+|-), first audio (?P<first_audio>-?\d+|-), heard from (?P<heard>-?\d+|-)")
_TRACE = {"speech_end": "speech_end_ms", "final": "final_ms", "reply_start": "start_ms", "first_token": "first_word_ms",
          "to_voice": "sent_ms", "first_audio": "first_audio_ms", "heard": "heard_from_ms"}


def pct(values: list[int], q: float) -> int | None:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]


def from_logs(folder: Path) -> list[dict]:
    turns, seen = [], set()
    for path in sorted(folder.glob("backend.log*")):
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _LINE.match(raw)
            if not m or (m["call"], m["turn"]) in seen:
                continue
            seen.add((m["call"], m["turn"]))
            t = {"day": m["day"], "call": m["call"], "turn": int(m["turn"]), "source": "log",
                 "base": "voice" if "voice" in m["base"] else "speech end"}
            for key, _ in STEPS:
                t[key] = None if m[key] in (None, "-") else int(m[key])
            turns.append(t)
    return turns


def from_db(db: Path, known: set[tuple[str, int]]) -> tuple[list[dict], list[int]]:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    turns = []
    for uuid, started, metrics in con.execute("select uuid, started_at, metrics from calls where metrics is not null"):
        try:
            trace = (json.loads(metrics) or {}).get("speech_trace") or []
        except (TypeError, ValueError):
            continue
        for e in trace:
            if (uuid, e.get("turn")) in known or e.get("cut"):
                continue
            base = e.get("voice_end_ms") or e.get("speech_end_ms")
            if base is None:
                continue
            t = {"day": str(started or "")[:10], "call": uuid, "turn": e.get("turn"), "source": "speech_trace",
                 "base": "voice" if e.get("voice_end_ms") else "speech end"}
            for key, field in _TRACE.items():
                t[key] = None if e.get(field) is None else int(e[field]) - int(base)
            turns.append(t)
    heard = [r[0] for r in con.execute("select heard_ms from transcript_turns where heard_ms is not null")]
    return turns, heard


def summarise(turns: list[dict]) -> dict:
    out: dict = {"turns": len(turns), "cumulative": {}, "own_share": {}}
    prev = None
    for key, label in STEPS:
        vals = [t[key] for t in turns if t[key] is not None]
        out["cumulative"][label] = ({"n": len(vals), "p50": pct(vals, .5), "p95": pct(vals, .95), "p99": pct(vals, .99)}
                                    if vals else "NOT MEASURED")
        if prev is not None:
            diffs = [t[key] - t[prev] for t in turns if t[key] is not None and t[prev] is not None]
            out["own_share"][label] = ({"n": len(diffs), "p50": pct(diffs, .5), "p95": pct(diffs, .95),
                                        "p99": pct(diffs, .99)} if diffs else "NOT MEASURED")
        prev = key
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs", type=Path)
    ap.add_argument("--db", type=Path)
    ap.add_argument("--since", default="")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    turns = from_logs(args.logs) if args.logs else []
    heard: list[int] = []
    if args.db:
        more, heard = from_db(args.db, {(t["call"], t["turn"]) for t in turns})
        turns += more
    turns = [t for t in turns if t["day"] >= args.since]
    report = {"all": summarise(turns),
              "by_day": {d: summarise([t for t in turns if t["day"] == d]) for d in sorted({t["day"] for t in turns})},
              "dashboard_heard_ms": ({"n": len(heard), "p50": pct(heard, .5), "p95": pct(heard, .95), "p99": pct(heard, .99)}
                                     if heard else "NOT MEASURED"),
              "sources": dict(sorted({s: sum(t["source"] == s for t in turns) for s in ("log", "speech_trace")}.items()))}
    print(f"{len(turns)} answered turns ({report['sources']})")
    print(f"{'step (ms after their voice ended)':34} {'n':>5} {'P50':>6} {'P95':>6} {'P99':>6}   own share P50/P95")
    for _, label in STEPS:
        c = report["all"]["cumulative"][label]
        o = report["all"]["own_share"].get(label)
        own = "" if o is None else ("NOT MEASURED" if o == "NOT MEASURED" else f"{o['p50']}/{o['p95']}")
        if c == "NOT MEASURED":
            print(f"{label:34} NOT MEASURED")
        else:
            print(f"{label:34} {c['n']:>5} {c['p50']:>6} {c['p95']:>6} {c['p99']:>6}   {own}")
    if args.json:
        args.json.write_text(json.dumps(report, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
