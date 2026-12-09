"""Offline real-audio bench (roadmap B6): the call recordings replayed through the live code's hearing rules.

Free: no network, no key, no paid request. It reads a COPY of the database (SQLite backup from a read-only
connection) and the recordings (stereo 8 kHz: the customer left, Tara right), and changes nothing.

For every phone call with a recording, the customer's audio is fed frame by frame (20 ms) into a replay object that
borrows the session's own measuring methods (CallSession._voice_level, _voice_level_v2, _voice_behind, ...), and at
every customer line the call logged it asks services/final_gate.decide, the very function the live call runs:
- the noise gate: each line answered (a transcript row) or dropped (near-silent / no voice: the call's metrics
  "discarded", or for calls before those were kept, the drops a copy of the backend log recorded) is decided
  again, with the gate the call ran (noise_gate_v2 once the call kept its drops, the older one before) and with
  today's gate, and compared with what the call did;
- barge-in: while Tara's voice plays, the customer's energy voice detection starting and lasting a second, loud
  enough by _too_far_to_barge, would cut her off (the backup rule; the live call also stops her on a partial
  transcript, which a recording doesn't have): compared with her turns the call marked as cut off;
- end of turn: for every answered line, the time from the customer's last voiced frame to the transcript, and to
  Tara's first sound after it.

Without --out it prints counts only (never a name, a number or a word of a customer). With --out it also writes, into
that folder, the per-line details (words included: keep the folder private) and a listening sheet (listening.html,
with a short audio clip of every dropped line and a label to choose: the customer, a background voice, noise,
unclear), whose download is the labels file B4 needs (roadmap decision D7).

  .venv/Scripts/python.exe tools/replay_bench.py --data "D:\\GP3 Voice Agent\\backend\\data" [--out <private folder>]
      [--calls 104 105] [--labels <labels.json>] [--old-drops <the WS5 discards.json, for its label numbers>]
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import wave
from collections import Counter, deque
from pathlib import Path
from types import SimpleNamespace
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
RATE = 8000
FRAME = 160            # 20 ms
AGENT_VOICED = 400     # Tara's own channel: a frame louder than this is her voice
AGENT_GAP = 0.3        # her voice with gaps up to this long is one stretch
BARGE_HOLD = 1.0       # the backup barge-in: the customer still talking this long after starting
CLIP_BEFORE, CLIP_AFTER = 2.5, 0.3


def _session_module():
    sys.path.insert(0, str(BACKEND))
    from app.services import session as s

    return s


class Replay:
    """The part of a call session the hearing rules read, fed from a recording instead of the phone."""

    def __init__(self, s: Any, gate_v2: bool, uuid: str = ""):
        from app.services.audio import EnergyVAD, NoiseTracker

        cls = s.CallSession
        for name in ("_voice_level", "_voice_level_v2", "_voice_behind", "_words_since", "_voice_ref", "_voice_ref_v2",
                     "_filter_on", "_noise_gate_v2", "_is_background", "_no_voice", "_too_far_to_barge"):
            setattr(self, name, getattr(cls, name).__get__(self))
        self.uuid = uuid
        self.t = SimpleNamespace(in_rate=RATE, channel="phone")
        self.cfg = {"noise_gate_v2": gate_v2}
        self._frame_levels: deque = deque(maxlen=2000)
        self._recent_pcm: deque = deque(maxlen=600)
        self.noise_tracker = NoiseTracker()
        self.vad = EnergyVAD(RATE)
        self._voice_levels: deque = deque(maxlen=12)
        self._voice_levels_v2: deque = deque(maxlen=12)
        self._segment_from = 0.0
        self._last_final_at = 0.0
        self._last_level = self._last_level_v2 = 0
        self._turn_first_audio = 0.0
        self.vad_starts: list[float] = []
        self.vad_ends: list[float] = []

    def feed(self, now: float, pcm: bytes, level: int) -> None:
        """One 20 ms frame, as CallSession.on_user_audio records it."""
        self._frame_levels.append((now, level))
        self.noise_tracker.add(now, level)
        self._recent_pcm.append((now, pcm))
        ev = self.vad.update(pcm)
        if ev == "start":
            self.vad_starts.append(now)
        elif ev == "end":
            self.vad_ends.append(now)


def tracks(path: Path) -> tuple[Any, Any] | None:
    import numpy as np

    with wave.open(str(path), "rb") as w:
        if w.getnchannels() != 2 or w.getsampwidth() != 2 or w.getframerate() != RATE:
            return None
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return data[0::2].copy(), data[1::2].copy()


def frame_rms(x: Any) -> Any:
    import numpy as np

    n = len(x) // FRAME
    f = x[: n * FRAME].astype(np.float64).reshape(n, FRAME)
    return np.sqrt((f * f).mean(axis=1)).astype(int)


def agent_stretches(agent_rms: Any) -> list[tuple[float, float]]:
    """When Tara's voice played: (start, end) seconds."""
    out: list[list[float]] = []
    for i, r in enumerate(agent_rms):
        if r <= AGENT_VOICED:
            continue
        t = i * FRAME / RATE
        if out and t - out[-1][1] <= AGENT_GAP:
            out[-1][1] = t + FRAME / RATE
        else:
            out.append([t, t + FRAME / RATE])
    return [(a, b) for a, b in out if b - a >= 0.2]


