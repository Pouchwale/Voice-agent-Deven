"""Baseline report: what the system's own records say, so every fix has a measured before and after (read-only).

It never writes to live data. The database is read through a snapshot made with SQLite's backup API from a read-only
(mode=ro) connection; the log files are only read. It imports nothing from the app, so it can run beside a live backend
without loading its settings, touching its database or adding to its log.

What it measures (finding IDs from the 2026-12-02 audit):
  L-2   the reply wait per stage, from the `timing on <call>, turn N` log lines (the customer's voice ends -> her answer
        is heard), next to the dashboard's stored latency_ms for the same calls (which starts at the speech service's
        end-of-speech event, about 0.65 s later)
  T-1   backend up-time in calling hours: while it runs, the log gets a line at least every 10 minutes (the inbound
        call-record sync), so a gap of more than --gap-min minutes inside calling hours counts as down (deliberate
        stops count too)
  S-2   final transcripts thrown away as near-silent, every one of 3 or more words listed
  N-8   calls that ended in an error after the customer had spoken, and what the call page names as the cause
  T-2   dial attempts lost because the phone provider could not be reached
  N-3   reply-guard replacements by kind
  T-12  outbound calls started outside today's calling window, split into "Call now" and campaign calls
  T-9   the silence after her goodbye: "session X ending: agent_ended" -> the provider's hang-up webhook
and alongside: replies taken back because the customer went on talking, second AI requests, early replies, fillers.

From backend/:
  python tools/baseline_report.py --data-dir data --since 2026-11-24
  python tools/baseline_report.py --db data/voice_agent.db --log data/logs/backend.log --since 2026-11-14 \
      --until "2026-12-02 16:05" --out ../baseline
Writes report.json and report.md to --out (default: <data-dir>/reports/baseline-<date>-<time>, inside the data folder
that git ignores: the report lists words customers said).
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))  # the PC's clock and the log's timestamps (no tzdata needed)
DEFAULT_WINDOW = (time(9, 30), time(19, 30))    # the calling window used for up-time (README §2)
TARGET_MS = 1500                                # the README's reply target

_TS = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:,(\d{1,6}))?")
_TIMING = re.compile(
    r"timing on (\w+), turn (\d+) \(ms after (their voice ended|speech end)\): speech end (-?\d+|-), final (-?\d+|-), "
    r"reply start (-?\d+|-), first word (-?\d+|-) \(([^)]*)\), words to voice (-?\d+|-), first audio (-?\d+|-), "
    r"heard from (-?\d+|-), filler (-?\d+|-)(?:; early reply (.*?), voice socket (\w+))?")
_HELD = re.compile(r"reply held on \w+")
_HEDGE = re.compile(r"a second request races the first")
_NEAR_SILENT = re.compile(r"near-silent speech ignored on (\w+) \(level (\d+)\): (.*)$")
_NOISE = re.compile(r"no voice behind it on \w+ \(")
_ENDING = re.compile(r"session (\w+) ending: agent_ended")
_HANGUP = re.compile(r"hangup webhook (\w+): .*?'HangupCauseCode': '(\d+)'")
_READ_WAIT = re.compile(r"message read on \w+, waited ([\d.]+) s")
_UNREACHABLE = re.compile(r"could not be reached \((\w+)\)")
_STAGES = ("speech_end", "final", "reply_start", "first_word", "to_voice", "first_audio", "heard", "filler")


# ------------------------------------------------------------------ small helpers
def pct(values, p: float) -> int | None:
    """Percentile with linear interpolation between the two nearest ranks (rounded to whole ms)."""
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * p / 100
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo))


def spread(values) -> dict:
    v = [x for x in values if x is not None]
    return {"n": len(v), "p50": pct(v, 50), "p90": pct(v, 90), "p95": pct(v, 95), "p99": pct(v, 99),
            "max": max(v) if v else None}


def _seconds(ms_values: list[int]) -> dict:
    """n, P50 and max of durations given in ms, reported in seconds."""
    s = spread(ms_values)
    return {"n": s["n"], "p50": None if s["p50"] is None else round(s["p50"] / 1000, 2),
            "max": None if s["max"] is None else round(s["max"] / 1000, 2)}


def parse_when(text: str | None, *, end_of_day: bool = False) -> datetime | None:
    """'2026-11-24' (midnight, or the next midnight for an end) or '2026-11-24 16:05[:00]', local (IST) time."""
    if not text:
        return None
    text = text.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    day = datetime.strptime(text, "%Y-%m-%d")
    return day + timedelta(days=1) if end_of_day else day


def utc_to_local(stamp: str | None) -> datetime | None:
    """A stored UTC timestamp ('2026-12-01T11:56:27.109Z') as naive IST, like the log's own clock."""
    if not stamp:
        return None
    s = str(stamp).strip().replace("Z", "+00:00")
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(IST).replace(tzinfo=None)


