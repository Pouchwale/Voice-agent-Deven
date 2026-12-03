"""Keep every customer sentence (audit 2026-12-02, S-2; WS5 of the P0 plan): the noise gate, version 2.

The old gate measured a sentence against EnergyVAD's noise floor, which steady noise only ever raises: a voice at 1,310 RMS
over noise at 1,092 measured 0 and was thrown away as "near-silent" (128 times on the live calls since 14 Nov, among them
"ठीक है ठीक है 1000 पीसेस" at level 0). noise_gate_v2 measures against NoiseTracker (the quiet 10th percentile of the last
10 s, which follows the noise down as well as up) and keeps a clear sentence that is as loud as this customer usually is.
The far-TV rule (under 900 is near-silent) stays. All audio here is synthetic: tones, generated noise and the
benchmark's synthesised sentences (stt-benchmark/2026-11-25/clean), never a customer's voice."""
from __future__ import annotations

import asyncio
import math
import time
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.models import Call, Lead
from app.services import session as session_mod
from app.services.audio import NoiseTracker, voice_level, voiced_share
from app.services.call_manager import manager
from app.services.session import CallSession, background_v2

from .fakes import FakeSTT, FakeTransport, FakeTTSStream, ScriptedLLM, fake_tts_rest, tone

settings = get_settings()
RATE = 8000
FRAME = 160  # 20 ms
BENCH = Path(__file__).resolve().parents[2] / "stt-benchmark" / "2026-11-25" / "clean"


class PhoneTransport(FakeTransport):
    channel = "phone"
    in_rate = 8000
    out_rate = 8000
    stt_encoding = "mulaw"


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeSTT.instances.clear()
    FakeTTSStream.sentences.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    monkeypatch.setattr(settings, "background_voice_filter", True)
    yield


# ---------------------------------------------------------------- the pieces
def test_the_noise_tracker_follows_the_noise_down_as_well_as_up():
    tracker = NoiseTracker()
    for i in range(500):  # 10 s of steady noise at 1,100
        tracker.add(i * 0.02, 1100)
    assert 1000 <= tracker.level(10.0) <= 1100
    for i in range(500, 1000):  # the fan is switched off: 10 s at 200
        tracker.add(i * 0.02, 200)
    assert tracker.level(20.0) == 200  # EnergyVAD's recalibrated floor would still say 1,210
    assert len(tracker._frames) <= 501  # 10 s of frames, however long the call (it is sorted at every transcript)


def test_the_level_counts_frames_3_db_above_the_noise():
    noise = 1092
    frames = [(i * 0.02, noise) for i in range(250)] + [(5 + i * 0.02, 1705) for i in range(60)]
    assert voice_level(frames, 5.0, noise) == 1705  # voice 1,310 over noise 1,092: the old gate measured 0
    assert voice_level(frames, 5.0, 1300) is None  # the same voice over noise as loud as it: not 3 dB above
    assert voice_level([(0.0, 300), (0.1, 350), (0.2, 390)], 0.0, 50) is None  # line hiss never counts (<= 400)


@pytest.mark.parametrize("level,words,share,ref,background", [
    (600, 6, 0.9, None, True),     # a TV far away: near-silent, no customer level yet
    (600, 6, 0.9, 6400, True),     # ... and far quieter than this customer
    (700, 2, 0.9, 1000, True),     # a quiet "हाँ जी": too short to be sure it is them
    (700, 4, 0.3, 1000, True),     # four words that hardly sound like a voice
    (700, 4, 0.8, 1000, False),    # a soft-spoken customer's clear sentence: kept
    (950, 1, 0.0, None, False),    # loud enough: not near-silent (the no-voice check decides about noise)
])
def test_only_near_silent_unclear_words_are_background(level, words, share, ref, background):
    assert background_v2(level, words, share, ref, 900) is background


# ---------------------------------------------------------------- on a call
def _cfg(**over) -> dict:
    cfg = dict(DEFAULT_AGENT_SETTINGS)
    cfg.update({"silence_timeout_sec": 30, "silence_final_wait_sec": 5, "filler_delay_ms": 5000})
    cfg.update(over)
    return cfg


