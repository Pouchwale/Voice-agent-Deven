"""Her lines in one calm take (services/steady_voice.py).

The user, 2026-11-30: "in each line she changes her tone". Measured: a question came out 2 to 9 semitones above the sentence
before it, whatever the settings, and she asks one at the end of nearly every reply."""
from __future__ import annotations

import asyncio
import base64
import json
import math

import numpy as np
import pytest

from fastapi.testclient import TestClient

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.main import app
from app.services import agent_config, call_memory, inbound_audio, sarvam, steady_voice
from app.services.audio import voice_pitch, wav_bytes
from app.services.call_memory import has_asked, team_question
from app.services.prompts import CHECK_IN_LINES
from app.services.session import CallSession

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM, tone
from .test_call_memory import CFG as TEAM_CFG
from .test_humanize_live import _agent_lines, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)

RATE = 8000


def voice(hz: float, sec: float = 0.8, rate: int = RATE, peak: float = 5000) -> bytes:
    """A voice-like sound: a fundamental with its harmonics."""
    t = np.arange(int(rate * sec)) / rate
    x = sum(np.sin(2 * np.pi * hz * k * t) / k for k in range(1, 9) if hz * k < rate / 2)
    return (x / np.abs(x).max() * peak).astype("<i2").tobytes()


def st(a: float, b: float) -> float:
    return 12 * math.log2(a / b)


# ---------------------------------------------------------------- the pitch meter
@pytest.mark.parametrize("hz", [130, 165, 205, 260, 324])
@pytest.mark.parametrize("rate", [8000, 16000])
def test_the_pitch_is_measured_right(hz, rate):
    """Also at 324 Hz, where a wrong octave (162 Hz) would be read easily."""
    usual, top = voice_pitch(voice(hz, rate=rate), rate)
    assert abs(st(usual, hz)) < 0.25 and abs(st(top, hz)) < 0.3


def test_the_top_shows_a_shrill_end():
    usual, top = voice_pitch(voice(200, 1.2) + voice(300, 0.25), RATE)
    assert abs(st(usual, 200)) < 0.3 and st(top, 200) > 6


def test_no_voice_no_pitch():
    rng = np.random.default_rng(1)
    noise = (rng.normal(0, 3000, RATE)).astype("<i2").tobytes()
    assert voice_pitch(b"\x00\x00" * RATE, RATE) is None and voice_pitch(noise, RATE) is None
    assert voice_pitch(voice(200, 0.04), RATE) is None and voice_pitch(b"", RATE) is None


# ---------------------------------------------------------------- choosing a take
def test_the_calmest_take_is_chosen():
    takes = [voice(290), voice(214), voice(175), voice(250)]
    assert steady_voice.choose(takes, 205)[0] == takes[1]
    shrill = voice(206, 1.0) + voice(360, 0.3)  # the right pitch, but a shrill end
    assert steady_voice.choose([shrill, voice(219, 1.3)], 205)[1] == pytest.approx(st(219, 205), abs=0.2)


def test_a_take_with_words_missing_or_added_is_left_out():
    normal = [voice(230, 1.0), voice(240, 1.05), voice(235, 0.95)]
    short = voice(205, 0.5)  # the best pitch, but half the line is missing
    long = voice(206, 2.0)
    assert steady_voice.choose([short, *normal, long], 205)[0] == normal[0]
    assert steady_voice.choose([b"", b"\x00\x00" * RATE], 205) is None and steady_voice.choose([], 205) is None


# ---------------------------------------------------------------- making and keeping them
CFG = {**DEFAULT_AGENT_SETTINGS, "voice": "aparna_hi_customer", "language_code": "hi-IN", "tts_pace": 1.1,
       "qualification_questions": ["आपका product क्या है?", "अभी आपको कितने pieces चाहिए? (quantity now)"],
       "filler_words": ["जी", "अच्छा जी..."], "fillers_enabled": True, "listening_sounds": False}