def clip_wav(x: Any, t: float) -> bytes:
    a, b = max(0, int((t - CLIP_BEFORE) * RATE)), min(len(x), int((t + CLIP_AFTER) * RATE))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(x[a:b].astype("<i2").tobytes())
    return buf.getvalue()


LOG_START = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) INFO session: session ([0-9a-f]{32}) start \(")
LOG_SILENT = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) INFO session: near-silent speech ignored on "
                        r"([0-9a-f]{32}) \(level (\d+)\): (.*)$")
LOG_NOISE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) INFO session: no voice behind it on ([0-9a-f]{32}) "
                       r"\((\d+)% voice-like\): ignored as noise: (.*)$")


def log_drops(logs: Path, work: Path, old_drops: list[dict]) -> dict[str, list[dict]]:
    """The drops the backend log recorded (calls before the call metrics kept them), at their second in the call.

    The log files are copied first (live data is only read). The second is the log time minus the call's session
    start, as the WS5 replay measured it; a drop the WS5 replay numbered keeps that number (its labels use it).
    """
    from datetime import datetime

    def at(day: str, ms: str) -> datetime:
        return datetime.strptime(f"{day}.{ms}", "%Y-%m-%d %H:%M:%S.%f")

    starts: dict[str, list[datetime]] = {}
    found: list[tuple[datetime, str, dict]] = []
    for k, live in enumerate(sorted(logs.glob("backend.log*"), key=lambda p: p.stat().st_mtime)):
        copy = work / f"log{k}.txt"
        shutil.copyfile(live, copy)
        for line in copy.read_text(encoding="utf-8", errors="replace").splitlines():
            if m := LOG_START.match(line):
                starts.setdefault(m.group(3), []).append(at(m.group(1), m.group(2)))
            elif m := LOG_SILENT.match(line):
                found.append((at(m.group(1), m.group(2)), m.group(3),
                              {"logged": "near-silent", "logged_level": int(m.group(4)), "text": m.group(5)}))
            elif m := LOG_NOISE.match(line):
                found.append((at(m.group(1), m.group(2)), m.group(3),
                              {"logged": "noise", "logged_share": int(m.group(4)) / 100, "text": m.group(5)}))
        copy.unlink()
    out: dict[str, list[dict]] = {}
    for when, uuid, d in found:
        began = [b for b in starts.get(uuid, []) if b <= when]
        if not began:
            continue
        d["t"] = round((when - began[-1]).total_seconds(), 3)
        d["ws5"] = next((o.get("n") for o in old_drops if o.get("uuid") == uuid and o.get("offset_s") is not None
                         and abs(float(o["offset_s"]) - d["t"]) < 0.05), None)
        out.setdefault(uuid, []).append(d)
    return out


