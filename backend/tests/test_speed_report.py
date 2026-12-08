"""Wave 4, S1: tools/speed_report.py, the repeatable measure of the customer's wait with the interruptions beside it,
and the switches a call ran with in its stamp (services/stamp.py), so a call is never counted in the wrong round."""
from __future__ import annotations

import json
import sqlite3

import pytest

from app.config import Settings
from app.services import stamp as version_stamp
from tools import speed_report


def _reply(turn, voice_end, *, end=600, final=200, start=50, word=1000, sent=50, audio=150, early="none (not started)",
           source="request 1", filler=True, **more):
    """One saved reply: each step given as its own length in ms, as the session saves them (ms from the call's start)."""
    speech_end = voice_end + end
    final_at = speech_end + final
    start_at = final_at + start
    word_at = start_at + word
    sent_at = word_at + sent
    audio_at = sent_at + audio
    return {"turn": turn, "lines": [turn], "cut": False, "early": early, "voice_end_ms": voice_end,
            "speech_end_ms": speech_end, "final_ms": final_at, "start_ms": start_at, "first_word_ms": word_at,
            "first_word_from": source, "filler_ms": start_at + 200 if filler else None, "sent_ms": sent_at,
            "first_audio_ms": audio_at, "heard_from_ms": audio_at, "heard_ms": audio_at - voice_end,
            "latency_ms": audio_at - speech_end, **more}


def _db(tmp_path, calls, name="copy.db"):
    db = tmp_path / name
    con = sqlite3.connect(db)
    con.execute("create table calls (id integer primary key, started_at text, metrics text, stamp text)")
    con.execute("create table transcript_turns (call_id int, heard_ms int)")
    for cid, metrics, stamp, waits in calls:
        con.execute("insert into calls values (?, '2026-12-08T05:00:00Z', ?, ?)",
                    (cid, json.dumps(metrics) if metrics is not None else None, json.dumps(stamp) if stamp else None))
        con.executemany("insert into transcript_turns values (?, ?)", [(cid, w) for w in waits])
    con.commit()
    con.close()
    return db


STAMP = {"release": "aaaaaaaaaaaa", "ai_model": "gpt-6-luna", "switches": []}


def _call(replies, **metrics):
    return {"speech_trace": replies, **metrics}


def test_the_wait_and_every_step_are_measured_on_their_own(tmp_path):
    replies = [_reply(1, 10_000, word=800), _reply(2, 20_000, word=1000), _reply(3, 30_000, word=2000, end=700)]
    db = _db(tmp_path, [(7, _call(replies), STAMP, [])])
    r = speed_report.build(speed_report.read_calls(db), [])["aaaaaaaaaaaa / gpt-6-luna"]
    assert r["wait"] == {"n": 3, "p50": 2050, "p95": 3150, "max": 3150}  # 600+200+50+word+50+150 (the third: 700)
    assert r["stages"]["first_word"] == {"n": 3, "p50": 1000, "p95": 2000, "max": 2000}
    assert r["stages"]["end_wait"]["max"] == 700 and r["stages"]["final"]["p50"] == 200
    assert r["stages"]["first_audio"]["p50"] == 150 and r["stages"]["on_line"]["p50"] == 0
    assert r["replies"] == 3 and r["wait_measured_from"] == {"their voice": 3}


def test_a_reply_cut_before_it_was_heard_counts_in_the_wait_but_not_in_the_steps(tmp_path):
    cut = _reply(2, 20_000) | {"cut": True}
    db = _db(tmp_path, [(7, _call([_reply(1, 10_000), cut]), STAMP, [])])
    r = speed_report.build(speed_report.read_calls(db), [])["aaaaaaaaaaaa / gpt-6-luna"]
    assert r["wait"]["n"] == 2 and r["replies"] == 1  # they waited that long all the same
    assert r["interruptions"]["replies_cut_while_being_made"] == 1 and r["stages"]["first_word"]["n"] == 1


