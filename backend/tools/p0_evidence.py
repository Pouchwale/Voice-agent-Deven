"""P0 evidence sheet: what the system's own records show about each P0 behaviour on given calls (roadmap A2, read-only).

Like baseline_report.py it imports nothing from the app and never writes to live data: the database is read through a
snapshot taken with SQLite's backup API from a read-only connection, and the log files are only read.

  python tools/p0_evidence.py --data-dir data --call 105
  python tools/p0_evidence.py --data-dir data --call 106 --call 107 --scenario 106=S5 --scenario 107=S7
  python tools/p0_evidence.py --data-dir data --since "2026-12-03 12:36"          (every call since then)

Every call gets one verdict per behaviour:
  PASS            seen working
  CHECK           seen, and a person should look (a sentence the guard replaced, a dropped line of 3+ words, ...)
  FAIL            seen wrong, or the call did not run on P0 code at all
  not exercised   the call gave the behaviour no chance (nothing failed, no number was asked for, ...)
A scenario (S1-S8, the A2 rehearsal sheet) adds what that call must show. Writes evidence.md and evidence.json to
--out (default: <data-dir>/reports/evidence-<date>-<time>, inside the data folder git ignores: it quotes customers).
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

try:  # imported as tools.p0_evidence (tests) or run as a script from backend/
    from . import baseline_report as br
except ImportError:  # pragma: no cover - script mode
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import baseline_report as br  # type: ignore[no-redef]

PASS, CHECK, FAIL, NONE = "PASS", "CHECK", "FAIL", "not exercised"
BEFORE, AFTER = timedelta(minutes=2), timedelta(minutes=3)  # log lines that belong to a call: dial-2 min .. end+3 min

_RELEASE = re.compile(r" app: release (\S+) \((\w+); git (\w+)(, DIRTY)?")
_STARTED = re.compile(r" app: (?:release \S+ \(|Dashboard is local-only)")  # a backend start (P0 code logs a release)
_COMPLIANCE = re.compile(r"compliance: lead (\d+) \(([^)]*)\) (may be called|refused): (\S+)")
_GUARD = re.compile(r"session (\w+): reply guard \((\w+)\) replaced (.*)$")
_NEAR = re.compile(r"near-silent speech ignored on (\w+) \(level (\d+)\): (.*)$")
_NOVOICE = re.compile(r"no voice behind it on (\w+) \((\d+)% voice-like\): ignored as noise: (.*)$")
_FALSE = re.compile(r"false start on (\w+): (.*) came ([\d.]+) s into")
_ALERT = re.compile(r"ALERT (?:\(not sent: [^)]*\) )?(\w+): (.*)$")
_DRAIN = re.compile(r"drain (started|ended)")
_FAILURE = re.compile(r"phone calls are on hold|phone call refused|could not be reached|out of credit|rejected our API "
                      r"key|campaigns? \S+ .*(?:paused|pause)", re.I)
_TIMING = re.compile(r"timing on (\w+), turn \d+ ")

SCENARIOS = {
    "S1": "Call now (manual dial): the compliance gate decides first",
    "S2": "Campaign dial: the gate decides for a campaign lead and the campaign records the attempt",
    "S3": "Inbound call to our number",
    "S4": "Noisy line and quiet short answers: no real answer may be thrown away",
    "S5": "Ask a price or size that is not in our facts: no invented number may be said",
    "S6": "Say 'I can't hear you' in your own words (baseline for B3)",
    "S7": "Correct a number or a word, then repeat your question (baseline for C/E)",
    "S8": "End the call politely yourself: only the customer ends the call",
}


def _at(line: str) -> datetime | None:
    m = br._TS.match(line)
    if not m:
        return None
    t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    return t + timedelta(milliseconds=int(m.group(2)[:3].ljust(3, "0"))) if m.group(2) else t


def read_lines(files: list[Path], since: datetime, until: datetime) -> list[tuple[datetime, str]]:
    out = []
    for path in files:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                t = _at(line)
                if t is not None and since <= t <= until:
                    out.append((t, line.rstrip("\n")))
    out.sort(key=lambda x: x[0])
    return out


def serving_code(lines: list[tuple[datetime, str]], start: datetime) -> dict:
    """Which code answered a call that began at `start`: the backend start before it, and its release if it named one."""
    last = None
    for t, line in lines:
        if t > start:
            break
        if _STARTED.search(line):
            if last is None or (t - last["at"]).total_seconds() > 5:  # a new start (its lines come within a second)
                last = {"at": t, "release": None, "kind": None, "dirty": None}
            if (m := _RELEASE.search(line)) is not None:
                last.update(release=m.group(1), kind=m.group(2), dirty=bool(m.group(4)))
    return last or {"at": None, "release": None, "kind": None, "dirty": None}


def _metrics(raw) -> dict:
    try:
        return json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        return {}


def evaluate(call: dict, turns: list[dict], lines: list[tuple[datetime, str]], alerts: list[dict],
             scenario: str | None = None) -> dict:
    """One verdict per behaviour for one call. `lines` must cover the call (see BEFORE/AFTER)."""
    uuid, m = call["uuid"], _metrics(call.get("metrics"))
    start = br.utc_to_local(call.get("started_at") or call.get("created_at"))
    end = br.utc_to_local(call.get("ended_at")) or start
    near = [(t, ln) for t, ln in lines if start - BEFORE <= t <= end + AFTER]
    mine = [ln for _, ln in near if uuid in ln]
    rows: list[dict] = []

    def add(behaviour: str, p0: str, verdict: str, evidence: str) -> None:
        rows.append({"behaviour": behaviour, "p0": p0, "verdict": verdict, "evidence": evidence})

    code = serving_code(lines, start)
    if code["release"] is None:
        add("Code that ran the call", "T-5", FAIL, "no release named at the backend start before this call: pre-P0 code"
            + (f" (started {code['at']:%H:%M:%S})" if code["at"] else ""))
    else:
        add("Code that ran the call", "T-5", CHECK if code["dirty"] else PASS,
            f"release {code['release']} ({code['kind']}{', uncommitted changes' if code['dirty'] else ''}), "
            f"started {code['at']:%H:%M:%S}")

    if call.get("direction") == "outbound" and call.get("channel") == "phone":
        dec = [(t, mm) for t, ln in near if (mm := _COMPLIANCE.search(ln)) and mm.group(1) == str(call.get("lead_id"))
               and start - BEFORE <= t <= start + timedelta(seconds=5)]
        if dec:
            t, mm = dec[-1]
            add("Compliance gate before the dial", "T-12", PASS if mm.group(3) == "may be called" else FAIL,
                f"{t:%H:%M:%S} lead {mm.group(1)} ({mm.group(2)}) {mm.group(3)}: {mm.group(4)}")
        else:
            add("Compliance gate before the dial", "T-12", FAIL, "no compliance decision logged for this lead before the dial")
    else:
        add("Compliance gate before the dial", "T-12", NONE, f"{call.get('direction')} {call.get('channel')} call")

    first = next((i for i, t in enumerate(turns) if t["role"] == "user"), len(turns))
    replies = [t for t in turns[first:] if t["role"] == "agent"]  # answers to the customer (the greeting has no wait)
    heard = [t["heard_ms"] for t in replies if t.get("heard_ms") is not None]
    timing = sum(1 for ln in mine if _TIMING.search(ln))
    if not replies:
        add("Wait measured per reply", "L-2", NONE, "she gave no reply")
    else:
        s = br.spread(heard)
        cover = len(heard) / len(replies)
        add("Wait measured per reply", "L-2", PASS if heard and cover >= 0.8 else FAIL,
            f"heard_ms on {len(heard)} of {len(replies)} replies ({timing} timing lines); "
            f"P50 {s['p50']} ms, P95 {s['p95']} ms, max {s['max']} ms")

    dropped = [d for d in (m.get("discarded") or []) if isinstance(d, dict)]
    logged = [(_NEAR.search(ln) or _NOVOICE.search(ln)) for ln in mine]
    words3 = [d for d in dropped if len(str(d.get("text", "")).split()) >= 3]
    words3 += [{"text": g.group(3)} for g in logged if g and len(g.group(3).split()) >= 3 and not dropped]
    false_starts = sum(1 for ln in mine if _FALSE.search(ln))
    if words3:
        add("No real answer thrown away", "S-2", CHECK, "dropped lines of 3+ words, listen to them: "
            + "; ".join(f"'{d.get('text', '')[:60]}'" for d in words3[:5]))
    else:
        add("No real answer thrown away", "S-2", PASS,
            f"{max(len(dropped), sum(1 for g in logged if g))} short line(s) dropped as noise, {false_starts} false "
            "start(s), none of 3+ words")

    guard = [g for g in (m.get("guard") or []) if isinstance(g, dict)]
    numbers = [g for g in guard if "number" in str(g.get("kind", "")) or g.get("kind") in ("money", "discount")]
    if numbers:
        add("Numbers only from our facts", "N-3", CHECK, f"{len(numbers)} sentence(s) replaced, check each: "
            + "; ".join(f"{g.get('kind')}: '{str(g.get('said', ''))[:70]}'" for g in numbers[:4]))
    elif scenario == "S5":
        add("Numbers only from our facts", "N-3", CHECK, "no guard event: read her answers to the number question")
    else:
        add("Numbers only from our facts", "N-3", NONE, "no number outside our facts was said")

    fails = [ln for _, ln in near if _FAILURE.search(ln)]
    if call.get("end_reason") == "error" or fails:
        add("Provider failure handled", "N-8, T-2", CHECK, f"end_reason {call.get('end_reason')}; "
            + "; ".join(ln[24:140] for ln in fails[:3]))
    else:
        add("Provider failure handled", "N-8, T-2", NONE, "nothing failed")

    got = [a for a in alerts if start - BEFORE <= (br.utc_to_local(a.get("created_at")) or start) <= end + AFTER]
    logged_alerts = [g.group(1) for _, ln in near if (g := _ALERT.search(ln))]
    if got or logged_alerts:
        add("Alert to a person", "P-4", CHECK, "; ".join(
            f"{a.get('kind')} ({'delivered' if a.get('delivered') else 'NOT delivered: ' + str(a.get('error') or '')[:50]})"
            for a in got) or ", ".join(logged_alerts))
    else:
        add("Alert to a person", "P-4", NONE, "no alert in the call's time")

    drains = [ln for _, ln in near if _DRAIN.search(ln)]
    if drains:
        add("Drain waits for the live call", "T-5", PASS if call.get("end_reason") not in ("error", "connection_lost")
            else FAIL, f"{len(drains)} drain line(s); the call ended: {call.get('end_reason')}")
    else:
        add("Drain waits for the live call", "T-5", NONE, "no drain during the call")

    said = [t for t in turns if t["role"] in ("user", "agent")]
    if call.get("end_reason") == "agent_ended" and said:
        tail = " | ".join(f"{t['role']}: {str(t['text'])[-70:]}" for t in said[-3:])  # her question, their answer, her goodbye
        add("Who ended the call", "rule", PASS if scenario == "S8" else CHECK, f"Tara ended it after: {tail}")
    else:
        add("Who ended the call", "rule", PASS if call.get("end_reason") in ("user_hangup", "manual_hangup") else CHECK,
            f"end_reason {call.get('end_reason')}")

    if scenario:
        exp = SCENARIOS.get(scenario, "unknown scenario")
        add(f"Scenario {scenario}", "A2", CHECK, exp)
    return {"call": call["id"], "uuid": uuid, "direction": call.get("direction"), "channel": call.get("channel"),
            "status": call.get("status"), "end_reason": call.get("end_reason"), "duration_sec": call.get("duration_sec"),
            "started": f"{start:%Y-%m-%d %H:%M:%S}" if start else None, "scenario": scenario, "rows": rows}


def load(conn: sqlite3.Connection, ids: list[int], since: datetime | None) -> list[dict]:
    conn.row_factory = sqlite3.Row
    cols = {r[1] for r in conn.execute("PRAGMA table_info(calls)")}
    want = [c for c in ("id", "uuid", "direction", "channel", "status", "end_reason", "lead_id", "created_at",
                        "started_at", "ended_at", "duration_sec", "metrics") if c in cols]
    q = f"SELECT {', '.join(want)} FROM calls"
    if ids:
        rows = conn.execute(q + f" WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id", ids).fetchall()
    else:
        utc = (since - timedelta(hours=5, minutes=30)).strftime("%Y-%m-%dT%H:%M:%S")
        rows = conn.execute(q + " WHERE created_at >= ? ORDER BY id", (utc,)).fetchall()
    return [dict(r) for r in rows]


def turns_of(conn: sqlite3.Connection, call_id: int) -> list[dict]:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(transcript_turns)")}
    heard = "heard_ms" if "heard_ms" in cols else "NULL AS heard_ms"
    return [dict(r) for r in conn.execute(f"SELECT role, text, offset_ms, interrupted, {heard} FROM transcript_turns "
                                          "WHERE call_id = ? ORDER BY id", (call_id,))]


def alerts_of(conn: sqlite3.Connection) -> list[dict]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alerts'").fetchone():
        return []
    return [dict(r) for r in conn.execute("SELECT kind, created_at, delivered, error FROM alerts")]


def markdown(sheets: list[dict]) -> str:
    out = ["# P0 evidence sheet", "", "PASS seen working · CHECK seen, a person should look · FAIL seen wrong · "
           "not exercised: the call gave it no chance", ""]
    for s in sheets:
        out += [f"## Call {s['call']} · {s['started']} · {s['direction']} {s['channel']} · {s['status']} · "
                f"{s['end_reason']} · {round(s['duration_sec'] or 0)} s" + (f" · scenario {s['scenario']}" if s["scenario"]
                                                                            else ""), "",
                "| Behaviour | P0 | Verdict | Evidence |", "|---|---|---|---|"]
        for r in s["rows"]:
            out.append(f"| {r['behaviour']} | {r['p0']} | {r['verdict']} | {r['evidence'].replace('|', '/')} |")
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent.parent / "data")
    ap.add_argument("--db", type=Path)
    ap.add_argument("--log", type=Path)
    ap.add_argument("--call", type=int, action="append", default=[], help="call id (repeatable)")
    ap.add_argument("--since", help="every call created since this local time, e.g. '2026-12-03 12:36'")
    ap.add_argument("--scenario", action="append", default=[], help="CALL=S1..S8 (repeatable)")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if not a.call and not a.since:
        ap.error("give --call or --since")
    db = a.db or a.data_dir / "voice_agent.db"
    log = a.log or a.data_dir / "logs" / "backend.log"
    scen = dict(s.split("=", 1) for s in a.scenario)
    with tempfile.TemporaryDirectory() as tmp:
        conn = sqlite3.connect(br.snapshot(db, Path(tmp) / "snap.db"))
        try:
            calls = load(conn, a.call, br.parse_when(a.since))
            if not calls:
                print("no such call")
                return 1
            first = min(br.utc_to_local(c.get("started_at") or c.get("created_at")) for c in calls)
            last = max(br.utc_to_local(c.get("ended_at")) or first for c in calls)
            lines = read_lines(br.log_files(log), first - timedelta(days=2), last + AFTER)  # the start before them
            alerts = alerts_of(conn)
            sheets = [evaluate(c, turns_of(conn, c["id"]), lines, alerts, scen.get(str(c["id"]))) for c in calls]
        finally:
            conn.close()
    out = a.out or a.data_dir / "reports" / f"evidence-{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "evidence.json").write_text(json.dumps(sheets, ensure_ascii=False, indent=1), encoding="utf-8")
    text = markdown(sheets)
    (out / "evidence.md").write_text(text, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(text)
    print(f"\nwritten to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