@pytest.fixture()
def studio(monkeypatch, tmp_path):
    """A pretend voice: every request is counted, and takes of a line come out at different pitches."""
    class Studio:
        asked: list[str] = []
        answer = None          # (text, take number) -> audio; may raise

    made = Studio()
    made.asked = []

    async def one_take(text, cfg, rate):
        made.asked.append(text)
        n = made.asked.count(text)
        if made.answer:
            return made.answer(text, n)
        return voice(205) if text in steady_voice.REFERENCE else voice(205 * 2 ** ([4, 0.3, -3, 6][(n - 1) % 4] / 12))

    monkeypatch.setattr(steady_voice, "one_take", one_take)
    monkeypatch.setattr(steady_voice, "PAUSE_SEC", 0)
    monkeypatch.setattr(steady_voice, "_on_a_call", lambda: False)
    monkeypatch.setattr(steady_voice, "_folder", lambda: tmp_path / "clips")
    return made


def test_which_lines_get_a_calm_take():
    got = steady_voice.lines(CFG)
    assert "अभी आपको कितने pieces चाहिए?" in got and "आपका product क्या है?" in got  # the team's words, without their notes
    assert set(CHECK_IN_LINES["hindi"]) <= set(got) and "जी।" in got and "अच्छा जी।" in got
    assert not any("(" in t or "..." in t for t in got) and len(got) == len(set(got))
    assert steady_voice.lines({**CFG, "language_code": "en-IN"}) == []
    assert "जी।" not in steady_voice.lines({**CFG, "fillers_enabled": False})
    assert not steady_voice.filler_lines({"filler_words": ["समझ गई"], "fillers_enabled": True})


def test_they_are_made_once_and_kept(studio):
    assert asyncio.run(steady_voice.prepare(CFG)) is True
    n = len(steady_voice.lines(CFG))
    assert len(studio.asked) == n * steady_voice.TAKES + len(steady_voice.REFERENCE)
    ready = steady_voice.load_all(CFG, RATE)
    assert set(ready) == set(steady_voice.lines(CFG))
    assert abs(st(voice_pitch(ready["आपका product क्या है?"], RATE)[0], 205)) < 0.6  # the calmest of the four
    studio.asked.clear()
    assert asyncio.run(steady_voice.prepare(CFG)) is True and studio.asked == []  # nothing is paid for twice
    assert steady_voice.load_all(CFG, 24000) == {}  # the browser test call streams every line


def test_another_speed_voice_or_question_makes_its_own(studio):
    asyncio.run(steady_voice.prepare(CFG))
    studio.asked.clear()
    assert steady_voice.load_all({**CFG, "tts_pace": 1.2}, RATE) == {}
    changed = {**CFG, "qualification_questions": ["आपका product क्या है?", "Packaging कब तक चाहिए?"]}
    assert steady_voice.still_missing(changed) == ["Packaging कब तक चाहिए?"]
    asyncio.run(steady_voice.prepare(changed))
    assert set(studio.asked) == {"Packaging कब तक चाहिए?"}  # only what changed, and her normal pitch is known
    assert steady_voice.still_missing({**CFG, "voice": "aarti_hi_customer"})


def test_no_credit_stops_it_and_it_is_tried_again(studio, monkeypatch):
    credit = []
    monkeypatch.setattr(steady_voice.preflight, "note_voice_error", lambda e: credit.append(str(e)))

    def answer(text, n):
        if len(studio.asked) > 12:
            raise RuntimeError("Sarvam TTS 402: insufficient credits")
        return voice(205)

    studio.answer = answer
    assert asyncio.run(steady_voice.prepare(CFG)) is False  # "try again later"
    assert credit and 0 < len(steady_voice.load_all(CFG, RATE)) < len(steady_voice.lines(CFG))  # what was made stays
    studio.answer = None
    assert asyncio.run(steady_voice.prepare(CFG)) is True and not steady_voice.still_missing(CFG)


def test_one_line_that_cant_be_made_is_streamed_and_not_tried_again(studio):
    def answer(text, n):
        if "product" in text:
            raise RuntimeError("Sarvam TTS 422: text")
        return b"\x00\x00" * RATE if text == "जी।" else voice(210)  # (silence: nothing to measure)

    studio.answer = answer
    assert asyncio.run(steady_voice.prepare(CFG)) is True
    ready = steady_voice.load_all(CFG, RATE)
    assert "आपका product क्या है?" not in ready and "जी।" not in ready and "अभी आपको कितने pieces चाहिए?" in ready
    studio.asked.clear()
    assert asyncio.run(steady_voice.prepare(CFG)) is True and studio.asked == []