def test_the_early_start_and_the_fillers_are_counted_by_outcome(tmp_path):
    replies = [_reply(1, 10_000, early="used", source="early reply", filler=False),
               _reply(2, 20_000, early="written during the check", source="early reply"),
               _reply(3, 30_000, early="words differ"), _reply(4, 40_000), _reply(5, 50_000, source="request 2")]
    db = _db(tmp_path, [(7, _call(replies), STAMP, [])])
    r = speed_report.build(speed_report.read_calls(db), [])["aaaaaaaaaaaa / gpt-6-luna"]
    assert r["early"]["used"] == 2 and r["early"]["of"] == 5
    assert r["early"]["by_outcome"] == {"none (not started)": 2, "used": 1, "written during the check": 1,
                                        "words differ": 1}
    assert r["fillers"] == {"played": 4, "of": 5}
    assert r["first_words_from"] == {"early reply": 2, "request 1": 2, "request 2": 1}


def test_speed_is_shown_next_to_what_it_must_not_cost(tmp_path):
    first, second = _reply(1, 10_000), _reply(2, 20_000, cut_playing=True)
    began = first["heard_from_ms"]
    lines = [{"n": 1, "what": "answered", "from_ms": 8_000},
             {"n": 2, "what": "joined", "from_ms": began + 900},       # they went on 0.9 s after she began
             {"n": 3, "what": "reaction", "from_ms": second["heard_from_ms"] + 300},   # a "हाँ" while she talks: fine
             {"n": 4, "what": "near_silent", "from_ms": second["heard_from_ms"] + 400},  # a sound the gate dropped
             {"n": 5, "what": "answered", "from_ms": second["heard_from_ms"] + 1501}]    # just outside the window
    metrics = _call([first, second], lines=lines, barge_ins=3, replies_held=4, false_starts=1, discarded=[{}, {}],
                    line_counts={"answered": 2, "joined": 1, "reaction": 1, "near_silent": 1, "no_final": 1,
                                 "unanswered": 1})
    db = _db(tmp_path, [(7, metrics, STAMP, [])])
    i = speed_report.build(speed_report.read_calls(db), [])["aaaaaaaaaaaa / gpt-6-luna"]["interruptions"]
    assert i["they_spoke_again_right_after_she_began"] == 1
    assert i["replies_cut_while_playing"] == 1 and i["replies_taken_back"] == 4
    assert i["replies_started_again_after_a_short_sound"] == 1 and i["interruptions_by_the_customer"] == 3
    assert i["customer_lines"] == 7 and i["lines_lost"] == 2 and i["sounds_not_answered"] == 2


def test_rounds_are_columns_and_a_call_that_is_not_there_is_an_error(tmp_path):
    on = STAMP | {"switches": ["end_of_turn_v1"]}
    db = _db(tmp_path, [(1, _call([_reply(1, 10_000, end=600)]), STAMP, []),
                        (2, _call([_reply(1, 10_000, end=300)]), on, []),
                        (3, _call([_reply(1, 10_000, end=300)]), on, [])])
    calls = speed_report.read_calls(db)
    r = speed_report.build(calls, [("before", {1}), ("end of turn", {2, 3})])
    assert list(r) == ["before", "end of turn"]
    assert r["before"]["wait"]["p50"] == 2050 and r["end of turn"]["wait"]["p50"] == 1750
    assert r["before"]["switches_on"] == {"none": 1} and r["end of turn"]["switches_on"] == {"end_of_turn_v1": 2}
    assert r["end of turn"]["call_ids"] == [2, 3]
    with pytest.raises(ValueError, match="no answered call with id 9"):
        speed_report.build(calls, [("next", {3, 9})])
    # with no round named, a switch that was on makes its own column: never mixed with the calls made without it
    assert set(speed_report.build(calls, [])) == {"aaaaaaaaaaaa / gpt-6-luna",
                                                  "aaaaaaaaaaaa / gpt-6-luna / end_of_turn_v1"}
    assert speed_report.parse_ids("109-112, 115") == {109, 110, 111, 112, 115}
    with pytest.raises(ValueError):
        speed_report.parse_ids("112-109")


