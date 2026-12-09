"""Roadmap B6 (4 Dec 2026): the offline real-audio bench, and the gate it shares with the live call.

The noise gate moved out of session.py into services/final_gate.decide, unchanged, so that the live call and
tools/replay_bench.py run one function. The bench replays a call's recording through it and compares every line with
what the call logged. Here on a made-up call: a stereo recording synthesised in the test, a database and a backend
log written in a temporary folder. Nothing reaches a provider; the bench never writes into the data folder."""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sqlite3
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.services import final_gate
from app.services import session as session_mod

from .test_line_dispositions import _hang_up, _metrics, _start, fakes  # noqa: F401  (the fixture)
from .fakes import ScriptedLLM

TOOLS = Path(__file__).resolve().parents[1] / "tools"
RATE = 8000
UUID_OLD = "a" * 32   # a call from before the metrics kept its drops: they come from the backend log (gate v1)
UUID_NEW = "b" * 32   # a call that kept them, and the gate's window of each line (gate v2)


def _bench():
    sys.path.insert(0, str(TOOLS))
    import replay_bench

    return replay_bench


# ---------------------------------------------------------------- the gate, shared by the call and the bench
class _Measured:
    """What final_gate.decide asks a session: fixed answers."""

    def __init__(self, *, v2: bool, level: int, level2: int = 0, share: float = 0.9, active: int = 40,
                 ref: int | None = 3000):
        self.cfg = {"noise_gate_v2": v2}
        self.t = SimpleNamespace(channel="phone", in_rate=RATE)
        self._level, self._level2, self._share, self._active, self._ref = level, level2, share, active, ref

    def _filter_on(self):
        return True

    def _noise_gate_v2(self):
        return self.cfg["noise_gate_v2"]

    def _voice_level(self, now):
        return self._level

    def _voice_level_v2(self, now):
        return self._level2

    def _voice_behind(self, now):
        return self._share, self._active

    def _voice_ref_v2(self):
        return self._ref

    def _is_background(self, level):
        return level < session_mod.settings.min_voice_level

    def _no_voice(self, now):
        return (self._active >= session_mod.NO_VOICE_MIN_FRAMES and self._share <= session_mod.NO_VOICE_SHARE,
                self._share)


def test_the_gate_drops_near_silent_and_short_noise_and_answers_the_rest():
    # the older gate: loudness alone, then "no voice in it" (never more than two words: call 104's "regular pouch से")
    assert final_gate.decide(_Measured(v2=False, level=500), 1.0, "हाँ जी").background
    noisy = _Measured(v2=False, level=3000, share=0.1)
    assert final_gate.decide(noisy, 1.0, "हाँ").noise
    assert not final_gate.decide(noisy, 1.0, "regular pouch से।").noise
    clear = final_gate.decide(_Measured(v2=False, level=3000), 1.0, "हमें pouch चाहिए")
    assert not clear.background and not clear.noise and clear.level2 == 3000 and not clear.v2
    # gate v2: never below the older measure; a clear sentence as loud as this customer is kept
    g = final_gate.decide(_Measured(v2=True, level=850, level2=600, share=0.9, ref=1000), 1.0, "हाँ जी बिल्कुल ठीक है")
    assert g.v2 and g.level2 == 850 and not g.background
    assert final_gate.decide(_Measured(v2=True, level=300, level2=200, ref=3000), 1.0, "हाँ").background


def test_the_final_transcript_keeps_where_the_gates_window_began(monkeypatch):
    """The bench replays a line's gate exactly when the call kept where its window began (speech recognition's
    "speech started", which a recording doesn't have)."""
    async def scenario():
        s, run, stt = await _start("+919811200061", ScriptedLLM(["जी, बताइए।"]), monkeypatch)
        await stt.say("हमें pouch चाहिए")
        await asyncio.sleep(0.3)
        await _hang_up(s, run)
        return s

    lines = _metrics(asyncio.run(scenario()).uuid)["lines"]
    assert lines[0]["from_ms"] is not None and lines[0]["from_ms"] <= lines[0]["final_ms"], lines