def parse_window(text: str) -> tuple[time, time]:
    start, end = (time.fromisoformat(x.strip()) for x in text.split("-"))
    return start, end


def in_window(t: time, window: tuple[time, time]) -> bool:
    start, end = window
    return start <= t <= end if start <= end else (t >= start or t <= end)


# ------------------------------------------------------------------ inputs
def log_files(log: Path) -> list[Path]:
    """backend.log and its rotated files (backend.log.1 is the newest of those), oldest first."""
    rotated = []
    for p in log.parent.glob(log.name + ".*"):
        suffix = p.name[len(log.name) + 1:]
        if suffix.isdigit():
            rotated.append((int(suffix), p))
    return [p for _, p in sorted(rotated, reverse=True)] + ([log] if log.exists() else [])


def snapshot(db_path: Path, dest: Path) -> Path:
    """A consistent copy of the live database (WAL included) taken through a read-only connection."""
    src = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return dest


# ------------------------------------------------------------------ the log
@dataclass
class LogFacts:
    times: list[datetime] = field(default_factory=list)
    timing: list[dict] = field(default_factory=list)
    held: Counter = field(default_factory=Counter)
    hedges: int = 0
    discards: list[dict] = field(default_factory=list)
    noise_ignored: int = 0
    read_waits: list[float] = field(default_factory=list)
    end_gaps: list[dict] = field(default_factory=list)


def read_log(files: list[Path], since: datetime, until: datetime) -> LogFacts:
    facts = LogFacts()
    endings: dict[str, datetime] = {}
    for path in files:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = _TS.match(line)
                if not m:
                    continue
                t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
                if m.group(2):
                    t += timedelta(milliseconds=int(m.group(2)[:3].ljust(3, "0")))
                if t < since or t >= until:
                    continue
                facts.times.append(t)
                if (tm := _TIMING.search(line)) is not None:
                    g = tm.groups()
                    vals = [None if x == "-" else int(x) for x in (g[3], g[4], g[5], g[6], g[8], g[9], g[10], g[11])]
                    row = dict(zip(_STAGES, vals))
                    row.update(day=t.date().isoformat(), call=g[0], base=g[2], source=g[7].strip(),
                               early=(g[12] or "").strip(), socket=g[13] or "")
                    facts.timing.append(row)
                elif _HELD.search(line):
                    facts.held[t.date().isoformat()] += 1
                elif _HEDGE.search(line):
                    facts.hedges += 1
                elif (dm := _NEAR_SILENT.search(line.rstrip("\n"))) is not None:
                    facts.discards.append({"at": t.isoformat(sep=" ", timespec="seconds"), "level": int(dm.group(2)),
                                           "text": dm.group(3).strip(), "words": len(dm.group(3).split())})
                elif _NOISE.search(line):
                    facts.noise_ignored += 1
                elif (rm := _READ_WAIT.search(line)) is not None:
                    facts.read_waits.append(float(rm.group(1)))
                elif (em := _ENDING.search(line)) is not None:
                    endings[em.group(1)] = t
                elif (hm := _HANGUP.search(line)) is not None and hm.group(1) in endings:
                    facts.end_gaps.append({"seconds": round((t - endings.pop(hm.group(1))).total_seconds(), 3),
                                           "code": hm.group(2)})
    facts.times.sort()
    return facts


