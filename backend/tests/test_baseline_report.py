"""tools/baseline_report.py: every number on a small known log and database, worked out by hand (WS1 of the P0 plan).

The live run (the audit's figures) is an acceptance check made by hand on a read-only snapshot; these tests pin the
arithmetic, the parsing of each production log line, and that the tool never changes the database it reads."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, time

from tools import baseline_report as br

OLD_LOG = """\
2026-11-24 09:00:00,000 INFO inbound_sync: sync
2026-11-24 09:40:00,000 INFO session: timing on aaa, turn 1 (ms after their voice ended): speech end 600, final 800, reply start 850, first word 2000 (request 1), words to voice 2100, first audio 2500, heard from 2500, filler 1400; early reply none (not started), voice socket ready
"""
NEW_LOG = """\
2026-11-24 09:41:00,000 INFO session: timing on aaa, turn 2 (ms after their voice ended): speech end 700, final 900, reply start 950, first word 1950 (request 2), words to voice 2050, first audio 2450, heard from 2600, filler -; early reply words differ, voice socket ready
2026-11-24 09:42:00,000 INFO session: timing on bbb, turn 1 (ms after speech end): speech end 0, final 200, reply start 250, first word 900 (early reply), words to voice 1000, first audio 1400, heard from 1400, filler -; early reply used, voice socket ready
2026-11-24 09:43:00,000 INFO session: reply held on aaa: the customer went on talking
2026-11-24 09:43:30,000 INFO session: reply held on bbb: the customer went on talking
2026-11-24 09:44:00,000 WARNING session: LLM first word > 1.2 s on aaa: a second request races the first
2026-11-24 09:45:00,000 INFO session: near-silent speech ignored on aaa (level 0): ठीक है ठीक है 1000 पीसेस
2026-11-24 09:46:00,000 INFO session: near-silent speech ignored on aaa (level 700): हाँ
2026-11-24 09:47:00,000 INFO session: no voice behind it on aaa (5% voice-like): ignored as noise: हाँ।
2026-11-24 09:48:00,000 INFO session: message read on aaa, waited 1.36 s: ['product'], products 1, wants talk
2026-11-24 09:50:00,000 INFO session: session aaa ending: agent_ended
2026-11-24 09:50:01,500 INFO telephony.router: hangup webhook aaa: {'CallStatus': 'completed', 'HangupCause': 'NORMAL_CLEARING', 'HangupCauseCode': '4010', 'Duration': '600'}
2026-11-24 10:00:00,000 INFO inbound_sync: sync
2026-11-24 12:00:00,000 INFO inbound_sync: sync
2026-11-25 09:00:00,000 INFO inbound_sync: sync after the period
"""
SINCE = datetime(2026, 11, 24)
UNTIL = datetime(2026, 11, 24, 19, 30)
WINDOW = (time(9, 30), time(19, 30))


def _logs(tmp_path):
    folder = tmp_path / "logs"
    folder.mkdir()
    (folder / "backend.log.1").write_text(OLD_LOG, encoding="utf-8")
    (folder / "backend.log").write_text(NEW_LOG, encoding="utf-8")
    return br.log_files(folder / "backend.log")


def _db(tmp_path):
    path = tmp_path / "voice_agent.db"
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE calls (id INTEGER PRIMARY KEY, uuid TEXT, channel TEXT, direction TEXT, status TEXT,
                            end_reason TEXT, started_at TEXT, answered_at TEXT, created_at TEXT, campaign_id INTEGER,
                            error TEXT, metrics TEXT);
        CREATE TABLE transcript_turns (id INTEGER PRIMARY KEY, call_id INTEGER, role TEXT, latency_ms INTEGER);
        CREATE TABLE agent_settings (id INTEGER PRIMARY KEY, data TEXT);
    """)
    guard = [{"turn": 2, "kind": "money", "said": "...", "spoken": "..."}]
    rows = [
        # 09:45 IST, campaign, a guard replacement, background and noise counts
        (1, "aaa", "phone", "outbound", "completed", "agent_ended", "2026-11-24T04:15:00.000Z",
         "2026-11-24T04:15:05.000Z", "2026-11-24T04:15:00.000Z", 7, None,
         json.dumps({"user_words": 12, "guard": guard, "background_ignored": 2, "noise_ignored": 1})),
        # 08:00 IST "Call now", before the window opens, and the provider could not be reached
        (2, "bbb", "phone", "outbound", "failed", "error", "2026-11-24T02:30:00.000Z", None,
         "2026-11-24T02:30:00.000Z", None, "Plivo make-call failed: Plivo could not be reached (ConnectTimeout)", None),
        # inbound, ended by an error after the customer had spoken
        (3, "ccc", "phone", "inbound", "completed", "error", "2026-11-24T06:00:00.000Z", "2026-11-24T06:00:02.000Z",
         "2026-11-24T06:00:00.000Z", None, "OpenAI quota exceeded", json.dumps({"user_words": 5})),
        # the next day: outside the period
        (4, "ddd", "phone", "outbound", "completed", "user_hangup", "2026-11-25T05:00:00.000Z",
         "2026-11-25T05:00:03.000Z", "2026-11-25T05:00:00.000Z", None, None, json.dumps({"user_words": 3})),
        # a browser rehearsal: counted as a call, never in the phone figures
        (5, "eee", "browser", "outbound", "completed", "agent_ended", "2026-11-24T05:00:00.000Z",
         "2026-11-24T05:00:00.000Z", "2026-11-24T05:00:00.000Z", None, None,
         json.dumps({"user_words": 4, "guard": [{"kind": "order"}]})),
    ]
    conn.executemany("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.executemany("INSERT INTO transcript_turns (call_id, role, latency_ms) VALUES (?,?,?)",
                     [(1, "agent", 1900), (1, "agent", 2000), (1, "agent", 2100), (1, "user", None),
                      (4, "agent", 5000), (2, "agent", None)])
    conn.execute("INSERT INTO agent_settings VALUES (1, ?)",
                 (json.dumps({"call_window_start": "09:30", "call_window_end": "19:30"}),))
    conn.commit()
    conn.close()
    return path