async def _session(phone: str, llm: ScriptedLLM, monkeypatch, **cfg_over) -> tuple[CallSession, FakeTransport]:
    monkeypatch.setattr(session_mod, "stream_reply", llm)
    with SessionLocal() as db:
        lead = Lead(name="Synthetic Caller", phone=phone, company="Test Co", city="Rajkot")
        db.add(lead)
        db.commit()
        lead_id = lead.id
    call, lead_d = await manager.create_browser_call(lead_id, None, None)
    with SessionLocal() as db:
        call_id = db.scalar(select(Call.id).where(Call.uuid == call["uuid"]))
    t = PhoneTransport()
    s = CallSession(call_id=call_id, call_uuid=call["uuid"], lead=lead_d, cfg=_cfg(**cfg_over), transport=t,
                    greeting_pcm=tone(300, t.out_rate, amp=0) or None, on_finished=manager.session_finished)
    manager.register(s)
    return s, t


async def _wait(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time")


def _noise_frame(rng: np.random.Generator, rms: float) -> bytes:
    return np.clip(rng.standard_normal(FRAME) * rms, -32768, 32767).astype(np.int16).tobytes()


def _voice_frame(rng: np.random.Generator, voice_rms: float, noise_rms: float, i: int) -> bytes:
    t = (np.arange(FRAME) + i * FRAME) / RATE
    x = math.sqrt(2) * voice_rms * np.sin(2 * np.pi * 300 * t) + rng.standard_normal(FRAME) * noise_rms
    return np.clip(x, -32768, 32767).astype(np.int16).tobytes()


async def _line(s: CallSession, rng, noise_rms: float, seconds: float) -> None:
    """The phone line between sentences: its noise, in real time (20 ms frames, as the provider sends them)."""
    for _ in range(int(seconds / 0.02)):
        s.on_user_audio(_noise_frame(rng, noise_rms))
        await asyncio.sleep(0.02)


async def _say(s: CallSession, rng, text: str, voice_rms: float, noise_rms: float, ms: int = 1200) -> None:
    stt = FakeSTT.instances[-1]
    await stt.on_event("speech_start", {})
    n = ms // 20
    for i in range(n):
        s.on_user_audio(_voice_frame(rng, voice_rms, noise_rms, i))
        if i == n // 2:
            await stt.on_event("partial", {"text": text})
        await asyncio.sleep(0.005)
    for _ in range(10):  # the end-of-speech pause: noise only
        s.on_user_audio(_noise_frame(rng, noise_rms))
    await stt.on_event("speech_end", {})
    await stt.on_event("final", {"text": text})


def _the_audit_probe(monkeypatch, gate_on: bool):
    """A voice at 1,310 over steady noise at 1,092, after 3.5 s of that noise (long enough for the old floor to rise)."""
    async def scenario():
        rng = np.random.default_rng(1)
        llm = ScriptedLLM(["जी, एक हज़ार pieces समझ गई। कब तक चाहिए?"])
        s, t = await _session("+919480000101" if gate_on else "+919480000105", llm, monkeypatch, noise_gate_v2=gate_on)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await _line(s, rng, 1092, 3.5)
        await _say(s, rng, "ठीक है ठीक है 1000 पीसेस", 1310, 1092)
        await _line(s, rng, 1092, 0.6)
        run.cancel()
        return s, llm

    return asyncio.run(scenario())


def test_a_voice_over_steady_noise_is_answered(monkeypatch):
    """Regression for S-2: the audit's probe, as on call 44 ("ठीक है ठीक है 1000 पीसेस" at level 0)."""
    s, llm = _the_audit_probe(monkeypatch, gate_on=True)
    assert s.background_ignored == 0 and len(llm.calls) == 1
    assert any(m.get("content") == "ठीक है ठीक है 1000 पीसेस" for m in llm.calls[0])


def test_with_the_switch_off_the_old_gate_still_decides(monkeypatch):
    """noise_gate_v2 off is the rollback: the old measurement, which drops this sentence."""
    s, llm = _the_audit_probe(monkeypatch, gate_on=False)
    assert s.background_ignored == 1 and llm.calls == []


def test_the_gate_never_measures_below_the_older_measure(monkeypatch):
    """In noise that rises and falls (traffic) the new measure can come out lower than the old one (the WS5 matrix: a soft
    "हाँ जी" in traffic measured 850 the new way); the session takes the higher of the two."""
    monkeypatch.setattr(CallSession, "_voice_level_v2", lambda self, now: 500)

    async def scenario():
        rng = np.random.default_rng(5)
        llm = ScriptedLLM(["जी, बताइए।"])
        s, t = await _session("+919480000106", llm, monkeypatch, noise_gate_v2=True)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await _line(s, rng, 80, 0.5)
        await _say(s, rng, "हाँ जी बताइए", 6400, 80)  # loud and clear: the older measure says ~6,400
        await _wait(lambda: len(llm.calls) == 1)
        run.cancel()
        return s

    assert asyncio.run(scenario()).background_ignored == 0


def test_a_tv_far_away_is_still_ignored_and_the_discard_is_kept_in_the_metrics(monkeypatch):
    async def scenario():
        rng = np.random.default_rng(2)
        llm = ScriptedLLM(["जी, thank you! आपका product क्या है?"])
        s, t = await _session("+919480000102", llm, monkeypatch, noise_gate_v2=True)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await _line(s, rng, 80, 0.5)
        await _say(s, rng, "हाँ जी बताइए", 6400, 80)  # the customer, into the phone
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")
        await _line(s, rng, 80, 1.0)
        await _say(s, rng, "वो टीवी पर क्या आ रहा है", 500, 80)  # a TV across the room
        await _line(s, rng, 80, 0.5)
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return s, llm

    s, llm = asyncio.run(scenario())
    assert s.background_ignored == 1 and len(llm.calls) == 1
    with SessionLocal() as db:
        metrics = db.scalar(select(Call.metrics).where(Call.uuid == s.uuid)) or {}
    discarded = metrics.get("discarded") or []
    assert len(discarded) == 1 and discarded[0]["why"] == "near-silent" and "टीवी" in discarded[0]["text"]
    assert discarded[0]["level"] < 900 and 0 <= discarded[0]["voice"] <= 1


def test_a_soft_spoken_customers_clear_sentence_is_kept(monkeypatch):
    """At 0.6 x this customer's usual loudness or more, three words or more and clearly a voice: never background."""
    async def scenario():
        rng = np.random.default_rng(3)
        llm = ScriptedLLM(["जी, बताइए।", "ठीक है जी, पाँच हज़ार। कब तक चाहिए?", "समझ गई।"])
        s, t = await _session("+919480000103", llm, monkeypatch, noise_gate_v2=True)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        for n, text in enumerate(("हाँ जी बोलिए", "मुझे pouch चाहिए")):  # their usual loudness: about 1,000
            await _line(s, rng, 60, 0.4)
            await _say(s, rng, text, 1000, 60)
            await _wait(lambda: len(llm.calls) == n + 1 and s.state == "listening")
        await _line(s, rng, 60, 0.4)
        await _say(s, rng, "पाँच हज़ार pieces चाहिए मुझे", 700, 60)  # softer than usual, still clearly them
        await _wait(lambda: len(llm.calls) == 3)
        run.cancel()
        return s

    s = asyncio.run(scenario())
    assert s.background_ignored == 0


def test_noise_with_no_voice_is_still_ignored(monkeypatch):
    async def scenario():
        rng = np.random.default_rng(4)
        llm = ScriptedLLM(["जी, बताइए।"])
        s, t = await _session("+919480000104", llm, monkeypatch, noise_gate_v2=True)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await _line(s, rng, 80, 1.0)
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        for _ in range(50):  # a truck passing: loud, not a voice
            s.on_user_audio(_noise_frame(rng, 2500))
            await asyncio.sleep(0.005)
        await stt.on_event("speech_end", {})
        await stt.on_event("final", {"text": "हाँ"})  # the recogniser made a word of it
        await _line(s, rng, 80, 0.5)
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert llm.calls == [] and s.background_ignored + s.noise_ignored == 1


def test_the_review_agent_sees_what_was_not_answered():
    """A sentence thrown away never reaches the transcript: without this fact a missed answer looks like silence."""
    from app.services.review.evidence import build_evidence

    call = {"direction": "outbound", "duration_sec": 60, "end_reason": "agent_ended",
            "metrics": {"discarded": [{"at_ms": 12000, "why": "near-silent", "text": "ठीक है ठीक है 1000 पीसेस",
                                       "level": 0, "voice": 0.91},
                                      {"at_ms": 30000, "why": "no voice", "text": "हाँ", "level": 2500, "voice": 0.05}]}}
    turns = [{"role": "agent", "text": "कितने pieces चाहिए?", "offset_ms": 9000},
             {"role": "user", "text": "हाँ", "offset_ms": 15000},
             {"role": "agent", "text": "जी, बताइए।", "offset_ms": 29000}]
    facts = [f for f in build_evidence(call, turns, None)["facts"] if f["type"] == "not_answered"]
    assert [f.get("turn") for f in facts] == ["T1", "T3"]
    assert "too quiet" in facts[0]["text"] and "1000 पीसेस" in facts[0]["text"] and "91% voice-like" in facts[0]["text"]
    assert "taken for noise" in facts[1]["text"]


# ---------------------------------------------------------------- the matrix (offline, synthetic sentences)
def _read(path: Path) -> np.ndarray:
    import wave

    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float64)