def latency(rows: list[dict]) -> dict:
    """Per-stage spreads (cumulative ms after the customer's voice ended) and the time each step itself took."""
    def step(a: str, b: str, only=None) -> list[int]:
        return [r[b] - r[a] for r in rows if r[a] is not None and r[b] is not None and (only is None or only(r))]

    first_sound = [min(x for x in (r["filler"], r["heard"]) if x is not None) for r in rows
                   if r["filler"] is not None or r["heard"] is not None]
    heard = [r["heard"] for r in rows if r["heard"] is not None]
    by_day = defaultdict(list)
    for r in rows:
        if r["heard"] is not None:
            by_day[r["day"]].append(r["heard"])
    early = Counter(r["early"] or "-" for r in rows)
    return {
        "turns": len(rows),
        "calls": len({r["call"] for r in rows}),
        "cumulative": {s: spread(r[s] for r in rows) for s in _STAGES},
        "steps": {
            "final_to_reply_start": spread(step("final", "reply_start")),
            "reply_start_to_first_word (fresh request)": spread(step("reply_start", "first_word",
                                                                     lambda r: r["source"].startswith("request"))),
            "first_word_to_voice": spread(step("first_word", "to_voice")),
            "voice_to_first_audio": spread(step("to_voice", "first_audio")),
            "first_audio_to_heard": spread(step("first_audio", "heard")),
        },
        "first_sound": spread(first_sound),
        "heard": spread(heard),
        "share_heard_under_target": round(sum(h < TARGET_MS for h in heard) / len(heard) * 100, 1) if heard else None,
        "heard_by_day": {d: {"n": len(v), "p50": pct(v, 50), "p95": pct(v, 95)} for d, v in sorted(by_day.items())},
        "first_word_from": dict(Counter(r["source"] for r in rows)),
        "fillers_played": sum(r["filler"] is not None for r in rows),
        "early_reply": dict(early),
    }


def uptime(times: list[datetime], since: datetime, until: datetime, window: tuple[time, time],
           gap_min: float = 15.0) -> dict:
    """Hours the backend was up inside the calling window, day by day. A gap of more than gap_min minutes between two
    log lines counts as down; so does the time from the last line to `until` (the backend writes at least every 10 min)."""
    gap = timedelta(minutes=gap_min)
    stamps = [t for t in times if since <= t < until] + [until]
    total: dict[date, float] = {}
    down: dict[date, float] = defaultdict(float)

    def span(day: date) -> tuple[datetime, datetime]:
        a = datetime.combine(day, window[0])
        b = datetime.combine(day, window[1])
        return max(a, since), min(b, until)

    day = since.date()
    while day <= until.date():
        a, b = span(day)
        if b > a:
            total[day] = (b - a).total_seconds()
        day += timedelta(days=1)
    for prev, t in zip(stamps, stamps[1:]):
        if t - prev <= gap:
            continue
        day = prev.date()
        while day <= t.date():
            a, b = span(day)
            lo, hi = max(a, prev), min(b, t)
            if hi > lo:
                down[day] += (hi - lo).total_seconds()
            day += timedelta(days=1)
    tot, dn = sum(total.values()), sum(down.values())
    return {
        "window": f"{window[0].strftime('%H:%M')}-{window[1].strftime('%H:%M')}",
        "calling_hours": round(tot / 3600, 1),
        "down_hours": round(dn / 3600, 1),
        "up_share": round((1 - dn / tot) * 100) if tot else None,
        "by_day": {d.isoformat(): {"hours": round(total[d] / 3600, 1), "down": round(down[d] / 3600, 1)}
                   for d in sorted(total)},
    }