def lines_of(call: dict, turns: list[dict], dropped: list[dict]) -> list[dict]:
    """Every customer line the call logged: answered (a transcript row) or dropped, in time order.

    The drops are the call's metrics "discarded" (kept since 3 Dec), else the ones the backend log recorded.
    """
    out = [{"t": t["offset_ms"] / 1000, "text": t["text"], "logged": "answered"} for t in turns if t["role"] == "user"]
    metrics = call["metrics"] or {}
    kept = metrics.get("discarded")
    if kept is not None:
        for d in kept:
            why = str(d.get("why") or "")
            out.append({"t": (d.get("at_ms") or 0) / 1000, "text": d.get("text") or "",
                        "logged": "noise" if why == "no voice" else "near-silent", "logged_level": d.get("level")})
    else:
        out += [dict(d) for d in dropped]
    # where the live gate's window began (the line records keep it since B6): replayed exactly, not estimated
    began = {x["final_ms"]: x["from_ms"] for x in metrics.get("lines") or []
             if "from_ms" in x and x.get("final_ms") is not None}
    for e in out:
        k = min(began, key=lambda ms: abs(ms - e["t"] * 1000), default=None)
        if k is not None and abs(k - e["t"] * 1000) <= 50:
            e["from"] = began[k] / 1000 if began[k] is not None else 0.0
    return sorted(out, key=lambda e: e["t"])


def replay_call(s: Any, call: dict, turns: list[dict], customer: Any, agent: Any, dropped: list[dict],
                gate_v2: bool) -> dict:
    """The gate's decision on every line, the barge-ins and the end-of-turn times, with one gate version."""
    import numpy as np

    rms = frame_rms(customer)
    stretches = agent_stretches(frame_rms(agent))
    events = lines_of(call, turns, dropped)
    r = Replay(s, gate_v2, call["uuid"])
    pcm16 = customer[: len(rms) * FRAME].astype("<i2")
    out_lines, i = [], 0
    onsets = [a for a, _ in stretches]

    def run_until(t_end: float) -> None:
        nonlocal i
        while i < len(rms) and (i + 1) * FRAME / RATE <= t_end:
            r.feed((i + 1) * FRAME / RATE, pcm16[i * FRAME:(i + 1) * FRAME].tobytes(), int(rms[i]))
            i += 1

    for e in events:
        t = e["t"]
        run_until(t)
        if "from" in e:  # the call recorded it
            r._segment_from = e["from"]
        else:  # estimated: speech recognition's "speech started" isn't in a recording; the energy detector's start is
            starts = [v for v in r.vad_starts if r._last_final_at < v <= t]
            r._segment_from = starts[-1] if starts else 0.0
        r._turn_first_audio = max([a for a in onsets if a <= t], default=0.0)
        gate = s.final_gate.decide(r, t, e["text"])
        decided = "near-silent" if gate.background else "noise" if gate.noise else "answered"
        r._segment_from = 0.0
        r._last_final_at, r._last_level, r._last_level_v2 = t, gate.level, gate.level2
        if decided == "answered":
            s.final_gate.learn_pitch(r, gate)  # (B4, only with voice_gate_v1)
            r._voice_levels.append(gate.level)
            if gate.v2:
                r._voice_levels_v2.append(gate.level2)
        voiced = [k for k in range(max(0, int((t - 6) * RATE / FRAME)), min(len(rms), int(t * RATE / FRAME)))
                  if rms[k] > s.VOICED_RMS]
        voice_end = (voiced[-1] + 1) * FRAME / RATE if voiced else None
        her_next = min([a for a in onsets if a > t], default=None)
        out_lines.append({**e, "decided": decided, "level": gate.level2, "voice": round(gate.share, 2), "own": gate.own, "call": call["uuid"][:8],
                          "voice_end": voice_end, "her_next": her_next,
                          "final_after_ms": int((t - voice_end) * 1000) if voice_end is not None else None,
                          "complete": s.end_of_turn.complete(e["text"]),
                          "heard_after_ms": (int((her_next - voice_end) * 1000)
                                             if voice_end is not None and her_next is not None and her_next - t < 8
                                             else None)})
    run_until(len(rms) * FRAME / RATE)
    # B5: the energy detector's end of speech after their voice (a stand-in for speech recognition's, which a recording
    # doesn't hold; all of them, also those after the final): with end_of_turn_v1 a complete line is answered
    # RELEASE_AFTER_SEC after it
    for x in out_lines:
        v0 = x["voice_end"]
        stop = min([v for v in r.vad_ends if v0 is not None and v0 <= v <= v0 + 3.0], default=None)
        x["release_after_ms"] = int((stop - v0 + s.end_of_turn.RELEASE_AFTER_SEC) * 1000) if stop is not None else None
    # the backup barge-in: the customer's voice starts while hers plays and lasts a second, loud enough
    barges = 0
    for start in r.vad_starts:
        if not any(a <= start < b for a, b in stretches):
            continue
        hold = start + BARGE_HOLD
        still = not any(start < v <= hold for v in r.vad_ends)
        k = int(hold * RATE / FRAME)
        if still and k < len(rms):
            # measured as at that moment: the frames up to then (the replay object holds the end of the call, so the
            # level is taken from the frames themselves)
            window = [int(x) for x in rms[max(0, k - 50):k] if x > s.VOICED_RMS]
            level = sorted(window)[int(0.75 * (len(window) - 1))] if len(window) >= 3 else 0
            ref = r._voice_ref()
            need = ref * s.settings.near_field_ratio if ref is not None else s.settings.first_barge_level
            if level >= max(s.settings.min_voice_level, need):
                barges += 1
    cut_logged = sum(1 for t in turns if t["role"] == "agent" and t.get("interrupted"))
    return {"lines": out_lines, "barge_replayed": barges, "barge_logged": cut_logged,
            "seconds": round(len(customer) / RATE, 1), "agent_stretches": len(stretches)}


