"""S2-3 (SUPER CHAT_2): tools/stt_bench.py, the speech-recognition benchmark on real customer lines, tested against a
fake Sarvam server (no request leaves this PC). The paid run itself waits for the user's OK."""
from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import urllib.parse
import wave
from pathlib import Path

import pytest
from websockets.asyncio.server import serve

from app.defaults import DEFAULT_AGENT_SETTINGS
from tools import ai_budget, stt_bench

VOICE = Path(__file__).parent / "data" / "heer_voice_8k.wav"


def _voice() -> bytes:
    with wave.open(str(VOICE)) as w:
        return w.readframes(w.getnframes())


def _copies(tmp: Path) -> tuple[Path, Path]:
    """A database copy and a recordings copy: one phone call whose customer said one line (2 s) ending at 3.0 s."""
    rec = tmp / "recordings"
    rec.mkdir()
    voice = _voice()
    pad = b"\x00\x00" * 8000  # 1 s of silence
    cust = pad + voice + pad * 3
    stereo = b"".join(cust[i:i + 2] + b"\x00\x00" for i in range(0, len(cust), 2))
    with wave.open(str(rec / "abc.wav"), "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(8000)
        w.writeframes(stereo)
    db = tmp / "copy.db"
    con = sqlite3.connect(db)
    con.execute("create table agent_settings (id int, data text)")
    con.execute("insert into agent_settings values (1, ?)", (json.dumps(DEFAULT_AGENT_SETTINGS),))
    con.execute("create table calls (id int, channel text, recording_path text)")
    con.execute("insert into calls values (7, 'phone', 'recordings/abc.wav')")
    con.execute("create table transcript_turns (id int, call_id int, role text, offset_ms int, text text)")
    con.execute("insert into transcript_turns values (70, 7, 'user', 3800, 'मुझे 5000 standup pouch चाहिए')")
    con.commit()
    con.close()
    return db, rec


def test_a_line_is_cut_from_its_voice_back_to_the_pause_before_it(tmp_path):
    db, rec = _copies(tmp_path)
    pcm = stt_bench.customer_pcm(rec / "abc.wav")
    start, end = stt_bench.cut_line(pcm, 3800)
    assert 0.6 <= start / 8000 <= 1.0 and 2.9 <= end / 8000 <= 3.05  # 0.3 s before the voice, to its end


def test_pick_writes_the_clips_and_a_private_labelling_page(tmp_path):
    db, rec = _copies(tmp_path)
    out = tmp_path / "bench"
    lines = stt_bench.pick(db, rec, out)
    assert len(lines) == 1 and set(lines[0]["kinds"]) >= {"number", "packaging", "hindi-english"}
    assert (out / "clips" / "line01.wav").exists()
    sheet = (out / "sheet.html").read_text(encoding="utf-8")
    assert "PRIVATE" in sheet and "labels.json" in sheet and 'data-n="1"' in sheet
    assert "<details><summary>what Tara heard</summary>" in sheet  # hidden until they open it: no copying
    vocab = json.loads((out / "lines.json").read_text(encoding="utf-8"))["vocabulary"]
    assert 0 < len(vocab) <= 50


def test_the_plan_prices_every_stream_and_nothing_is_sent_without_limits(tmp_path, capsys):
    db, rec = _copies(tmp_path)
    out = tmp_path / "bench"
    stt_bench.pick(db, rec, out)
    assert stt_bench.PRICE_INR_PER_MIN == 0.49  # Sarvam's listed realtime price (sarvam.ai/api-pricing, 5 Dec 2026)
    p = stt_bench.plan(out, ["live", "vocabulary"])
    sec = json.loads((out / "lines.json").read_text(encoding="utf-8"))["lines"][0]["sec"]
    assert p["requests"] == 2 and p["audio_min"] == round((sec + stt_bench.TAIL_SEC) * 2 / 60, 1)
    assert p["inr"] == round((sec + stt_bench.TAIL_SEC) * 2 / 60 * stt_bench.PRICE_INR_PER_MIN, 2)
    with pytest.raises(SystemExit, match="Nothing was sent"):
        stt_bench.main(["run", "--out", str(out), "--configs", "live"])
    assert not (out / "results.json").exists()


class _FakeSarvam:
    """Hears the line once the sound stops: a final ~150 ms after the last voiced piece. With key terms in its URL it
    also writes one of them nobody said (the 30 Nov failure)."""

    def __init__(self):
        self.urls: list[dict] = []

    async def __call__(self, ws):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(ws.request.path).query))
        self.urls.append(q)
        voiced, said = 0, False
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("event") != "audio_input":
                continue
            chunk = base64.b64decode(msg["audio"])
            if chunk.strip(b"\xff\x7f"):
                voiced += 1
            elif voiced and not said:
                said = True
                text = "मुझे 5000 standup pouch चाहिए"
                if "keyterms" in q:
                    text += " " + json.loads(q["keyterms"])[0]
                await ws.send(json.dumps({"event": "transcript.final", "text": text}))