# ---------------------------------------------------------------- the bench on a made-up call
def _voice(sec: float, amp: int) -> np.ndarray:
    """A voice-like sound: a 150 Hz pitch with its harmonics."""
    t = np.arange(int(sec * RATE)) / RATE
    return amp * sum(math.pow(0.6, k) * np.sin(2 * np.pi * 150 * (k + 1) * t) for k in range(5)) / 2.2


def _recording(path: Path) -> None:
    """20 s, the customer left, Tara right: Tara 0-1.5 s, and the customer cuts in loudly at 0.3-1.4 s; the customer
    answers 2-4 s (loud voice), a whisper 8-9.5 s (below the voiced level: near-silent), loud noise with no pitch
    13-14 s; Tara again 5-7 s, and 15-17 s, when the customer cuts in at 15.5-16.8 s: not loud enough before anyone
    knew their voice (first_barge_level), loud enough for this customer (near_field_ratio of their answer)."""
    cust, agent = np.zeros(20 * RATE), np.zeros(20 * RATE)
    agent[0:int(1.5 * RATE)] = _voice(1.5, 5000)
    agent[5 * RATE:7 * RATE] = _voice(2, 5000)
    agent[15 * RATE:17 * RATE] = _voice(2, 5000)
    cust[int(0.3 * RATE):int(1.4 * RATE)] = _voice(1.1, 9000)
    cust[2 * RATE:4 * RATE] = _voice(2, 6000)
    cust[8 * RATE:int(9.5 * RATE)] = _voice(1.5, 250)
    cust[13 * RATE:14 * RATE] = np.random.default_rng(7).normal(0, 5000, RATE)
    cust[int(15.5 * RATE):int(16.8 * RATE)] = _voice(1.3, 5000)
    both = np.empty(40 * RATE, dtype="<i2")
    both[0::2], both[1::2] = np.clip(cust, -32000, 32000), np.clip(agent, -32000, 32000)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(both.tobytes())


def _data(folder: Path) -> Path:
    data = folder / "data"
    (data / "recordings").mkdir(parents=True)
    (data / "logs").mkdir()
    for uuid in (UUID_OLD, UUID_NEW):
        _recording(data / "recordings" / f"{uuid}.wav")
    new_metrics = {"discarded": [{"at_ms": 10000, "why": "near-silent", "text": "हम्म", "level": 0},
                                 {"at_ms": 14300, "why": "no voice", "text": "हाँ", "level": 5000, "voice": 0.1}],
                   "lines": [{"n": 1, "final_ms": 4500, "from_ms": 2000, "what": "answered"},
                             {"n": 2, "final_ms": 10000, "from_ms": 8000, "what": "near_silent"},
                             {"n": 3, "final_ms": 14300, "from_ms": 13000, "what": "no_voice"}]}
    with sqlite3.connect(data / "voice_agent.db") as con:
        con.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY, uuid TEXT, direction TEXT, channel TEXT, metrics TEXT,"
                    " created_at TEXT)")
        con.execute("CREATE TABLE transcript_turns (id INTEGER PRIMARY KEY, call_id INTEGER, role TEXT, text TEXT,"
                    " offset_ms INTEGER, interrupted INTEGER)")
        con.execute("INSERT INTO calls VALUES (1, ?, 'outbound', 'phone', '{}', '2026-12-01')", (UUID_OLD,))
        con.execute("INSERT INTO calls VALUES (2, ?, 'outbound', 'phone', ?, '2026-12-03')",
                    (UUID_NEW, json.dumps(new_metrics)))
        for call_id in (1, 2):
            con.execute("INSERT INTO transcript_turns (call_id, role, text, offset_ms, interrupted) VALUES "
                        "(?, 'agent', 'नमस्ते', 100, 1)", (call_id,))  # (cut off)
            con.execute("INSERT INTO transcript_turns (call_id, role, text, offset_ms, interrupted) VALUES "
                        "(?, 'user', 'हमें pouch चाहिए', 4500, 0)", (call_id,))
            con.execute("INSERT INTO transcript_turns (call_id, role, text, offset_ms, interrupted) VALUES "
                        "(?, 'agent', 'जी, कितने pouch चाहिए?', 15000, 1)", (call_id,))  # (cut off)
    (data / "logs" / "backend.log").write_text(
        f"2026-12-01 10:00:00,000 INFO session: session {UUID_OLD} start (outbound)\n"
        f"2026-12-01 10:00:10,000 INFO session: near-silent speech ignored on {UUID_OLD} (level 0): हम्म\n"
        f"2026-12-01 10:00:14,300 INFO session: no voice behind it on {UUID_OLD} (10% voice-like): ignored as noise: हाँ\n",
        encoding="utf-8")
    return data