# ------------------------------------------------------------------ the database
def _settings(conn) -> dict:
    try:
        row = conn.execute("SELECT data FROM agent_settings ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row and row[0] else {}
    except (sqlite3.Error, ValueError):
        return {}


def _metrics(raw) -> dict:
    if not raw:
        return {}
    try:
        m = json.loads(raw) if isinstance(raw, str) else dict(raw)
        return m if isinstance(m, dict) else {}
    except (ValueError, TypeError):
        return {}


def db_facts(conn, since: datetime, until: datetime) -> dict:
    conn.row_factory = sqlite3.Row
    calls = [c for c in conn.execute("SELECT * FROM calls ORDER BY id").fetchall()
             if (t := utc_to_local(c["created_at"])) is not None and since <= t < until]
    ids = {c["id"] for c in calls}
    kpi = [r[1] for r in conn.execute(
        "SELECT call_id, latency_ms FROM transcript_turns WHERE role='agent' AND latency_ms IS NOT NULL").fetchall()
        if r[0] in ids]
    # heard_ms: the new per-turn wait (voice end -> answer heard), in databases that have the new column
    has_heard = "heard_ms" in {r[1] for r in conn.execute("PRAGMA table_info(transcript_turns)").fetchall()}
    heard = [r[1] for r in conn.execute(
        "SELECT call_id, heard_ms FROM transcript_turns WHERE role='agent' AND heard_ms IS NOT NULL").fetchall()
        if r[0] in ids] if has_heard else []
    cfg = _settings(conn)
    window = parse_window(f"{cfg.get('call_window_start') or '00:00'}-{cfg.get('call_window_end') or '23:59'}")
    phone = [c for c in calls if c["channel"] == "phone"]
    outside = {"call_now": 0, "campaign": 0}
    for c in phone:
        started = utc_to_local(c["started_at"] or c["created_at"])
        if c["direction"] == "outbound" and started is not None and not in_window(started.time(), window):
            outside["campaign" if c["campaign_id"] else "call_now"] += 1
    unreachable = Counter(m.group(1) for c in phone if c["error"] and (m := _UNREACHABLE.search(c["error"])))
    errored_after_words, causes, guard = 0, Counter(), Counter()
    background = noise = 0
    for c in phone:
        m = _metrics(c["metrics"])
        if c["end_reason"] == "error" and (m.get("user_words") or 0) > 0:
            errored_after_words += 1
            causes[(c["error"] or "(no reason written on the call)")[:80]] += 1
        for event in m.get("guard") or []:
            if isinstance(event, dict):
                guard[str(event.get("kind") or "?")] += 1
        background += int(m.get("background_ignored") or 0)
        noise += int(m.get("noise_ignored") or 0)
    answered = [c for c in phone if c["answered_at"]]
    return {
        "calls": len(calls),
        "phone_by_direction": dict(Counter(c["direction"] for c in phone)),
        "answered_phone_calls": len(answered),
        "end_reasons": dict(Counter(c["end_reason"] for c in phone).most_common()),
        "dashboard_latency": {**spread(kpi), "share_under_target": round(sum(x < TARGET_MS for x in kpi) / len(kpi) * 100, 1)
                              if kpi else None},
        "dashboard_wait": {**spread(heard), "share_under_target": round(sum(x < TARGET_MS for x in heard) / len(heard) * 100, 1)
                           if heard else None, "recorded": has_heard},
        "calling_window_now": f"{window[0].strftime('%H:%M')}-{window[1].strftime('%H:%M')}",
        "outbound_outside_window": outside,
        "dial_unreachable": {"total": sum(unreachable.values()), "by_error": dict(unreachable)},
        "error_after_customer_spoke": {"total": errored_after_words, "causes": dict(causes.most_common())},
        "guard_replacements": dict(guard.most_common()),
        "metrics_background_ignored": background,
        "metrics_noise_ignored": noise,
    }


# ------------------------------------------------------------------ the report
def build(db: Path | None, logs: list[Path], since: datetime, until: datetime,
          window: tuple[time, time] | None = None, gap_min: float = 15.0) -> dict:
    """window: calling hours for up-time; None = the window in the measured install's Settings (else 09:30-19:30)."""
    facts = read_log(logs, since, until)
    database = None
    if db is not None:
        with tempfile.TemporaryDirectory(prefix="baseline_") as tmp:
            conn = sqlite3.connect(str(snapshot(db, Path(tmp) / "snapshot.db")))
            try:
                database = db_facts(conn, since, until)
            finally:
                conn.close()
    if window is None:
        window = parse_window(database["calling_window_now"]) if database else DEFAULT_WINDOW
    report: dict = {
        "generated": datetime.now(IST).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds"),
        "period": {"since": since.isoformat(sep=" "), "until": until.isoformat(sep=" ")},
        "sources": {"db": str(db) if db else None, "logs": [str(p) for p in logs]},
        "latency": latency(facts.timing),
        "uptime": uptime(facts.times, since, until, window, gap_min),
        "replies_taken_back": {"total": sum(facts.held.values()), "by_day": dict(sorted(facts.held.items()))},
        "second_ai_requests": facts.hedges,
        "message_read_waits_s": _seconds([round(w * 1000) for w in facts.read_waits]),
        "discarded_as_near_silent": {
            "total": len(facts.discards),
            "three_words_or_more": [d for d in facts.discards if d["words"] >= 3],
            "by_day": dict(sorted(Counter(d["at"][:10] for d in facts.discards).items())),
        },
        "noise_ignored": facts.noise_ignored,
        "silence_after_goodbye_s": _seconds([round(g["seconds"] * 1000) for g in facts.end_gaps]),
    }
    if database is not None:
        report["database"] = database
    return report


def _ms(v) -> str:
    return "–" if v is None else f"{v:,} ms"


def markdown(r: dict) -> str:
    lat, up, db = r["latency"], r["uptime"], r.get("database") or {}
    heard, dash, wait = lat["heard"], db.get("dashboard_latency") or {}, db.get("dashboard_wait") or {}
    held = r["replies_taken_back"]["total"]
    disc = r["discarded_as_near_silent"]
    gaps = r["silence_after_goodbye_s"]
    rows = [
        ("L-2", "Her answer heard after the customer's voice ends (P50 / P95)",
         f"{_ms(heard['p50'])} / {_ms(heard['p95'])} (n={heard['n']})"),
        ("L-2", "Dashboard's stored latency, same calls (P50 / P95)",
         f"{_ms(dash.get('p50'))} / {_ms(dash.get('p95'))} (n={dash.get('n', 0)})" if db else "no database given"),
        ("L-2", "Turns answered under 1.5 s: real / dashboard",
         f"{lat['share_heard_under_target']}% / {dash.get('share_under_target')}%"),
        ("L-2", "Dashboard's new wait (heard_ms): P50 / P95",
         (f"{_ms(wait.get('p50'))} / {_ms(wait.get('p95'))} (n={wait.get('n', 0)})" if wait.get("n")
          else "not recorded yet" if db else "no database given")),
        ("T-1", f"Backend up in calling hours ({up['window']})",
         f"{up['up_share']}% ({round(up['calling_hours'] - up['down_hours'], 1)} of {up['calling_hours']} h)"),
        ("S-2", "Final transcripts discarded as near-silent (3+ words)",
         f"{disc['total']} ({len(disc['three_words_or_more'])})"),
        ("N-8", "Calls ended by an error after the customer spoke",
         str((db.get("error_after_customer_spoke") or {}).get("total", "–"))),
        ("T-2", "Dial attempts lost: provider could not be reached",
         str((db.get("dial_unreachable") or {}).get("total", "–"))),
        ("N-3", "Reply-guard replacements by kind",
         ", ".join(f"{k} {v}" for k, v in (db.get("guard_replacements") or {}).items()) or "none"),
        ("T-12", f"Outbound calls outside today's window ({db.get('calling_window_now', '–')}): Call now / campaign",
         " / ".join(str((db.get("outbound_outside_window") or {}).get(k, "–")) for k in ("call_now", "campaign"))),
        ("T-9", "Silence after her goodbye (P50 / max)",
         f"{gaps['p50']} s / {gaps['max']} s (n={gaps['n']})" if gaps["n"] else "–"),
        ("S-8", "Replies taken back because the customer went on", str(held)),
        ("L-3", "Second AI requests sent / turns where it gave the first word",
         f"{r['second_ai_requests']} / {lat['first_word_from'].get('request 2', 0)}"),
    ]
    out = [f"# Baseline report · {r['period']['since']} to {r['period']['until']}", "",
           f"Generated {r['generated']} by `tools/baseline_report.py` (read-only). Database: "
           f"{r['sources']['db'] or 'not given'}. Log files: {len(r['sources']['logs'])}.", "",
           "| Finding | Measured | Value |", "|---|---|---|"]
    out += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    out += ["", f"## Reply wait per stage (cumulative ms after the voice ended, {lat['turns']} turns, {lat['calls']} calls)",
            "", "| Stage | P50 | P90 | P95 | P99 | max |", "|---|---|---|---|---|---|"]
    for stage, s in lat["cumulative"].items():
        out.append(f"| {stage} | {s['p50']} | {s['p90']} | {s['p95']} | {s['p99']} | {s['max']} |")
    out += ["", "| Step | P50 | P95 | n |", "|---|---|---|---|"]
    for name, s in lat["steps"].items():
        out.append(f"| {name} | {s['p50']} | {s['p95']} | {s['n']} |")
    out += ["", f"Fillers played in {lat['fillers_played']} turns. First word from: {lat['first_word_from']}. "
                f"Early reply: {lat['early_reply']}.", "", "## Answer heard, by day", "",
            "| Day | turns | P50 | P95 |", "|---|---|---|---|"]
    out += [f"| {d} | {v['n']} | {v['p50']} | {v['p95']} |" for d, v in lat["heard_by_day"].items()]
    out += ["", "## Up-time by day (hours in the calling window / hours down)", "", "| Day | hours | down |", "|---|---|---|"]
    out += [f"| {d} | {v['hours']} | {v['down']} |" for d, v in up["by_day"].items()]
    out += ["", "## Discarded transcripts of 3 or more words", "", "| When | level | words |", "|---|---|---|"]
    out += [f"| {d['at']} | {d['level']} | {d['text']} |" for d in disc["three_words_or_more"]]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent.parent / "data",
                    help="backend/data of the install to measure (default: the one next to this tool)")
    ap.add_argument("--db", type=Path, help="database file (default: <data-dir>/voice_agent.db)")
    ap.add_argument("--log", type=Path, help="log file; rotated ones beside it are read too (default: <data-dir>/logs/backend.log)")
    ap.add_argument("--since", default=(datetime.now(IST) - timedelta(days=7)).strftime("%Y-%m-%d"),
                    help="start, local time: YYYY-MM-DD or 'YYYY-MM-DD HH:MM' (default: 7 days ago)")
    ap.add_argument("--until", default=None, help="end, local time (default: now)")
    ap.add_argument("--window", default=None,
                    help="calling hours for up-time, e.g. 09:30-19:30 (default: the window in the install's Settings)")
    ap.add_argument("--gap-min", type=float, default=15.0, help="minutes without a log line that count as down")
    ap.add_argument("--out", type=Path, help="folder for report.json and report.md")
    ap.add_argument("--no-db", action="store_true", help="read only the log")
    args = ap.parse_args(argv)
    db = None if args.no_db else (args.db or args.data_dir / "voice_agent.db")
    log = args.log or args.data_dir / "logs" / "backend.log"
    since = parse_when(args.since)
    until = parse_when(args.until, end_of_day=True) if args.until else datetime.now(IST).replace(tzinfo=None)
    if db is not None and not db.exists():
        print(f"database not found: {db}", file=sys.stderr)
        return 2
    logs = log_files(log)
    if not logs:
        print(f"log not found: {log}", file=sys.stderr)
        return 2
    report = build(db, logs, since, until, parse_window(args.window) if args.window else None, args.gap_min)
    out = args.out or args.data_dir / "reports" / f"baseline-{datetime.now():%Y%m%d-%H%M}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.md").write_text(markdown(report), encoding="utf-8")
    print(f"written: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