def test_percentiles_interpolate_between_ranks():
    assert br.pct([1400, 2500, 2600], 50) == 2500
    assert br.pct([1400, 2500, 2600], 95) == 2590
    assert br.pct([1000, 1150], 50) == 1075
    assert br.pct([], 50) is None
    assert br.spread([None, 3]) == {"n": 1, "p50": 3, "p90": 3, "p95": 3, "p99": 3, "max": 3}


def test_rotated_logs_are_read_oldest_first(tmp_path):
    files = _logs(tmp_path)
    assert [f.name for f in files] == ["backend.log.1", "backend.log"]


def test_reply_wait_per_stage(tmp_path):
    lat = br.latency(br.read_log(_logs(tmp_path), SINCE, UNTIL).timing)
    assert (lat["turns"], lat["calls"]) == (3, 2)
    assert lat["heard"] == {"n": 3, "p50": 2500, "p90": 2580, "p95": 2590, "p99": 2598, "max": 2600}
    assert lat["share_heard_under_target"] == 33.3
    assert lat["first_sound"]["p50"] == 1400  # the filler is the first sound of turn 1
    assert lat["steps"]["reply_start_to_first_word (fresh request)"]["p50"] == 1075  # the early reply is left out
    assert lat["first_word_from"] == {"request 1": 1, "request 2": 1, "early reply": 1}
    assert lat["fillers_played"] == 1
    assert lat["early_reply"] == {"none (not started)": 1, "words differ": 1, "used": 1}
    assert lat["heard_by_day"] == {"2026-11-24": {"n": 3, "p50": 2500, "p95": 2590}}


def test_other_log_facts(tmp_path):
    r = br.build(None, _logs(tmp_path), SINCE, UNTIL, WINDOW)
    assert r["replies_taken_back"] == {"total": 2, "by_day": {"2026-11-24": 2}}
    assert r["second_ai_requests"] == 1
    assert r["discarded_as_near_silent"]["total"] == 2
    assert r["discarded_as_near_silent"]["three_words_or_more"] == [
        {"at": "2026-11-24 09:45:00", "level": 0, "text": "ठीक है ठीक है 1000 पीसेस", "words": 6}]
    assert r["noise_ignored"] == 1
    assert r["message_read_waits_s"] == {"n": 1, "p50": 1.36, "max": 1.36}
    assert r["silence_after_goodbye_s"] == {"n": 1, "p50": 1.5, "max": 1.5}
    assert "database" not in r


def test_uptime_counts_gaps_inside_calling_hours_only(tmp_path):
    facts = br.read_log(_logs(tmp_path), SINCE, UNTIL)
    up = br.uptime(facts.times, SINCE, UNTIL, WINDOW)
    # down: 09:30-09:40 (the gap 09:00-09:40 inside the window) + 10:00-12:00 + 12:00-19:30 (no line until the end)
    assert up["calling_hours"] == 10.0
    assert up["down_hours"] == 9.7  # 580 minutes
    assert up["up_share"] == 3
    assert up["by_day"] == {"2026-11-24": {"hours": 10.0, "down": 9.7}}