def test_a_run_streams_each_line_per_config_within_the_budget_and_scores_it(tmp_path, monkeypatch):
    db, rec = _copies(tmp_path)
    out = tmp_path / "bench"
    stt_bench.pick(db, rec, out)
    monkeypatch.setattr(ai_budget, "SARVAM_LOG", tmp_path / "sarvam-usage.csv")
    monkeypatch.setattr(stt_bench, "SPEED", 4.0)
    monkeypatch.setattr(stt_bench.settings, "sarvam_stt_model", "saaras:v4")
    monkeypatch.setattr(stt_bench.settings, "sarvam_stt_keyterms", "")
    server = _FakeSarvam()

    async def serve_while(fn):
        async with serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(stt_bench.settings, "sarvam_ws_url", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            await asyncio.to_thread(fn)

    asyncio.run(serve_while(lambda: stt_bench.main(["run", "--out", str(out), "--configs", "live", "vocabulary",
                                                    "--max-requests", "2", "--max-audio-min", "1"])))
    assert len(server.urls) == 2 and "keyterms" not in server.urls[0] and "keyterms" in server.urls[1]
    assert server.urls[0]["encoding"] == "mulaw" and server.urls[0]["sample_rate"] == "8000"
    usage = (tmp_path / "sarvam-usage.csv").read_text(encoding="utf-8")
    assert usage.count("stt_bench") == 2  # every stream in the record
    results = json.loads((out / "results.json").read_text(encoding="utf-8"))
    # from the end of the line's audio (the fake answers at once), not from its start (2.3 s of audio at 4x: ~575 ms)
    assert results["live/1"]["to_final_ms"] is not None and results["live/1"]["to_final_ms"] < 300

    unlabelled = stt_bench.score(out, None)
    assert unlabelled["configs"]["live"]["wer"].startswith("NOT MEASURED")
    assert unlabelled["configs"]["vocabulary"]["terms_not_in_live_output"] == 1  # the term nobody said is counted
    labelled = stt_bench.score(out, {"1": "मुझे 5000 standup pouch चाहिए"})
    assert labelled["configs"]["live"]["wer"] == 0.0 and labelled["configs"]["live"]["numbers_exact"] == "1/1"
    assert labelled["configs"]["vocabulary"]["inserted_words"] >= 1
    assert labelled["configs"]["live"]["packaging_terms_recognised"] == "1/1"

    # a second run sends nothing more (results are kept) and a smaller budget stops before sending
    asyncio.run(serve_while(lambda: stt_bench.main(["run", "--out", str(out), "--configs", "live",
                                                    "--max-requests", "1", "--max-audio-min", "1"])))
    assert len(server.urls) == 2


def test_the_configs_use_codes_sarvam_accepts():
    # 5 Dec: "unknown" was refused for all 40 lines ("Supported values: auto, hi-IN, ... gu-IN ...")
    assert {c.get("language_code", "hi-IN") for c in stt_bench.CONFIGS.values()} <= {"auto", "hi-IN", "en-IN", "gu-IN"}


def test_scoring_helpers():
    assert stt_bench.wer("मुझे 500 pouch चाहिए", "मुझे 5000 pouch चाहिए") == 0.25
    assert stt_bench.numbers("10,000 और 5") == ["10000", "5"]
    assert stt_bench.script_share("abc अब")["latin"] == 0.6
