"""Wave 4, S1: one repeatable measure of the customer's wait, with the interruptions next to it.

    python tools/speed_report.py --db <COPY of voice_agent.db> [--round baseline=109-112 --round end-of-turn=113-116]
                                 [--since 2026-12-07] [--json out.json]
    python tools/speed_report.py --live "D:\\GP3 Voice Agent\\backend\\data\\voice_agent.db" --round baseline=109-112

Free: no request, no key. It never reads the live database in place: --live copies it first through SQLite's backup
API into a temporary folder (the source is opened read-only) and removes the copy afterwards.

One column per round (--round name=call ids) or, with no round given, per release and AI model (from each call's
stamp). Per column:
- the wait from the end of the customer's voice to the first sound of her answer on the line: median, P95, longest;
- every step of that wait on its own (median / P95);
- the early start of the AI: how often it was used and each reason it was not;
- the filler ("हम्म", "जी") before the answer, and which request gave the first words;
- next to them what speed must never be bought with: replies cut, taken back or started again, customers who spoke
  again right after she began, lines lost;
- the AI requests and their cost per call.
A number nobody recorded says NOT MEASURED. Percentiles are nearest-rank, as tools/latency_path.py and reporting._pct.

Sources: calls.metrics ("speech_trace", "lines", "line_counts", "usage" and the call's counters) and calls.stamp.
Calls made before the speech trace was saved (before 6 Dec 2026) have only the wait (transcript_turns.heard_ms).
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

NM = "NOT MEASURED"
# Each step of the wait: (key, what it is, from, to) in the speech trace's own fields (ms from the call's start).
STAGES = (("end_wait", "wait to be sure they stopped", "voice_end_ms", "speech_end_ms"),
          ("final", "final transcript arrives", "speech_end_ms", "final_ms"),
          ("start", "her reply starts", "final_ms", "start_ms"),
          ("first_word", "AI's first words", "start_ms", "first_word_ms"),
          # phase 4 (14 Dec 2026): what that step is made of (calls from release 14 Dec on; older ones: NOT MEASURED)
          ("checks", "  inside it: the AI checks of their line", "start_ms", "checks_ms"),
          ("model", "  inside it: answering request, sent -> 1st word", "asked_ms", "first_word_ms"),
          ("to_voice", "words handed to the voice", "first_word_ms", "sent_ms"),
          ("first_audio", "voice's first sound", "sent_ms", "first_audio_ms"),
          ("on_line", "sound reaches the line", "first_audio_ms", "heard_from_ms"))
# The early start counted as used: its words were the answer (or were kept while the check ran).
EARLY_USED = ("used", "written during the check")
# A customer line that begins this soon after her answer starts: she most likely came in before they had finished.
SPOKE_AGAIN_MS = 1500
# Lines that are a real attempt to speak (not a "हाँ" while she talks, not a sound the noise gate dropped).
_REAL_LINES = ("answered", "joined", "false_start", "no_final", "unanswered", "quick_reply")
_LOST = ("no_final", "unanswered")


def pct(values: list[int], q: float) -> int | None:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]


def spread(values: list[int]) -> dict | str:
    """Median, P95 and the longest of the values, or NOT MEASURED."""
    if not values:
        return NM
    return {"n": len(values), "p50": pct(values, .5), "p95": pct(values, .95), "max": max(values)}


def copy_of(live: Path, folder: Path) -> Path:
    """A copy of the live database made through SQLite's backup API (a file copy can miss the -wal file)."""
    out = folder / "speed-report-copy.db"
    src = sqlite3.connect(f"file:{live.as_posix()}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(out)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return out


def parse_ids(text: str) -> set[int]:
    """'109-112,115' -> {109, 110, 111, 112, 115}."""
    ids: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        if hi < lo:
            raise ValueError(f"'{part}': the range runs backwards")
        ids.update(range(lo, hi + 1))
    if not ids:
        raise ValueError("no call ids given")
    return ids


def _json(text) -> dict:
    try:
        value = json.loads(text) if text else {}
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def read_calls(db: Path, since: str = "") -> list[dict]:
    """Every call that was answered, with its metrics, stamp and (for older calls) the waits of its turns."""
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        cols = {r[1] for r in con.execute("pragma table_info(calls)")}
        stamp = "stamp" if "stamp" in cols else "null"
        calls = []
        for cid, started, metrics, st in con.execute(
                f"select id, started_at, metrics, {stamp} from calls where metrics is not null order by id"):
            if str(started or "")[:10] < since:
                continue
            m, s = _json(metrics), _json(st)
            if not m:
                continue
            waits = [r[0] for r in con.execute(
                "select heard_ms from transcript_turns where call_id = ? and heard_ms is not null", (cid,))]
            calls.append({"id": cid, "day": str(started or "")[:10], "metrics": m, "stamp": s, "turn_waits": waits})
        return calls
    finally:
        con.close()


def column_of(call: dict) -> str:
    """The default column: the release and the AI model that made the call."""
    s = call["stamp"]
    if not s.get("release"):
        return "before stamps"
    name = f"{s['release']} / {s.get('ai_model') or 'model not recorded'}"
    on = s.get("switches")
    return f"{name} / {'+'.join(on)}" if on else name


def summarise(calls: list[dict]) -> dict:
    """The whole report of one column."""
    replies, waits, bases = [], [], Counter()
    early, first_from = Counter(), Counter()
    fillers = cut_making = cut_playing = spoke_again = with_trace = 0
    lines, counters, usage = Counter(), Counter(), Counter()
    kinds, releases, models, switches = Counter(), Counter(), Counter(), Counter()
    for call in calls:
        m, s = call["metrics"], call["stamp"]
        releases[s.get("release") or "not recorded"] += 1
        models[s.get("ai_model") or "not recorded"] += 1
        switches["+".join(s["switches"]) if s.get("switches") else ("none" if "switches" in s else "not recorded")] += 1
        trace = m.get("speech_trace")
        if isinstance(trace, list) and trace:
            with_trace += 1
            starts = sorted(int(ln["from_ms"]) for ln in m.get("lines") or []
                            if ln.get("what") in _REAL_LINES and ln.get("from_ms") is not None)
            for e in trace:
                if e.get("heard_ms") is not None:
                    waits.append(int(e["heard_ms"]))
                    bases["their voice" if e.get("voice_end_ms") is not None else "speech recognition's end"] += 1
                if e.get("cut"):
                    cut_making += 1
                    continue
                replies.append(e)
                early[e.get("early") or "not recorded"] += 1
                first_from[e.get("first_word_from") or "not recorded"] += 1
                if e.get("filler_ms") is not None:
                    fillers += 1
                if e.get("cut_playing"):
                    cut_playing += 1
                began = e.get("heard_from_ms")
                if began is not None and any(began < t <= began + SPOKE_AGAIN_MS for t in starts):
                    spoke_again += 1
        else:
            waits += [int(w) for w in call["turn_waits"]]
        for what, n in (m.get("line_counts") or {}).items():
            lines[what] += int(n)
        for key in ("barge_ins", "replies_held", "false_starts", "kept_going", "background_ignored", "noise_ignored"):
            if isinstance(m.get(key), int):
                counters[key] += m[key]
        if isinstance(m.get("discarded"), list):
            counters["discarded"] += len(m["discarded"])
        u = m.get("usage") if isinstance(m.get("usage"), dict) else {}
        if u:
            usage["calls"] += 1
            for key in ("ai_requests", "ai_stopped", "ai_failed", "input_tokens", "cached_tokens", "output_tokens",
                        "voice_chars"):
                usage[key] += int(u.get(key) or 0)
            usage["ai_usd_millionths"] += int(round(float(u.get("ai_usd") or 0) * 1_000_000))
            usage["stt_sec"] += int(round(float(u.get("stt_sec") or 0)))
            for kind, n in (u.get("by_kind") or {}).items():
                kinds[kind] += int(n)

    stages = {}
    for key, _label, a, b in STAGES:
        stages[key] = spread([int(e[b]) - int(e[a]) for e in replies if e.get(a) is not None and e.get(b) is not None])
    n = len(replies)
    measured = bool(with_trace)
    used = sum(early[k] for k in EARLY_USED)
    total_lines = sum(lines.values())
    out = {
        "calls": len(calls), "call_ids": [c["id"] for c in calls], "calls_with_steps": with_trace,
        "releases": dict(releases), "ai_models": dict(models), "switches_on": dict(switches),
        "wait": spread(waits), "wait_measured_from": dict(bases) or NM,
        "replies": n if measured else NM, "stages": stages if measured else {k: NM for k, *_ in STAGES},
        "early": ({"used": used, "of": n, "by_outcome": dict(early.most_common())} if measured else NM),
        "first_words_from": dict(first_from.most_common()) if measured else NM,
        "fillers": {"played": fillers, "of": n} if measured else NM,
        "interruptions": {
            "replies_cut_while_being_made": cut_making if measured else NM,
            "replies_cut_while_playing": cut_playing if measured else NM,
            "they_spoke_again_right_after_she_began": spoke_again if measured else NM,
            "replies_taken_back": counters["replies_held"] if "replies_held" in counters else NM,
            "replies_started_again_after_a_short_sound": counters["false_starts"] if "false_starts" in counters else NM,
            "interruptions_by_the_customer": counters["barge_ins"] if "barge_ins" in counters else NM,
            "customer_lines": total_lines if lines else NM,
            "lines_lost": sum(lines[k] for k in _LOST) if lines else NM,
            "lines_by_outcome": dict(lines.most_common()) if lines else NM,
            "sounds_not_answered": counters["discarded"] if "discarded" in counters else NM,
        },
        "ai": NM,
    }
    if usage["calls"]:
        c = usage["calls"]
        out["ai"] = {
            "calls": c, "requests_per_call": round(usage["ai_requests"] / c, 1),
            "reply_requests_per_call": round(kinds["reply"] / c, 1),
            "requests_stopped_early_per_call": round(usage["ai_stopped"] / c, 1), "failed": usage["ai_failed"],
            "cached_share": round(usage["cached_tokens"] / usage["input_tokens"], 3) if usage["input_tokens"] else NM,
            "input_tokens_per_request": (round(usage["input_tokens"] / usage["ai_requests"])
                                         if usage["ai_requests"] else NM),
            "usd_per_call": round(usage["ai_usd_millionths"] / 1_000_000 / c, 4),
            "voice_characters_per_call": round(usage["voice_chars"] / c),
            "speech_recognition_minutes_per_call": round(usage["stt_sec"] / 60 / c, 1),
            "by_kind": dict(kinds.most_common()),
        }
    return out


def build(calls: list[dict], rounds: list[tuple[str, set[int]]]) -> dict[str, dict]:
    """Column name -> its report. A call id named in a round and absent from the database is an error, not a blank."""
    columns: dict[str, list[dict]] = {}
    if rounds:
        by_id = {c["id"]: c for c in calls}
        for name, ids in rounds:
            missing = sorted(ids - set(by_id))
            if missing:
                raise ValueError(f"round '{name}': no answered call with id {', '.join(map(str, missing))} in this copy")
            columns[name] = [by_id[i] for i in sorted(ids)]
    else:
        for call in calls:
            columns.setdefault(column_of(call), []).append(call)
    return {name: summarise(group) for name, group in columns.items()}


def _sec(ms) -> str:
    return "-" if ms is None else f"{ms / 1000:.2f}"


def _spread_cells(value) -> str:
    return NM if value == NM else f"{_sec(value['p50'])} / {_sec(value['p95'])} / {_sec(value['max'])}"


def _count(value, of=None) -> str:
    if value == NM:
        return NM
    if of in (None, NM, 0):
        return str(value)
    return f"{value} of {of} ({100 * value / of:.0f}%)"


def render(report: dict[str, dict]) -> str:
    names = list(report)
    width = max([26] + [len(n) + 2 for n in names])
    rows: list[tuple[str, list[str]]] = []

    def row(label: str, cells: list[str]) -> None:
        rows.append((label, cells))

    cols = [report[n] for n in names]
    row("calls (ids)", [f"{c['calls']} ({_ids(c['call_ids'])})" for c in cols])
    row("release", [", ".join(c["releases"]) for c in cols])
    row("AI model", [", ".join(c["ai_models"]) for c in cols])
    row("switches on", [", ".join(c["switches_on"]) for c in cols])
    row("", [""] * len(cols))
    row("THE WAIT, seconds (median / P95 / longest)", [""] * len(cols))
    row("  their voice ends -> her answer", [_spread_cells(c["wait"]) for c in cols])
    row("  answers measured", [NM if c["wait"] == NM else str(c["wait"]["n"]) for c in cols])
    row("", [""] * len(cols))
    row("EACH STEP on its own, seconds (median / P95 / longest)", [""] * len(cols))
    for key, label, _a, _b in STAGES:
        row(f"  {label}", [_spread_cells(c["stages"][key]) for c in cols])
    row("", [""] * len(cols))
    row("THE AI'S EARLY START", [""] * len(cols))
    row("  used", [NM if c["early"] == NM else _count(c["early"]["used"], c["early"]["of"]) for c in cols])
    outcomes = sorted({k for c in cols if c["early"] != NM for k in c["early"]["by_outcome"]},
                      key=lambda k: -max(c["early"]["by_outcome"].get(k, 0) for c in cols if c["early"] != NM))
    for k in outcomes:
        row(f"    {k}", [NM if c["early"] == NM else str(c["early"]["by_outcome"].get(k, 0)) for c in cols])
    row("  a filler played first", [NM if c["fillers"] == NM else _count(c["fillers"]["played"], c["fillers"]["of"])
                                   for c in cols])
    sources = sorted({k for c in cols if c["first_words_from"] != NM for k in c["first_words_from"]})
    for k in sources:
        row(f"  first words from: {k}", [NM if c["first_words_from"] == NM else str(c["first_words_from"].get(k, 0))
                                         for c in cols])
    row("", [""] * len(cols))
    row("WHAT SPEED MUST NOT COST", [""] * len(cols))
    labels = (("they_spoke_again_right_after_she_began", f"  they spoke again within {SPOKE_AGAIN_MS / 1000:g} s of her start", "replies"),
              ("replies_cut_while_being_made", "  reply cut before it was heard", None),
              ("replies_cut_while_playing", "  reply cut while playing", "replies"),
              ("replies_taken_back", "  reply taken back (they went on)", None),
              ("replies_started_again_after_a_short_sound", "  reply started again after a short sound", None),
              ("interruptions_by_the_customer", "  times the customer cut in", None),
              ("lines_lost", "  customer lines lost", "lines"),
              ("sounds_not_answered", "  sounds not answered (noise, background)", None))
    for key, label, of in labels:
        cells = []
        for c in cols:
            i = c["interruptions"]
            base = c["replies"] if of == "replies" else i["customer_lines"] if of == "lines" else None
            cells.append(_count(i[key], base))
        row(label, cells)
    row("", [""] * len(cols))
    row("THE AI, per call", [""] * len(cols))
    for key, label in (("reply_requests_per_call", "  reply requests"), ("requests_stopped_early_per_call", "  requests stopped early"),
                       ("input_tokens_per_request", "  input tokens per request"), ("cached_share", "  share of input from the cache"),
                       ("usd_per_call", "  AI cost, US$"), ("voice_characters_per_call", "  voice characters"),
                       ("speech_recognition_minutes_per_call", "  speech recognition minutes")):
        row(label, [NM if c["ai"] == NM else str(c["ai"][key]) for c in cols])

    left = max(len(label) for label, _ in rows) + 2
    head = " " * left + "".join(f"{n:<{width}}" for n in names)
    out = [head.rstrip()]
    for label, cells in rows:
        out.append((f"{label:<{left}}" + "".join(f"{cell:<{width}}" for cell in cells)).rstrip())
    return "\n".join(out)


def _ids(ids: list[int]) -> str:
    """[109, 110, 111, 112, 115] -> '109-112, 115'."""
    parts, i = [], 0
    while i < len(ids):
        j = i
        while j + 1 < len(ids) and ids[j + 1] == ids[j] + 1:
            j += 1
        parts.append(str(ids[i]) if i == j else f"{ids[i]}-{ids[j]}")
        i = j + 1
    return ", ".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", type=Path, help="a COPY of voice_agent.db")
    ap.add_argument("--live", type=Path, help="the live voice_agent.db: copied first, read from the copy")
    ap.add_argument("--round", action="append", default=[], metavar="NAME=IDS",
                    help="one column: a name and its call ids, e.g. baseline=109-112 (repeat for more)")
    ap.add_argument("--since", default="", help="only calls from this day on (YYYY-MM-DD)")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    if bool(args.db) == bool(args.live):
        ap.error("give exactly one of --db (a copy) or --live (the live file, copied first)")
    try:
        rounds = []
        for item in args.round:
            name, sep, ids = item.partition("=")
            if not sep or not name.strip():
                raise ValueError(f"--round {item}: write it as name=ids, for example baseline=109-112")
            rounds.append((name.strip(), parse_ids(ids)))
        with tempfile.TemporaryDirectory(prefix="heer-speed-") as tmp:
            db = copy_of(args.live, Path(tmp)) if args.live else args.db
            if not db.is_file():
                raise ValueError(f"no database at {db}")
            report = build(read_calls(db, args.since), rounds)
    except (ValueError, sqlite3.Error) as exc:
        print(f"speed report: {exc}", file=sys.stderr)
        return 2
    if not report:
        print("speed report: no answered call in this selection")
        return 1
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    print(render(report))
    if args.json:
        args.json.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