def test_what_nobody_recorded_says_not_measured(tmp_path):
    # a call from before the speech trace: only the dashboard's wait of each turn exists; and one with no stamp at all
    db = _db(tmp_path, [(1, {"turns": 4, "barge_ins": 2}, None, [1900, 2400, 3100]), (2, None, None, [])])
    calls = speed_report.read_calls(db)
    assert [c["id"] for c in calls] == [1]  # a call that was never answered has no metrics: not a call to measure
    r = speed_report.build(calls, [])["before stamps"]
    assert r["wait"] == {"n": 3, "p50": 2400, "p95": 3100, "max": 3100}
    assert r["replies"] == speed_report.NM and r["early"] == speed_report.NM and r["ai"] == speed_report.NM
    assert r["stages"]["first_word"] == speed_report.NM
    assert r["interruptions"]["replies_cut_while_playing"] == speed_report.NM
    assert r["interruptions"]["interruptions_by_the_customer"] == 2
    assert r["interruptions"]["replies_taken_back"] == speed_report.NM
    assert r["switches_on"] == {"not recorded": 1}
    text = speed_report.render({"before stamps": r})
    assert "NOT MEASURED" in text and "1.90 / 3.10 / 3.10" not in text and "2.40 / 3.10 / 3.10" in text


def test_the_ai_requests_and_cost_are_per_call(tmp_path):
    usage = {"ai_requests": 100, "ai_stopped": 30, "ai_failed": 0, "input_tokens": 400_000, "cached_tokens": 300_000,
             "output_tokens": 5_000, "ai_usd": 0.012, "by_kind": {"reply": 60, "line_reader": 40}, "voice_chars": 3_000,
             "stt_sec": 300.0}
    half = usage | {"ai_requests": 50, "ai_stopped": 10, "ai_usd": 0.004, "by_kind": {"reply": 20}, "voice_chars": 1_000,
                    "stt_sec": 60.0}
    db = _db(tmp_path, [(1, _call([_reply(1, 10_000)], usage=usage), STAMP, []),
                        (2, _call([_reply(1, 10_000)], usage=half), STAMP, [])])
    ai = speed_report.build(speed_report.read_calls(db), [])["aaaaaaaaaaaa / gpt-6-luna"]["ai"]
    assert ai["reply_requests_per_call"] == 40.0 and ai["requests_stopped_early_per_call"] == 20.0
    assert ai["cached_share"] == 0.75 and ai["usd_per_call"] == 0.008 and ai["voice_characters_per_call"] == 2000
    assert ai["speech_recognition_minutes_per_call"] == 3.0 and ai["input_tokens_per_request"] == 5333


def test_the_live_database_is_only_ever_read_through_a_copy(tmp_path, capsys, monkeypatch):
    live = _db(tmp_path, [(1, _call([_reply(1, 10_000)]), STAMP, [])], name="live.db")
    before = live.read_bytes()
    read, real = [], speed_report.read_calls
    monkeypatch.setattr(speed_report, "read_calls", lambda db, since="": read.append(db) or real(db, since))
    assert speed_report.main(["--live", str(live), "--round", "baseline=1"]) == 0
    out = capsys.readouterr().out
    assert "baseline" in out and "2.05 / 2.05 / 2.05" in out
    assert len(read) == 1 and read[0].resolve() != live.resolve()  # the report read the copy, never the live file
    assert not read[0].exists()                                    # and the copy is gone afterwards
    assert live.read_bytes() == before and sorted(p.name for p in tmp_path.iterdir()) == ["live.db"]
    assert speed_report.main(["--live", str(live), "--round", "baseline=1-2"]) == 2  # call 2 is not there
    assert "no answered call with id 2" in capsys.readouterr().err
    with pytest.raises(SystemExit):  # one source, never both
        speed_report.main(["--live", str(live), "--db", str(live)])


def test_the_stamp_names_the_round_switches_that_were_on(monkeypatch):
    cfg = {"voice": "aparna_hi_customer", "caller_memory": False}
    assert version_stamp.dial(cfg, 41, direction="inbound", purpose=None)["switches"] == []
    monkeypatch.setattr(version_stamp.settings, "end_of_turn_v1", True)
    monkeypatch.setattr(version_stamp.settings, "early_reply_v2", True)
    assert version_stamp.dial(cfg, 41, direction="inbound", purpose=None)["switches"] == ["early_reply_v2",
                                                                                          "end_of_turn_v1"]
    # every name is a real on/off switch that is off unless the keys file turns it on: a renamed one fails here
    for name in version_stamp.ROUND_SWITCHES:
        field = Settings.model_fields[name]
        assert field.annotation is bool and field.default is False, name
    assert "switches" not in version_stamp.FIELDS  # older calls are not "missing" it