def test_a_run_never_spends_without_limit(studio, monkeypatch):
    monkeypatch.setattr(steady_voice, "MAX_LETTERS", 200)
    assert asyncio.run(steady_voice.prepare(CFG)) is False
    letters = sum(len(sarvam.speakable(t, CFG)) for t in studio.asked if t not in steady_voice.REFERENCE)
    assert 0 < letters <= 200


def test_a_damaged_clip_is_streamed(studio):
    asyncio.run(steady_voice.prepare(CFG))
    path = steady_voice._path("आपका product क्या है?", CFG)
    path.write_bytes(b"not a wav")
    assert "आपका product क्या है?" not in steady_voice.load_all(CFG, RATE)
    path.write_bytes(wav_bytes(voice(200, rate=24000), 24000))  # the wrong rate would play at the wrong speed
    assert "आपका product क्या है?" not in steady_voice.load_all(CFG, RATE)


def test_it_waits_while_there_is_a_call(studio, monkeypatch):
    calls = {"on": True}
    monkeypatch.setattr(steady_voice, "_on_a_call", lambda: calls["on"])
    slept = []
    real_sleep = asyncio.sleep

    async def sleep(sec):
        slept.append(sec)
        calls["on"] = len(slept) < 3
        await real_sleep(0)

    monkeypatch.setattr(steady_voice.asyncio, "sleep", sleep)
    asyncio.run(steady_voice._takes("जी।", CFG))
    assert slept[:2] == [5, 5] and studio.asked == ["जी।"] * steady_voice.TAKES


def test_only_the_newest_settings_are_made(monkeypatch, real_voice_schedule):
    made = []

    async def prepare(cfg):
        made.append(cfg["tts_pace"])
        return len(made) > 1  # the first try has to stop (no credit, say)

    async def scenario():
        real_voice_schedule({**CFG, "tts_pace": 0.92}, 0.05)                              # at startup
        await asyncio.to_thread(real_voice_schedule, {**CFG, "tts_pace": 1.1}, 0.02)      # a settings save, on its thread
        await asyncio.sleep(0.2)
        steady_voice._task.cancel()

    monkeypatch.setattr(steady_voice, "prepare", prepare)
    monkeypatch.setattr(steady_voice, "RETRY_SEC", 0.05)
    asyncio.run(scenario())
    assert made == [1.1, 1.1]  # the old speed is never paid for; stopped once, tried again


# ---------------------------------------------------------------- the greetings
def test_a_greeting_gets_a_second_take_only_when_the_first_is_far_off(studio):
    """The same greeting came out at 178 to 324 Hz over nine calls."""
    pitches = iter([300, 215])  # +6.6 semitones, then +0.8
    studio.answer = lambda text, n: voice(next(pitches))
    assert asyncio.run(steady_voice.calm_take("नमस्ते Kavya जी।", CFG, 205)) == voice(215) and len(studio.asked) == 2
    studio.asked.clear()
    studio.answer = lambda text, n: voice(212)  # close enough at once
    assert asyncio.run(steady_voice.calm_take("नमस्ते Kavya जी।", CFG, 205)) == voice(212) and len(studio.asked) == 1
    studio.asked.clear()
    pitches = iter([330, 290, 205])
    studio.answer = lambda text, n: voice(next(pitches))  # never more than two: the phone may be picked up
    assert asyncio.run(steady_voice.calm_take("नमस्ते Kavya जी।", CFG, 205)) == voice(290) and len(studio.asked) == 2


def test_a_greeting_never_fails_because_of_the_second_take(studio):
    def answer(text, n):
        if n > 1:
            raise RuntimeError("Sarvam TTS 429")
        return voice(320)

    studio.answer = answer
    assert asyncio.run(steady_voice.calm_take("नमस्ते जी।", CFG, 205)) == voice(320)
    studio.answer = lambda text, n: b"\x00\x00" * RATE  # nothing to measure in either: the first one is used
    assert asyncio.run(steady_voice.calm_take("नमस्ते जी।", CFG, 205)) == b"\x00\x00" * RATE