def test_database_facts(tmp_path):
    r = br.build(_db(tmp_path), _logs(tmp_path), SINCE, UNTIL, WINDOW)
    db = r["database"]
    assert db["calls"] == 4  # call 4 is on the next day
    assert db["phone_by_direction"] == {"outbound": 2, "inbound": 1}
    assert db["answered_phone_calls"] == 2
    assert db["dashboard_latency"]["p50"] == 2000 and db["dashboard_latency"]["n"] == 3
    assert db["dashboard_latency"]["share_under_target"] == 0.0
    assert db["outbound_outside_window"] == {"call_now": 1, "campaign": 0}
    assert db["dial_unreachable"] == {"total": 1, "by_error": {"ConnectTimeout": 1}}
    assert db["error_after_customer_spoke"] == {"total": 1, "causes": {"OpenAI quota exceeded": 1}}
    assert db["guard_replacements"] == {"money": 1}  # the browser call's guard event is not a phone call's
    assert (db["metrics_background_ignored"], db["metrics_noise_ignored"]) == (2, 1)


def test_the_database_is_never_written(tmp_path):
    path = _db(tmp_path)
    before = hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns
    br.build(path, _logs(tmp_path), SINCE, UNTIL, WINDOW)
    assert (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns) == before


def test_window_and_time_parsing():
    assert br.in_window(time(23, 30), (time(22, 0), time(6, 0)))  # a window across midnight
    assert not br.in_window(time(12, 0), (time(22, 0), time(6, 0)))
    assert br.parse_when("2026-12-02 16:05") == datetime(2026, 12, 2, 16, 5)
    assert br.parse_when("2026-12-02", end_of_day=True) == datetime(2026, 12, 3)
    assert br.utc_to_local("2026-12-01T11:56:27.109Z") == datetime(2026, 12, 1, 17, 26, 27, 109000)


def test_command_line_writes_both_reports(tmp_path):
    db, _ = _db(tmp_path), _logs(tmp_path)
    out = tmp_path / "out"
    code = br.main(["--db", str(db), "--log", str(tmp_path / "logs" / "backend.log"), "--since", "2026-11-24",
                    "--until", "2026-11-24 19:30", "--out", str(out)])
    assert code == 0
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["latency"]["heard"]["p50"] == 2500
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "| L-2 | Her answer heard after the customer's voice ends (P50 / P95) | 2,500 ms / 2,590 ms (n=3) |" in md
    assert "| T-1 | Backend up in calling hours (09:30-19:30) | 3% (0.3 of 10.0 h) |" in md
    assert "ठीक है ठीक है 1000 पीसेस" in md


def test_the_new_wait_column_is_read_when_the_database_has_it(tmp_path):
    db = _db(tmp_path)
    logs = _logs(tmp_path)
    assert br.build(db, logs, SINCE, UNTIL, WINDOW)["database"]["dashboard_wait"] == {
        "n": 0, "p50": None, "p90": None, "p95": None, "p99": None, "max": None, "share_under_target": None,
        "recorded": False}  # a database from before the new column
    conn = sqlite3.connect(str(db))
    conn.execute("ALTER TABLE transcript_turns ADD COLUMN heard_ms INTEGER")
    conn.executemany("UPDATE transcript_turns SET heard_ms = ? WHERE call_id = 1 AND role = 'agent' AND latency_ms = ?",
                     [(2550, 1900), (2650, 2000), (2750, 2100)])
    conn.commit()
    conn.close()
    wait = br.build(db, logs, SINCE, UNTIL, WINDOW)["database"]["dashboard_wait"]
    assert (wait["n"], wait["p50"], wait["recorded"], wait["share_under_target"]) == (3, 2650, True, 0.0)


def test_uptime_uses_the_installs_own_calling_window_unless_given(tmp_path):
    db = _db(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE agent_settings SET data = ?", (json.dumps({"call_window_start": "10:00",
                                                                    "call_window_end": "18:00"}),))
    conn.commit()
    conn.close()
    logs = _logs(tmp_path)
    assert br.build(db, logs, SINCE, UNTIL)["uptime"]["window"] == "10:00-18:00"
    assert br.build(db, logs, SINCE, UNTIL, WINDOW)["uptime"]["window"] == "09:30-19:30"
    assert br.build(None, logs, SINCE, UNTIL)["uptime"]["window"] == "09:30-19:30"  # no database: the README's hours


def test_missing_inputs_are_reported_not_crashed(tmp_path):
    assert br.main(["--db", str(tmp_path / "nope.db"), "--log", str(tmp_path / "nope.log")]) == 2
    assert br.main(["--no-db", "--log", str(tmp_path / "nope.log")]) == 2