def summary_of(lines: list[dict]) -> dict:
    logged = Counter(x["logged"] for x in lines)
    decided = Counter(x["decided"] for x in lines)
    agree = sum(1 for x in lines if x["logged"] == x["decided"])
    final = [x["final_after_ms"] for x in lines if x["logged"] == "answered" and x["final_after_ms"] is not None]
    heard = [x["heard_after_ms"] for x in lines if x["logged"] == "answered" and x["heard_after_ms"] is not None]
    n = len(lines)
    whole = [x for x in lines if x["logged"] == "answered" and x.get("complete") and x["final_after_ms"] is not None
             and x.get("release_after_ms") is not None]
    sooner = [max(0, x["final_after_ms"] - x["release_after_ms"]) for x in whole]
    return {"lines": n, "logged": dict(logged), "replayed": dict(decided), "agree": agree,
            "complete_lines": len(whole), "eot_sooner_ms_p50": int(statistics.median(sooner)) if sooner else None,
            "eot_released_share": round(sum(1 for v in sooner if v > 0) / len(sooner), 2) if sooner else None,
            "eot_gain_ms_p50": int(statistics.median([v for v in sooner if v > 0])) if any(sooner) else None,
            "logged_drop_share": round(1 - logged.get("answered", 0) / n, 3) if n else None,
            "replayed_drop_share": round(1 - decided.get("answered", 0) / n, 3) if n else None,
            "final_after_ms_p50": int(statistics.median(final)) if final else None,
            "heard_after_ms_p50": int(statistics.median(heard)) if heard else None}


def load(data: Path, work: Path, only: list[int]) -> list[tuple[dict, list[dict]]]:
    db = work / "bench.db"
    with contextlib.closing(sqlite3.connect(f"file:{(data / 'voice_agent.db').as_posix()}?mode=ro", uri=True)) as src, \
            contextlib.closing(sqlite3.connect(db)) as dst:
        src.backup(dst)
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    calls = [dict(c) for c in con.execute(
        "SELECT id, uuid, direction, metrics, created_at FROM calls WHERE channel = 'phone' ORDER BY id")]
    out = []
    for c in calls:
        if only and c["id"] not in only:
            continue
        c["metrics"] = json.loads(c["metrics"]) if c["metrics"] else {}
        turns = [dict(t) for t in con.execute(
            "SELECT role, text, offset_ms, interrupted FROM transcript_turns WHERE call_id = ? ORDER BY offset_ms, id",
            (c["id"],))]
        out.append((c, turns))
    con.close()
    return out


def label_of(x: dict, labels: dict) -> str:
    """A line's label: from a downloaded listening sheet (call@second) or the WS5 labels (by number)."""
    have = labels.get(f"{x.get('call', '')}@{x['t']:.2f}")
    if isinstance(have, str):
        return have
    return (labels.get(str(x.get("ws5") or "")) or {}).get("label", "")