def test_outbound_greetings_use_it_once_her_normal_pitch_is_known(studio, monkeypatch):
    from app.services import call_manager as cm_mod
    from app.services.call_manager import manager

    made = []

    async def rest(text, cfg, rate):
        made.append(text)
        return tone(200, rate)

    monkeypatch.setattr(cm_mod, "tts_rest", rest)
    studio.answer = lambda text, n: voice(210)

    async def greeting(**kw):
        return await manager._tts_task("नमस्ते Kavya जी।", CFG, **kw)

    assert asyncio.run(greeting(calm=True)) == tone(200, RATE) and made and not studio.asked  # not known yet: as before
    asyncio.run(steady_voice.prepare(CFG))
    studio.asked.clear()
    assert asyncio.run(greeting(calm=True)) == voice(210) and studio.asked == ["नमस्ते Kavya जी।"]
    studio.asked.clear()
    assert asyncio.run(greeting()) == tone(200, RATE) and not studio.asked  # inbound, by name: the caller is waiting


def test_the_inbound_greeting_is_in_the_calm_set(studio, monkeypatch):
    greeting = inbound_audio.greeting_text(CFG)
    assert greeting in steady_voice.lines(CFG)
    asyncio.run(steady_voice.prepare(CFG))

    async def rest(text, cfg, rate):
        raise AssertionError("paid for a line that is ready")

    monkeypatch.setattr(inbound_audio, "tts_rest", rest)
    inbound_audio._clips.clear()
    assert asyncio.run(inbound_audio.build(greeting, CFG)) == steady_voice.load(greeting, CFG)
    inbound_audio._clips.clear()


# ---------------------------------------------------------------- inside a streamed reply
class _Socket:
    """What the voice sends back, message by message; "wait" until the test has sent more."""

    def __init__(self):
        self.out: asyncio.Queue = asyncio.Queue()
        self.sent: list[str] = []

    async def send(self, message: str) -> None:
        self.sent.append(message)

    def audio(self, pcm: bytes) -> None:
        self.out.put_nowait(json.dumps({"type": "audio", "data": {"audio": base64.b64encode(pcm).decode(),
                                                                  "content_type": "audio/l16"}}))

    def final(self) -> None:
        self.out.put_nowait(json.dumps({"type": "event", "data": {"event_type": "final"}}))

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.out.get()

    async def close(self):
        return None


def _stream(script):
    """Run `script(stream, socket)` on the real TTSStream. Returns (what was played in order, sentence ends)."""
    played, ends = [], []

    async def on_audio(pcm):
        played.append({voice(200, 0.3): "A", voice(230, 0.3): "B", voice(260, 0.3): "C"}.get(pcm, f"{len(pcm)}"))

    async def on_end(n):
        ends.append(n)

    async def scenario():
        s = sarvam.TTSStream(dict(CFG), RATE, on_audio)
        s._limiter = type("Pass", (), {"feed": staticmethod(lambda pcm: pcm), "flush": staticmethod(lambda: b"")})()
        s.on_sentence_end = on_end
        s.ws = ws = _Socket()
        reader = asyncio.create_task(s._read_loop())
        try:
            await asyncio.wait_for(script(s, ws), 5)
        finally:
            reader.cancel()
        return s

    return played, ends, asyncio.run(scenario())


A, B, C = (voice(hz, 0.3) for hz in (200, 230, 260))


def test_a_clip_after_a_sentence_waits_for_its_audio():
    async def script(s, ws):
        await s.send_sentence("पहला।")
        await s.send_clip("कितने pieces?", B)  # the first sentence is still being made
        assert not s._finals
        ws.audio(A)
        ws.final()
        await s.finish(timeout=3)

    played, ends, s = _stream(script)
    assert played == ["A", "B"] and ends == [1, 2] and not s.error and s.unfinished_sentences == []


def test_a_clip_between_two_sentences_keeps_the_order():
    async def script(s, ws):
        await s.send_sentence("पहला।")
        await s.send_clip("कितने pieces?", B)
        await s.send_sentence("तीसरा।")
        ws.audio(A)
        ws.final()
        ws.audio(C)
        ws.final()
        await s.finish(timeout=3)

    played, ends, _ = _stream(script)
    assert played == ["A", "B", "C"] and ends == [1, 2, 3]