def _fingerprint(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def test_the_bench_replays_every_line_and_writes_the_listening_sheet(tmp_path, monkeypatch, capsys):
    rb = _bench()
    monkeypatch.setattr(session_mod.settings, "background_voice_filter", True)  # (as on a real call)
    data = _data(tmp_path)
    before = _fingerprint(data)
    out = tmp_path / "out"
    windows: list[tuple[str, float, float]] = []  # (call, at, where the gate's window began)
    decide = final_gate.decide

    def spy(session, now, text):
        windows.append((session.uuid, round(now, 1), round(session._segment_from, 1)))
        return decide(session, now, text)

    monkeypatch.setattr(final_gate, "decide", spy)
    monkeypatch.setattr(sys, "argv", ["replay_bench", "--data", str(data), "--out", str(out)])
    assert rb.main() == 0
    printed = capsys.readouterr().out
    assert _fingerprint(data) == before  # the data folder is only read
    assert "database copy deleted" in printed and "COPY NOT DELETED" not in printed

    bench = json.loads((out / "bench.json").read_text(encoding="utf-8"))
    by_call = {c["id"]: c for c in bench["calls"]}
    assert by_call[1]["gate_ran"] == "v1" and by_call[2]["gate_ran"] == "v2"
    for c in by_call.values():  # answered, near-silent, noise: each decided again as the call logged it
        assert c["as_ran"]["lines"] == 3 and c["as_ran"]["agree"] == 3, c
        assert c["as_ran"]["logged"] == {"answered": 1, "near-silent": 1, "noise": 1}
    lines = bench["lines"]
    assert [x["logged"] for x in lines[:3]] == ["answered", "near-silent", "noise"]  # call 1: drops from the log
    assert [round(x["t"], 1) for x in lines[:3]] == [4.5, 10.0, 14.3]
    assert all("from" not in x for x in lines[:3]) and all("from" in x for x in lines[3:])  # call 2 kept its windows
    # call 1: estimated from the energy detector; call 2: the windows the call kept (whisper: 8.0, not estimated)
    assert [w[2] for w in windows if w[0] == UUID_NEW] == [2.0, 8.0, 13.0]
    # (the energy detector heard her from the cut-in on: its pause to 2 s was too short to end that speech)
    assert [w[2] for w in windows if w[0] == UUID_OLD][0] == pytest.approx(0.5, abs=0.1)
    assert by_call[1]["barge_replayed"] == by_call[1]["barge_logged"] == 2  # she was cut off at 0.3 s and 15.5 s
    # the end of turn: the customer stopped at 4.0 s, the transcript came at 4.5 s, Tara spoke at 5.0 s
    first = lines[0]
    assert abs(first["final_after_ms"] - 500) <= 40 and abs(first["heard_after_ms"] - 1000) <= 40
    # B5's estimate: the line sounds complete; the energy detector's end of speech + 0.3 s would release it
    assert first["complete"] is True and first["release_after_ms"] == 1000  # (detector end at 4.7 s, + 0.3 s)
    assert bench["totals"]["as_ran"]["complete_lines"] >= 1
    sheet = (out / "listening.html").read_text(encoding="utf-8")
    assert sheet.count("<audio") == 4 and sheet.count("data-key=") == 4  # the two drops of each call, with a clip


def test_the_bench_reads_drops_from_the_log_at_their_second_in_the_call(tmp_path):
    rb = _bench()
    data = _data(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    ws5 = [{"n": 7, "uuid": UUID_OLD, "offset_s": 10.0}]
    drops = rb.log_drops(data / "logs", work, ws5)[UUID_OLD]
    assert [(d["t"], d["logged"]) for d in drops] == [(10.0, "near-silent"), (14.3, "noise")]
    assert drops[0]["ws5"] == 7 and drops[1]["ws5"] is None and drops[1]["logged_share"] == 0.1
    assert list(work.iterdir()) == []  # the log's copy is removed


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