def by_label(lines: list[dict], labels: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for x in lines:
        if x["logged"] != "answered" and (name := label_of(x, labels)):
            out.setdefault(name, []).append(x)
    return dict(sorted(out.items()))


def sheet(rows: list[dict], labels: dict) -> str:
    """The listening sheet: every dropped line (by the call or by the replay) with its clip and a label to choose."""
    esc = __import__("html").escape
    items = []
    for k, x in enumerate(rows, 1):
        key = f"{x['call']}@{x['t']:.2f}"
        have = label_of(x, labels)
        opts = "".join(f'<option{" selected" if have == v else ""}>{v}</option>'
                       for v in ("", "customer", "background", "noise", "unclear"))
        items.append(f'<tr><td>{k}</td><td>{x["call"]} · {x["t"]:.1f} s</td><td>{esc(x["text"])}</td>'
                     f'<td>{x["logged"]} → {x["decided"]}</td><td>{x["level"]} · {x["voice"]}</td>'
                     f'<td><audio controls preload="none" src="data:audio/wav;base64,{x["clip"]}"></audio></td>'
                     f'<td><select data-key="{key}">{opts}</select></td></tr>')
    return ("<!doctype html><html lang='hi'><head><meta charset='utf-8'><title>Dropped lines: listening sheet</title>"
            "<style>body{font:14px system-ui,'Nirmala UI',sans-serif;margin:20px}td,th{border-bottom:1px solid #ddd;"
            "padding:6px;text-align:left;vertical-align:top}</style></head><body><h1>Dropped lines: who is speaking?</h1>"
            "<p>Listen to each clip (its last 2.5 s end where the line was transcribed) and choose: the customer, "
            "a background voice, noise, or unclear. Then press Download: the file is the labels the bench and B4 use. "
            "PRIVATE: customer audio.</p><button id='dl'>Download labels</button><table><tr><th>#</th><th>call · at</th>"
            "<th>words</th><th>call → replay</th><th>level · voice</th><th>clip</th><th>label</th></tr>"
            + "".join(items) + "</table><script>document.getElementById('dl').onclick=()=>{const o={};"
            "document.querySelectorAll('select').forEach(s=>{if(s.value)o[s.dataset.key]=s.value});"
            "const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(o,null,1)],"
            "{type:'application/json'}));a.download='listening-labels.json';a.click()}</script></body></html>")


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline real-audio bench (roadmap B6): free, read-only")
    ap.add_argument("--data", type=Path, required=True, help="the data folder (voice_agent.db, recordings/): only read")
    ap.add_argument("--out", type=Path, help="PRIVATE folder for the details and the listening sheet")
    ap.add_argument("--calls", type=int, nargs="*", default=[], help="call ids (default: every phone call)")
    ap.add_argument("--old-drops", type=Path, help="the WS5 replay's discards.json (only its numbers, for labels)")
    ap.add_argument("--labels", type=Path, help="labels for the sheet: the WS5 labels.json and/or a downloaded sheet")
    ap.add_argument("--voice-gate", action="store_true",
                    help="replay with voice_gate_v1 (B4) on, and report the dropped lines per label")
    args = ap.parse_args()
    s = _session_module()
    if args.voice_gate:
        s.settings.voice_gate_v1 = True
    old_drops = json.loads(args.old_drops.read_text(encoding="utf-8")) if args.old_drops else []
    labels: dict = {}
    if args.labels and args.labels.exists():
        labels = json.loads(args.labels.read_text(encoding="utf-8"))
    work = Path(tempfile.mkdtemp(prefix="heer-bench-"))
    try:
        calls = load(args.data, work, args.calls)
        logged_drops = log_drops(args.data / "logs", work, old_drops)
        report: dict[str, Any] = {"calls": [], "as_ran": [], "today": []}
        sheet_rows: list[dict] = []
        for call, turns in calls:
            live = args.data / "recordings" / f"{call['uuid']}.wav"
            if not live.exists():
                continue
            path = work / "recording.wav"  # (a copy: the live file is only read)
            shutil.copyfile(live, path)
            tr = tracks(path)
            path.unlink()
            if tr is None:
                continue
            ran_v2 = "discarded" in (call["metrics"] or {})  # the call kept its drops: it ran the P0 code (gate v2)
            dropped = logged_drops.get(call["uuid"], [])
            as_ran = replay_call(s, call, turns, tr[0], tr[1], dropped, ran_v2)
            today = as_ran if ran_v2 else replay_call(s, call, turns, tr[0], tr[1], dropped, True)
            entry = {"id": call["id"], "call": call["uuid"][:8], "gate_ran": "v2" if ran_v2 else "v1",
                     "seconds": as_ran["seconds"], "as_ran": summary_of(as_ran["lines"]),
                     "today": summary_of(today["lines"]), "barge_replayed": as_ran["barge_replayed"],
                     "barge_logged": as_ran["barge_logged"]}
            report["calls"].append(entry)
            report["as_ran"] += as_ran["lines"]
            report["today"] += today["lines"]
            for x, y in zip(as_ran["lines"], today["lines"]):
                if "near-silent" in (x["logged"], x["decided"], y["decided"]) or "noise" in (x["logged"], x["decided"], y["decided"]):
                    sheet_rows.append({**x, "call": call["uuid"][:8], "today": y["decided"],
                                       "clip": base64.b64encode(clip_wav(tr[0], x["t"])).decode()})
        totals = {"as_ran": summary_of(report["as_ran"]), "today": summary_of(report["today"]),
                  "calls": len(report["calls"]),
                  "barge_replayed": sum(c["barge_replayed"] for c in report["calls"]),
                  "barge_logged": sum(c["barge_logged"] for c in report["calls"])}
        print(f"Calls replayed: {totals['calls']} (phone calls with a stereo recording). The code replayed is today's: "
              "a call that ran older code can differ where the code changed since")
        exact = [x for x in report["as_ran"] if "from" in x]
        print(f"  lines whose gate window the call recorded: {len(exact)} (same decision "
              f"{sum(1 for x in exact if x['logged'] == x['decided'])}); the rest estimated from the energy detector")
        for name in ("as_ran", "today"):
            t = totals[name]
            print(f"  today's code, {'with the gate setting each call had' if name == 'as_ran' else 'gate v2'}: {t['lines']} lines; logged "
                  f"{t['logged']}; replayed {t['replayed']}; same decision {t['agree']} of {t['lines']}")
        print(f"  barge-ins (backup rule) replayed {totals['barge_replayed']}, her turns logged as cut off "
              f"{totals['barge_logged']}")
        print(f"  end of turn: voice end -> transcript P50 {totals['as_ran']['final_after_ms_p50']} ms, voice end -> her "
              f"voice P50 {totals['as_ran']['heard_after_ms_p50']} ms")
        a = totals["as_ran"]
        print(f"  end of turn v1 (B5, an estimate): {a['complete_lines']} answered lines sound complete; the final came "
              f"later than the release would on {a['eot_released_share'] or 0:.0%} of them; answered sooner by P50 "
              f"{a['eot_sooner_ms_p50']} ms, on those {a['eot_gain_ms_p50']} ms (the energy detector's end of speech stands in "
              "for speech recognition's)")
        for c in report["calls"]:
            if c["id"] in (104, 105):
                a = c["as_ran"]
                print(f"  call {c['id']} ({c['gate_ran']}): {a['lines']} lines, dropped logged {a['logged_drop_share']:.0%}"
                      f" / replayed {a['replayed_drop_share']:.0%}, same decision {a['agree']} of {a['lines']}")
        if labels:
            print("  the lines the call dropped, by label (who was speaking) -> what the replay does:")
            for name, rows in by_label(report["as_ran"], labels).items():
                print(f"    {name}: {len(rows)} lines; still dropped {sum(1 for x in rows if x['decided'] != 'answered')}"
                      f", answered {sum(1 for x in rows if x['decided'] == 'answered')}")
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "bench.json").write_text(json.dumps({"totals": totals, "calls": report["calls"],
                                                             "lines": report["as_ran"]}, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
            (args.out / "listening.html").write_text(sheet(sheet_rows, labels), encoding="utf-8")
            print(f"  details and listening sheet ({len(sheet_rows)} dropped lines): {args.out} (PRIVATE)")
        return 0
    finally:
        for _ in range(10):
            shutil.rmtree(work, ignore_errors=True)
            if not work.exists():
                break
            time.sleep(1)
        print("database copy deleted" if not work.exists() else f"COPY NOT DELETED (customer data inside): {work}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