def test_a_clip_first_plays_at_once_and_the_rest_follows():
    async def script(s, ws):
        await s.send_clip("कितने pieces?", B)
        assert s._finals == 1
        await s.send_sentence("दूसरा।")
        ws.audio(C)
        ws.final()
        await s.finish(timeout=3)

    played, ends, _ = _stream(script)
    assert played == ["B", "C"] and ends == [1, 2]


def test_a_reply_that_is_only_a_clip_finishes_without_the_voice():
    async def script(s, ws):
        await s.send_clip("कितने pieces?", B)
        await s.finish(timeout=1)
        assert ws.sent == []

    played, ends, s = _stream(script)
    assert played == ["B"] and ends == [1] and s.done.is_set() and s.audio_bytes == len(B)


def test_a_clip_that_was_never_played_is_said_the_other_way():
    async def script(s, ws):
        await s.send_sentence("पहला।")
        await s.send_clip("कितने pieces?", B)
        ws.out.put_nowait(json.dumps({"type": "error", "data": {"message": "broken"}}))
        await s.finish(timeout=3)
        with pytest.raises(RuntimeError):
            await s.send_clip("और?", C)

    played, _, s = _stream(script)
    assert played == [] and s.error == "broken" and s.unfinished_sentences == ["पहला।", "कितने pieces?"]


# ---------------------------------------------------------------- which of her questions
@pytest.mark.parametrize("said, start, topic", [
    ("अच्छा जी, और design ready है आपका?", "अच्छा जी,", "design"), ("आपका design ready है या अभी बन रहा है?", "", "design"),
    ("आपकी quantity कितनी होगी?", "", "pieces"), ("मखाना के लिए कितने pieces चाहिए?", "", "pieces"),
    ("Packaging आपको कब तक चाहिए?", "", "date"), ("ठीक है जी, pouch का size पता है आपको?", "ठीक है जी,", "size"),
    ("आपको pouch type decide है या हमारी team suggest करे?", "", "type"),
])
def test_a_plain_question_becomes_the_teams_own_words(said, start, topic):
    assert team_question(said, TEAM_CFG) == (start, topic, call_memory.spoken_question(topic, TEAM_CFG, False))


@pytest.mark.parametrize("said", [
    "भिंडी और लोबिया के अलग-अलग कितने pieces चाहिए?", "quad seal pouch के कितने pieces चाहिए?", "हर महीने कितने pieces लगते हैं?",
    "spout pouch के कितने pieces चाहिए?", "इन दो हज़ार के बाद कितने pieces चाहिए?",  # (one word of its own: a type, a number)
    "Is your design ready?", "क्या आपका design ready है, या कब तक ready होगा?", "जी, अभी आपको दो हज़ार pieces चाहिए, सही है?",
    "क्या आप sample kit लेना चाहेंगे?", "आपका design ready है।", "हमारे expert आपको size बताएँगे।", "", "और कुछ जानना है आपको?"])
def test_other_sentences_stay_as_she_wrote_them(said):
    assert team_question(said, TEAM_CFG) is None


def test_a_topic_the_team_does_not_ask_about_stays():
    assert team_question("Packaging आपको कब तक चाहिए?", {**TEAM_CFG, "qualification_questions": ["आपका product क्या है?"]}) is None


def test_what_she_has_asked_so_far():
    history = [{"role": "assistant", "content": "जी। आपका design ready है?"}, {"role": "user", "content": "कितने pieces चाहिए?"}]
    assert has_asked(history, "design") and not has_asked(history, "pieces")


