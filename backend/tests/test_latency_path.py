"""S2-4 (SUPER CHAT_2): tools/latency_path.py, P50 / P95 / P99 of each step from the customer's last word to Tara's first
sound, from log copies and the saved speech traces. A step with no data says NOT MEASURED."""
from __future__ import annotations

import json
import sqlite3

from tools import latency_path

# the session's own log format (session._log_turn_timing), two real lines of 24 Nov and one of 1 Dec
LOG = """2026-11-24 15:07:58,365 INFO session: timing on 15edd008, turn 2 (ms after their voice ended): speech end 637, final 815, reply start 861, first word 3388 (request 1), words to voice 3389, first audio 3961, heard from 3961, filler 1067
2026-11-24 15:08:20,060 INFO session: timing on 15edd008, turn 3 (ms after their voice ended): speech end 1920, final 2171, reply start 2219, first word 3024 (request 1), words to voice 3081, first audio 3408, heard from 3408, filler 2664
2026-12-01 11:02:03,000 INFO session: timing on aa11, turn 4 (ms after speech end): speech end 0, final 180, reply start -, first word 900 (early reply), words to voice 950, first audio 1400, heard from 1400, filler -; early reply used, voice socket ready
2026-12-01 11:02:04,000 INFO session: something else
"""


def test_log_lines_are_read_step_by_step(tmp_path):
    (tmp_path / "backend.log").write_text(LOG, encoding="utf-8")
    (tmp_path / "backend.log.1").write_text(LOG.splitlines()[0] + "\n", encoding="utf-8")  # rotated copy: counted once
    turns = latency_path.from_logs(tmp_path)
    assert len(turns) == 3
    assert turns[0]["final"] == 815 and turns[0]["first_token"] == 3388 and turns[0]["heard"] == 3961
    assert turns[2]["reply_start"] is None and turns[2]["base"] == "speech end"


def test_percentiles_and_own_shares_and_not_measured(tmp_path):
    (tmp_path / "backend.log").write_text(LOG, encoding="utf-8")
    s = latency_path.summarise(latency_path.from_logs(tmp_path))
    assert s["cumulative"]["final transcript"] == {"n": 3, "p50": 815, "p95": 2171, "p99": 2171}
    assert s["own_share"]["first voice audio"]["p50"] == 450  # first audio - words to voice: 572, 327, 450
    empty = latency_path.summarise([])
    assert empty["cumulative"]["first audio heard"] == "NOT MEASURED"


def test_saved_speech_traces_are_read_too(tmp_path):
    db = tmp_path / "copy.db"
    con = sqlite3.connect(db)
    con.execute("create table calls (uuid text, started_at text, metrics text)")
    con.execute("create table transcript_turns (heard_ms int)")
    trace = [{"turn": 1, "voice_end_ms": 10000, "speech_end_ms": 10600, "final_ms": 10800, "start_ms": 10850,
              "first_word_ms": 11900, "sent_ms": 12000, "first_audio_ms": 12400, "heard_from_ms": 12400, "cut": False},
             {"turn": 2, "voice_end_ms": None, "speech_end_ms": None, "cut": False},
             {"turn": 3, "voice_end_ms": 20000, "final_ms": 20500, "cut": True}]
    con.execute("insert into calls values ('u1', '2026-12-05 10:00', ?)", (json.dumps({"speech_trace": trace}),))
    con.executemany("insert into transcript_turns values (?)", [(2100,), (2900,)])
    con.commit()
    con.close()
    turns, heard = latency_path.from_db(db, set())
    assert len(turns) == 1 and turns[0]["final"] == 800 and turns[0]["heard"] == 2400 and turns[0]["day"] == "2026-12-05"
    assert heard == [2100, 2900]
    assert latency_path.main(["--db", str(db), "--json", str(tmp_path / "out.json")]) == 0
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["all"]["cumulative"]["AI first token"]["p50"] == 1900


def test_percentiles_are_the_dashboards_nearest_rank():
    from app.services.reporting import _pct

    for values in (list(range(1, 11)), [5, 1, 9, 3], list(range(100, 3000, 37))):
        for q in (0.5, 0.95, 0.99):
            assert latency_path.pct(values, q) == _pct(values, q)
    assert latency_path.pct(list(range(1, 11)), 0.5) == 5
