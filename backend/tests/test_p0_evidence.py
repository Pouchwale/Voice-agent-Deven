"""The P0 evidence sheet (roadmap A2, tools/p0_evidence.py): one verdict per P0 behaviour per call, from the records.

The case that made it necessary (3 Dec): P0 went live at 10:25, the old start-all.bat started the pre-P0 code again at
10:38, and a status written an hour later still said P0 answered every call. A call must be judged by the backend start
right before it, not by the last release that was ever started.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from tools import p0_evidence as pe

P0_START = "2026-12-03 10:25:08,023 INFO app: release 22ca3a8c6496 (release; git 22ca3a8c6496); code D:\\r\\backend"
DIRTY_START = ("2026-12-03 10:25:08,023 INFO app: release 6808351c4ec2-dirty-8d254a73 (release; git 6808351c4ec2, "
               "DIRTY: uncommitted changes); code D:\\r\\backend")
OLD_START = "2026-12-03 10:38:21,648 WARNING app: Dashboard is local-only: set DASHBOARD_PASSWORD to allow access"


def _lines(*raw: str) -> list[tuple[datetime, str]]:
    return [(pe._at(r), r) for r in raw]


def _call(**kw) -> dict:
    base = {"id": 7, "uuid": "u7", "direction": "outbound", "channel": "phone", "status": "completed",
            "end_reason": "user_hangup", "lead_id": 3, "created_at": "2026-12-03T05:00:56Z",
            "started_at": "2026-12-03T05:00:56Z", "ended_at": "2026-12-03T05:06:41Z", "duration_sec": 345,
            "metrics": json.dumps({"discarded": [{"why": "near-silent", "text": "हम्म।", "level": 603}],
                                   "guard": [{"turn": 9, "kind": "untraceable_number", "said": "100 ग्राम से 250 ग्राम",
                                              "spoken": "..."}]})}
    base.update(kw)
    return base


TURNS = [{"role": "agent", "text": "नमस्ते", "heard_ms": None}, {"role": "user", "text": "हाँ जी", "heard_ms": None},
         {"role": "agent", "text": "आपका product?", "heard_ms": 2300}, {"role": "user", "text": "pouch", "heard_ms": None},
         {"role": "agent", "text": "जी बताइए", "heard_ms": 2100}]
GATE = "2026-12-03 10:30:55,489 INFO compliance: compliance: lead 3 (manual) may be called: ok"


def _verdicts(sheet: dict) -> dict:
    return {r["behaviour"]: r["verdict"] for r in sheet["rows"]}


def test_a_p0_call_gets_its_verdicts_from_the_records():
    v = _verdicts(pe.evaluate(_call(), TURNS, _lines(P0_START, GATE), []))
    assert v["Code that ran the call"] == pe.PASS
    assert v["Compliance gate before the dial"] == pe.PASS
    assert v["Wait measured per reply"] == pe.PASS  # both answers measured; the greeting has no wait to measure
    assert v["No real answer thrown away"] == pe.PASS  # one 'हम्म' dropped, nothing of 3+ words
    assert v["Numbers only from our facts"] == pe.CHECK  # a person checks the replaced sentence
    assert v["Provider failure handled"] == pe.NONE and v["Drain waits for the live call"] == pe.NONE
    assert v["Who ended the call"] == pe.PASS


def test_a_call_after_an_old_start_is_not_p0_even_when_a_release_started_earlier():
    late = _call(started_at="2026-12-03T05:10:00Z", created_at="2026-12-03T05:10:00Z")  # 10:40, after the 10:38 start
    v = _verdicts(pe.evaluate(late, TURNS, _lines(P0_START, OLD_START), []))
    assert v["Code that ran the call"] == pe.FAIL
    v = _verdicts(pe.evaluate(_call(), TURNS, _lines(DIRTY_START, GATE), []))  # a release with uncommitted changes
    assert v["Code that ran the call"] == pe.CHECK


def test_missing_records_fail_and_a_dropped_sentence_is_checked():
    call = _call(metrics=json.dumps({"discarded": [{"why": "no voice", "text": "regular pouch से।", "level": 0}]}))
    no_wait = [dict(t, heard_ms=None) for t in TURNS]
    v = _verdicts(pe.evaluate(call, no_wait, _lines(P0_START), []))  # no gate line before the dial
    assert v["Compliance gate before the dial"] == pe.FAIL
    assert v["Wait measured per reply"] == pe.FAIL
    assert v["No real answer thrown away"] == pe.CHECK
    inbound = _call(direction="inbound", end_reason="agent_ended")
    sheet = pe.evaluate(inbound, TURNS, _lines(P0_START), [], scenario="S8")
    v = _verdicts(sheet)
    assert v["Compliance gate before the dial"] == pe.NONE  # an inbound call is not dialed
    assert v["Who ended the call"] == pe.PASS and v["Scenario S8"] == pe.CHECK  # S8: they said goodbye, then she ended
    assert _verdicts(pe.evaluate(inbound, TURNS, _lines(P0_START), []))["Who ended the call"] == pe.CHECK


def test_the_tool_reads_a_snapshot_and_the_log_and_writes_the_sheet(tmp_path):
    db = tmp_path / "voice_agent.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE calls (id INTEGER PRIMARY KEY, uuid TEXT, direction TEXT, channel TEXT, status TEXT,
            end_reason TEXT, lead_id INTEGER, created_at TEXT, started_at TEXT, ended_at TEXT, duration_sec REAL,
            metrics TEXT);
        CREATE TABLE transcript_turns (id INTEGER PRIMARY KEY, call_id INTEGER, role TEXT, text TEXT,
            offset_ms INTEGER, interrupted INTEGER, heard_ms INTEGER);
        CREATE TABLE alerts (id INTEGER PRIMARY KEY, kind TEXT, created_at TEXT, delivered INTEGER, error TEXT);""")
    c = _call()
    conn.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", tuple(c[k] for k in (
        "id", "uuid", "direction", "channel", "status", "end_reason", "lead_id", "created_at", "started_at",
        "ended_at", "duration_sec", "metrics")))
    for i, t in enumerate(TURNS):
        conn.execute("INSERT INTO transcript_turns (call_id, role, text, offset_ms, interrupted, heard_ms) "
                     "VALUES (7,?,?,?,0,?)", (t["role"], t["text"], i * 1000, t["heard_ms"]))
    conn.execute("INSERT INTO alerts (kind, created_at, delivered, error) VALUES ('campaign_paused', "
                 "'2026-12-03T05:02:00Z', 0, 'no channel set')")
    conn.commit()
    conn.close()
    log = tmp_path / "logs" / "backend.log"
    log.parent.mkdir()
    log.write_text("\n".join([P0_START, GATE, "2026-12-03 10:32:00,000 WARNING alerts: ALERT campaign_paused: x"]) + "\n",
                   encoding="utf-8")
    out = tmp_path / "out"
    assert pe.main(["--db", str(db), "--log", str(log), "--call", "7", "--out", str(out)]) == 0
    sheet = json.loads((out / "evidence.json").read_text(encoding="utf-8"))[0]
    v = _verdicts(sheet)
    assert v["Code that ran the call"] == pe.PASS and v["Alert to a person"] == pe.CHECK
    assert "NOT delivered: no channel set" in next(r["evidence"] for r in sheet["rows"] if r["p0"] == "P-4")
    assert "| Compliance gate before the dial | T-12 | PASS |" in (out / "evidence.md").read_text(encoding="utf-8")