# ---------------------------------------------------------------- on a call
def _talk(monkeypatch, phone: str, replies: list[str], lines: list[str], *, ready: dict[str, bytes] | None = None, **cfg):
    FakeTTSStream.clips.clear()
    FakeTTSStream.sentences.clear()
    cfg = {"qualification_questions": TEAM_CFG["qualification_questions"], **cfg}
    ready = {t: tone(150, RATE) for t in steady_voice.lines({**TEAM_CFG, **cfg})} if ready is None else ready
    monkeypatch.setattr(steady_voice, "load_all", lambda cfg, rate: dict(ready))

    async def scenario():
        llm = ScriptedLLM(replies)
        s, t = await _session(phone, llm, monkeypatch, **cfg)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        for i, said in enumerate(lines, 1):
            await stt.say(said)
            await _wait(lambda: len(llm.calls) >= i and s.state == "listening")
        await asyncio.sleep(0.1)
        run.cancel()
        return s, t

    s, t = asyncio.run(scenario())
    return s, _agent_lines(t)[1:]


def test_her_question_is_said_in_its_calm_take(monkeypatch):
    s, said = _talk(monkeypatch, "+919480774001", ["जी, coffee के लिए quad seal pouch अच्छा रहेगा। और design ready है आपका?"],
                    ["coffee beans के लिए pouch चाहिए।"])
    assert said == ["जी, coffee के लिए quad seal pouch अच्छा रहेगा। क्या आपका design ready है?"]  # the transcript says what was said
    assert FakeTTSStream.clips == ["क्या आपका design ready है?"] and s.steady_used == 1
    assert FakeTTSStream.sentences[-1].endswith("अच्छा रहेगा।")
    assert s.history[-1]["content"] == said[0]


def test_words_before_the_first_question_are_streamed(monkeypatch):
    _, said = _talk(monkeypatch, "+919480774002", ["ठीक है जी, आपका design ready है?"], ["coffee beans के लिए pouch चाहिए।"])
    assert said == ["ठीक है जी, क्या आपका design ready है?"]  # (her first words go to the voice early)
    assert FakeTTSStream.sentences[-1] == "ठीक है जी," and FakeTTSStream.clips == ["क्या आपका design ready है?"]


def test_how_a_question_is_split():
    class Said:
        english = _slow_voice = False
        cfg, history = TEAM_CFG, []
        steady = dict.fromkeys(steady_voice.lines(TEAM_CFG), b"ready")

    def parts(sentence, spoken=(), **over):
        s = Said()
        for k, v in over.items():
            setattr(s, k, v)
        return CallSession._her_questions(s, sentence, list(spoken), 0)

    ask = "क्या आपका design ready है?"
    assert parts("अच्छा जी, और design ready है आपका?") == ["अच्छा जी।", ask]
    assert parts("अच्छा जी, और design ready है आपका?", spoken=["जी, समझ गई।"]) == [ask]  # she has begun already
    assert parts(ask) == [ask] and parts("") == [] and parts("", steady={}) == []
    for unchanged in (dict(steady={}), dict(english=True), dict(_slow_voice=True), dict(steady={"जी।": b"x"})):
        assert parts("और design ready है आपका?", **unchanged) == ["और design ready है आपका?"], unchanged
    asked = [{"role": "assistant", "content": ask}]
    assert CallSession._her_questions(type("S", (Said,), {"history": asked})(), "design ready है?", [], 1) == ["design ready है?"]
    # "anything else?": the first of our lines she hasn't said yet, then her own words
    said = [{"role": "assistant", "content": f"जी। {x}"} for x in CHECK_IN_LINES["hindi"]]
    for n, want in enumerate([*CHECK_IN_LINES["hindi"], "कुछ और पूछना चाहेंगे?"]):
        s = type("S", (Said,), {"history": said[:n]})()
        assert CallSession._her_questions(s, "कुछ और पूछना चाहेंगे?", [], n) == [want]
    assert parts("Anything else?") == ["Anything else?"]
    long = "और कुछ, जैसे sample kit या delivery के बारे में, जानना चाहेंगे आप?"
    assert parts(long) == [long]


def test_asked_a_second_time_she_uses_her_own_words(monkeypatch):
    """The same recording twice would sound like a machine."""
    _, said = _talk(monkeypatch, "+919480774003", ["बढ़िया जी। क्या आपका design ready है?", "जी, आपका design ready है अभी?"],
                    ["coffee beans के लिए चाहिए।", "मुझे समझ नहीं आया"])
    assert said[-1].endswith("आपका design ready है अभी?") and FakeTTSStream.clips == ["क्या आपका design ready है?"]