def _voiced_rms(x: np.ndarray) -> float:
    n = len(x) // FRAME
    frames = np.sqrt((x[: n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1))
    voiced = frames[frames > max(200.0, frames.max() * 0.1)]
    return float(np.sqrt((voiced ** 2).mean())) if len(voiced) else float(np.sqrt((x ** 2).mean()))


def _fan(n: int, rng: np.random.Generator) -> np.ndarray:
    """A fan: steady broadband whoosh, a little mains hum, a slow beat from the blades."""
    t = np.arange(n) / RATE
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / RATE)
    spec /= np.sqrt(np.maximum(f, 50.0))  # pink-ish
    whoosh = np.fft.irfft(spec, n)
    whoosh /= np.sqrt((whoosh ** 2).mean()) + 1e-9
    hum = 0.3 * np.sin(2 * np.pi * 50 * t) + 0.15 * np.sin(2 * np.pi * 100 * t)
    mix = whoosh * (1 + 0.15 * np.sin(2 * np.pi * 4 * t)) + hum
    return mix / (np.sqrt((mix ** 2).mean()) + 1e-9)


def _frames(x: np.ndarray) -> list[tuple[float, int]]:
    n = len(x) // FRAME
    rms = np.sqrt((x[: n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1))
    return [((i + 1) * FRAME / RATE, int(r)) for i, r in enumerate(rms)]


def _old_level(x: np.ndarray, start: float, end: float, now: float) -> int:
    """The older measure, as session.on_user_audio and _voice_level compute it: EnergyVAD's floor (recalibrated after
    3 s of "speech" that speech recognition does not hear), frames above twice it, 75th percentile."""
    from app.services.audio import EnergyVAD

    vad, local_since, heard_at, frames = EnergyVAD(RATE), None, -10.0, []
    for i in range(len(x) // FRAME):
        t = (i + 1) * FRAME / RATE
        if t > now:
            break
        pcm = np.clip(x[i * FRAME:(i + 1) * FRAME], -32768, 32767).astype(np.int16).tobytes()
        frames.append((t, int(np.sqrt((np.frombuffer(pcm, dtype=np.int16).astype(np.float64) ** 2).mean()))))
        if start <= t <= end:
            heard_at = t  # speech recognition hears the sentence
        ev = vad.update(pcm)
        if ev == "start":
            local_since = t
        elif ev == "end":
            local_since = None
        if vad.speaking and local_since and t - heard_at >= 1.5 and t - local_since > 3.0:
            vad.recalibrate(pcm)
            local_since = None
    floor = max(session_mod.VOICED_RMS, int(vad.noise_floor * 2))
    for since in (start - 0.4, now - session_mod.VOICE_BEFORE_SEC):
        voiced = sorted(r for t, r in frames if t >= since and r > floor)
        if len(voiced) >= 3:
            return voiced[int(0.75 * (len(voiced) - 1))]
    return 0


def _decide(x: np.ndarray, start: float, end: float, words: int) -> str:
    """What the gate decides for the sentence spoken from `start` to `end` (s), its final transcript 0.6 s later: the
    higher of the new measure and the older one, as the session takes it."""
    frames = _frames(x)
    now = end + 0.6
    tracker = NoiseTracker()
    for t, r in frames:
        if t <= now:
            tracker.add(t, r)
    level = max(voice_level([f for f in frames if f[0] <= now], start - 0.4, tracker.level(now)) or 0,
                _old_level(x, start, end, now))
    pcm = np.clip(x[int((start - 0.4) * RATE):int(now * RATE)], -32768, 32767).astype(np.int16).tobytes()
    share, active = voiced_share(pcm, RATE) if (level < settings.min_voice_level or
                                                 words <= session_mod.NOISE_MAX_WORDS) else (1.0, 0)
    if background_v2(level, words, share, None, settings.min_voice_level):
        return "background"
    if active >= session_mod.NO_VOICE_MIN_FRAMES and share <= session_mod.NO_VOICE_SHARE and \
            words <= session_mod.NOISE_MAX_WORDS:
        return "noise"
    return "answered"


@pytest.mark.parametrize("kind", ["traffic", "fan", "crowd"])
def test_the_matrix_is_answered_at_3_db_or_more(kind):
    """The plan's matrix: 20 synthetic sentences x 3 noises x 0/3/6/10 dB x a soft and an ordinary voice, each after 6 s
    of that noise alone. At 3 dB or more the noise gate never takes a sentence for background; 0 dB is reported only.

    The older no-voice check (NO_VOICE_SHARE, unchanged here) still drops the two-word "हाँ जी" over steady traffic or fan
    noise: it judges ~1 s of noise around two short words. On the live calls it fired 3 times since 26 Nov. Whether to
    change it is a separate decision (a horn is as periodic as a voice); this test keeps that limited to two words."""
    from tools.stt_benchmark import SENTENCES, traffic, voices

    clips = sorted(BENCH.glob("*.wav"))
    assert len(clips) == 20
    speech = [_read(p) for p in clips]
    rng = np.random.default_rng(11)
    lead, tail = int(6 * RATE), int(0.8 * RATE)
    missed: dict[tuple[int, int], list[tuple[int, str]]] = {}
    for snr in (0, 3, 6, 10):
        for voice in (1300, 3000):
            for i, sp in enumerate(speech):
                sp = sp / _voiced_rms(sp) * voice
                n = lead + len(sp) + tail
                if kind == "traffic":
                    noise = traffic(n, rng)
                elif kind == "fan":
                    noise = _fan(n, rng)
                else:
                    others = [speech[(i + k) % 20] for k in (3, 7, 13)]
                    noise = voices(n, others, rng)
                noise = noise * voice / (10 ** (snr / 20)) / (np.sqrt((noise ** 2).mean()) + 1e-9)
                x = noise.copy()
                x[lead:lead + len(sp)] += sp
                words = len(SENTENCES[i][0].split())
                outcome = _decide(x, lead / RATE, (lead + len(sp)) / RATE, words)
                if outcome != "answered":
                    missed.setdefault((snr, voice), []).append((i, outcome))
    print(kind, {k: v for k, v in missed.items()})
    at_3_db_or_more = [(k, i, why) for k, v in missed.items() if k[0] >= 3 for i, why in v]
    assert not [m for m in at_3_db_or_more if m[2] == "background"], at_3_db_or_more  # the gate this change is about
    assert all(len(SENTENCES[i][0].split()) <= 2 for _, i, _ in at_3_db_or_more), at_3_db_or_more  # (the older check)
