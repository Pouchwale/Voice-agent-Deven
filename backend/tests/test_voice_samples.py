"""S2-5 (SUPER CHAT_2): tools/voice_samples.py, the paid listening samples of SPEAKABLE_ENGLISH_V1, against a fake voice."""
from __future__ import annotations

import base64
import json
import sqlite3

import httpx
import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import sarvam
from app.services.audio import wav_bytes
from tools import ai_budget, voice_samples


def _db(tmp_path):
    db = tmp_path / "copy.db"
    con = sqlite3.connect(db)
    con.execute("create table agent_settings (id int, data text)")
    con.execute("insert into agent_settings values (1, ?)",
                (json.dumps({**DEFAULT_AGENT_SETTINGS, "voice": "aparna_hi_customer"}),))
    con.execute("create table transcript_turns (id int, call_id int, role text, text text)")
    con.executemany("insert into transcript_turns values (?, ?, 'agent', ?)", [
        (1, 21, "Okay, just to confirm, you would like the call at 10 AM, right? हाँ जी।"),
        (2, 22, "जी, 5000 pieces हो जाएँगे।"),          # Hindi: not a sample
        (3, 23, "Thank you for your time!"),            # English, said the same both ways: not a sample
    ])
    con.commit()
    con.close()
    return db


def test_only_english_sentences_said_differently_are_picked(tmp_path):
    before = sarvam.settings.speakable_english_v1
    cfg, lines = voice_samples.pick(_db(tmp_path))
    assert [x["written"] for x in lines] == ["Okay, just to confirm, you would like the call at 10 AM, right?"]
    assert lines[0]["fixed"] == "Okay, just to confirm, you would like the call at 10 AM, right?"
    assert "दस" in lines[0]["today"]
    assert sarvam.settings.speakable_english_v1 is before  # left as it was


def test_nothing_is_sent_without_limits_and_each_take_is_counted(tmp_path, monkeypatch):
    db, out = _db(tmp_path), tmp_path / "samples"
    with pytest.raises(SystemExit, match="Nothing was sent"):
        voice_samples.main(["--db", str(db), "--out", str(out)])
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"audios": [base64.b64encode(wav_bytes(b"\x10\x00" * 4000, 8000)).decode()]})

    monkeypatch.setattr(sarvam, "_http", httpx.AsyncClient(base_url="http://sarvam.test",
                                                           transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(sarvam.settings, "sarvam_api_key", "test")
    monkeypatch.setattr(ai_budget, "SARVAM_LOG", tmp_path / "sarvam-usage.csv")
    assert voice_samples.main(["--db", str(db), "--out", str(out), "--max-requests", "2", "--max-chars", "500"]) == 0
    lines = json.loads((out / "lines.json").read_text(encoding="utf-8"))
    assert sent == [lines[0]["today"], lines[0]["fixed"]]  # each version once, as written for the voice
    assert (out / "01_today.wav").exists() and (out / "01_fixed.wav").exists() and (out / "index.html").exists()
    assert (tmp_path / "sarvam-usage.csv").read_text(encoding="utf-8").count("voice_samples") == 2
    voice_samples.main(["--db", str(db), "--out", str(out), "--max-requests", "1", "--max-chars", "100"])
    assert len(sent) == 2  # a second run sends nothing more