def test_anything_else_is_one_of_our_lines(monkeypatch):
    s, said = _talk(monkeypatch, "+919480774004",
                    ["जी, हमारी team आज call करेगी। क्या आप कुछ और पूछना चाहेंगे?"], ["हाँ हाँ ठीक है बताइए"], qualification_questions=[])
    assert said[-1].endswith(CHECK_IN_LINES["hindi"][0]) and FakeTTSStream.clips == [CHECK_IN_LINES["hindi"][0]]


def test_without_clips_nothing_changes(monkeypatch):
    s, said = _talk(monkeypatch, "+919480774005", ["जी, बढ़िया। और design ready है आपका?"], ["coffee beans के लिए चाहिए।"], ready={})
    assert said == ["जी, बढ़िया। और design ready है आपका?"] and not FakeTTSStream.clips and not s.steady_used


def test_a_slower_voice_streams_every_line(monkeypatch):
    s, said = _talk(monkeypatch, "+919480774006", ["ठीक है। और design ready है आपका?"], ["थोड़ा धीरे बोलिए, coffee के लिए चाहिए"])
    assert s._slow_voice and said[-1].endswith("और design ready है आपका?") and not FakeTTSStream.clips
    _, said = _talk(monkeypatch, "+919480774016", ["क्या आपका design ready है?"], ["थोड़ा धीरे बोलिए, coffee के लिए चाहिए"])
    assert said[-1] == "क्या आपका design ready है?" and not FakeTTSStream.clips  # the same words, but at her usual speed


def test_the_ready_made_lines_use_their_calm_take(monkeypatch):
    """Fillers and the line checks come from the same calm set, not from a fresh random take."""
    from app.services import session as session_mod

    made = []

    async def rest(text, cfg, rate):
        made.append(text)
        return tone(200, rate)

    calm = {"जी।": tone(120, RATE, freq=205), CHECK_IN_LINES["hindi"][0]: tone(500, RATE, freq=205)}

    async def scenario():
        s, _ = await _session("+919480774007", ScriptedLLM([]), monkeypatch, filler_words=["जी", "अच्छा"])
        monkeypatch.setattr(session_mod, "tts_rest", rest)
        monkeypatch.setattr(steady_voice, "load_all", lambda cfg, rate: dict(calm))
        await s._prepare_clips()
        return s

    s = asyncio.run(scenario())
    assert s.clips["filler_0"] == calm["जी।"] and s.clips["check_in_hindi_0"] == calm[CHECK_IN_LINES["hindi"][0]]
    assert "जी।" not in made and "अच्छा।" in made and s._filler_texts["filler_0"] == "जी"


def test_the_backup_voice_path_uses_the_calm_take_too(monkeypatch):
    from app.services import session as session_mod

    async def rest(text, cfg, rate):
        raise AssertionError("paid for a line that is ready")

    played = []

    async def scenario():
        s, _ = await _session("+919480774008", ScriptedLLM([]), monkeypatch)
        monkeypatch.setattr(session_mod, "tts_rest", rest)
        s.steady = {"क्या आपका design ready है?": B}

        async def play(pcm, turn, *, count_first=True):
            played.append(pcm)

        s._play_pcm = play
        await s._play_rest("क्या आपका design ready है?", 1)

    asyncio.run(scenario())
    assert played == [B]


def test_startup_and_every_settings_save_make_the_lines(monkeypatch):
    asked = []
    agent_config.reset_agent_settings()
    monkeypatch.setattr(steady_voice, "schedule", lambda cfg, delay=0: asked.append((cfg["tts_pace"], delay)))
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        assert [delay for _, delay in asked] == [steady_voice.STARTUP_DELAY_SEC]
        before = asked[0][0]
        r = c.put("/api/settings", json={"tts_pace": 1.1}, headers={"X-Actor": "Test"})
        assert r.status_code == 200, r.text
        change = c.get("/api/settings/history").json()["items"][0]["id"]
        assert c.post(f"/api/settings/history/{change}/undo", headers={"X-Actor": "Test"}).status_code == 200
        assert c.post("/api/settings/reset", headers={"X-Actor": "Test"}).status_code == 200
    assert [pace for pace, _ in asked[1:]] == [1.1, before, before]
