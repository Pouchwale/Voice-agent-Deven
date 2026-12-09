"""The first seconds of a call, words that were thrown away, and pieces of a reply that slipped past the checks (30 Nov 2026).

- Call 97 (inbound): a short sound 1.5 s into her greeting stopped it, came out as "हाँ, पर वो तो sample kit है।", and she
  began with the sample kit. All the caller had said was hello.
- Calls 98 and 44: clear answers counted as silence (loudness measured over the wrong stretch) and were never answered.
- Calls 97 and 99: "बस one ninety | nine rupees" was cut in two and said as "one ninety ₹199"."""
from __future__ import annotations

import asyncio
import time

import pytest

from app.services import session as session_mod
from app.services.llm import SentenceChunker
from app.services.prompts import HELLO_REPLY, OPENING_REPLY
from app.services.reply_guard import guard_sentence
from app.services.sarvam import english_text_cfg, speakable
from app.services.session import CallSession, clear_at_the_start

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM, tone
from .test_background_voice import PhoneTransport
from .test_humanize_live import _agent_lines, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)


# ---------------------------------------------------------------- the opening
@pytest.mark.parametrize("said, clear", [
    ("हाँ, पर वो तो sample kit है।", False), ("अरे फेसबुक है वैसे ही", False), ("कौन बोल रहा है?", False), ("who is this?", False),
    ("पड़ी थोड़ा है ना अरे", False), ("मुझे pouch का rate जानना था", True), ("हाँ मुझे 2000 pieces चाहिए", True),
    ("आपका missed call आया था", True), ("मैं busy हूँ अभी", True), ("standup pouch बनाते हो?", True), ("हाँ बोलिए मैं सुन रहा हूँ", True),
    ("call मत करो", True), ("I need packaging for tea", True),
])
def test_what_needs_an_answer_when_said_over_her_greeting(said, clear):
    assert clear_at_the_start(said) is clear


def _opening(monkeypatch, phone: str, events, *, direction: str = "inbound", replies=("जी, बिल्कुल।",), greeting_ms: int = 1600,
             **cfg):
    """A call whose greeting lasts greeting_ms; `events` runs while it plays. Returns the session and its lines."""
    async def scenario():
        llm = ScriptedLLM(list(replies))
        s, t = await _session(phone, llm, monkeypatch, **cfg)
        s.direction, s.greeting_text = direction, "नमस्ते जी! Pouch Wale से Tara बोल रही हूँ, बताइए?"
        s.greeting_pcm = tone(greeting_ms, t.out_rate)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeting_playing)
        await events(s, FakeSTT.instances[-1], llm)
        run.cancel()
        return s, llm, _agent_lines(t)

    return asyncio.run(scenario())


def test_call_97_a_stray_sound_neither_stops_the_greeting_nor_gets_the_sample_kit(monkeypatch):
    async def events(s, stt, llm):
        await stt.say("हाँ, पर वो तो sample kit है।")           # what speech recognition made of it
        assert s.greeting_playing and not s.barge_ins           # the greeting goes on...
        await _wait(lambda: not s.greeting_playing)
        await stt.say("Hello.")                                 # ...and then he says hello
        await _wait(lambda: s.history[-1]["content"] == OPENING_REPLY["inbound"] and s.state == "listening")
        await asyncio.sleep(0.1)

    s, llm, said = _opening(monkeypatch, "+919480007201", events)
    assert not llm.calls and said == [s.greeting_text, OPENING_REPLY["inbound"]]
    assert "sample" not in " ".join(said)


def test_after_unclear_words_she_waits_and_then_asks_how_she_can_help(monkeypatch):
    monkeypatch.setattr(session_mod, "OPENING_WAIT_SEC", 0.4)

    async def events(s, stt, llm):
        await stt.say("अरे फेसबुक है वैसे ही")
        await _wait(lambda: s._opened and s.state == "listening", timeout=6)
        await asyncio.sleep(0.8)  # said once

    s, llm, said = _opening(monkeypatch, "+919480007202", events, direction="outbound")
    assert not llm.calls and said[1:] == [OPENING_REPLY["outbound"]]


def test_a_real_request_over_the_greeting_is_answered_after_it(monkeypatch):
    async def events(s, stt, llm):
        await stt.say("मुझे 2000 standup pouch का rate जानना था")
        assert s.greeting_playing and not llm.calls
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")

    s, llm, said = _opening(monkeypatch, "+919480007203", events, replies=["जी, exact rate हमारे expert बता देंगे।"])
    assert llm.calls[0][-1]["role"] == "system" and said[1] == "जी, exact rate हमारे expert बता देंगे।"


def test_someone_who_wants_to_stop_is_not_talked_over(monkeypatch):
    async def events(s, stt, llm):
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "मैं अभी busy हूँ"})
        assert not s.greeting_playing and s.barge_ins == 1
        await stt.on_event("speech_end", {})
        await stt.on_event("final", {"text": "मैं अभी busy हूँ बाद में call करना"})
        await _wait(lambda: len(llm.calls) == 1)

    _opening(monkeypatch, "+919480007204", events, direction="outbound", greeting_ms=3000)


def test_a_yes_to_her_question_at_the_end_of_the_greeting_counts(monkeypatch):
    async def events(s, stt, llm):
        await _wait(lambda: s.play_until - time.monotonic() < 0.6)
        await stt.say("हाँ जी")
        await _wait(lambda: len(llm.calls) == 1)

    _opening(monkeypatch, "+919480007205", events, direction="outbound")


def test_hello_later_in_the_call_is_still_a_line_check(monkeypatch):
    async def scenario():
        llm = ScriptedLLM(["जी, MOQ एक हज़ार है।"])
        s, t = await _session("+919480007206", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.say("MOQ कितना है?")
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")
        await stt.say("Hello?")
        await _wait(lambda: HELLO_REPLY["hindi"] in _agent_lines(t))
        run.cancel()
        return _agent_lines(t)

    assert asyncio.run(scenario())[-1] == HELLO_REPLY["hindi"]


# ---------------------------------------------------------------- words that were thrown away as silence
def _phone_call(monkeypatch, phone: str, events):
    monkeypatch.setattr(session_mod.settings, "background_voice_filter", True)

    async def scenario():
        llm = ScriptedLLM(["जी, ठीक है।"])
        s, t = await _session(phone, llm, monkeypatch, transport=PhoneTransport())
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await events(s, FakeSTT.instances[-1])
        await asyncio.sleep(0.15)
        run.cancel()
        return s, llm

    return asyncio.run(scenario())


async def _hear(s, seconds: float, amp: int) -> None:
    frame = tone(20, 8000, amp=amp)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        s.on_user_audio(frame)
        await asyncio.sleep(0.02)


def test_an_answer_with_a_pause_in_it_is_measured_from_its_start(monkeypatch):
    """Call 98: speech recognition reported "speech started" again after the pause, 0.6 s before the transcript, so only
    the end of the sentence was measured (880 of 1,590, under the cut-off of 900) and the answer was thrown away."""
    async def events(s, stt):
        await stt.on_event("speech_start", {})
        await _hear(s, 0.8, 4000)                         # "नहीं अभी तो मैं business ..."
        await stt.on_event("speech_end", {})
        await _hear(s, 0.6, 0)                            # the pause
        await stt.on_event("speech_start", {})            # again, for the quiet end of the same sentence
        await _hear(s, 0.5, 900)
        await stt.on_event("final", {"text": "नहीं अभी तो मैं business शुरू भी नहीं हुआ है"})
        await _wait(lambda: s.turns == 1)

    s, llm = _phone_call(monkeypatch, "+919480007207", events)
    assert s.background_ignored == 0 and len(llm.calls) == 1


def test_words_spoken_before_their_own_stretch_are_not_silence(monkeypatch):
    """Call 44: "ठीक है ठीक है 1000 पीसेस" measured 0, because the event came after the words."""
    async def events(s, stt):
        await _hear(s, 0.7, 4000)
        await _hear(s, 0.5, 30)
        await stt.on_event("speech_start", {})
        await _hear(s, 0.2, 30)
        await stt.on_event("final", {"text": "ठीक है ठीक है 1000 पीसेस"})
        await _wait(lambda: s.turns == 1)

    s, llm = _phone_call(monkeypatch, "+919480007208", events)
    assert s.background_ignored == 0 and len(llm.calls) == 1


def test_real_background_talk_is_still_ignored(monkeypatch):
    async def events(s, stt):
        await _hear(s, 0.2, 30)
        await stt.on_event("speech_start", {})
        await _hear(s, 0.8, 700)  # a TV far away
        await stt.on_event("final", {"text": "और अब समाचार"})
        await _hear(s, 0.2, 30)

    s, llm = _phone_call(monkeypatch, "+919480007209", events)
    assert s.background_ignored == 1 and not llm.calls


# ---------------------------------------------------------------- whole clauses for the checks
def _pieces(text: str) -> list[str]:
    chunker, out = SentenceChunker(), []
    for i in range(0, len(text), 4):
        out += chunker.feed(text[i:i + 4])
    tail = chunker.flush()
    return out + ([tail] if tail else [])


@pytest.mark.parametrize("claim", [
    "जी, आपका दो हज़ार pouches का order confirm हो गया है।", "जी, आपको इस पर पूरा दस percent discount मिल जाएगा।",
    "जी, आपका pouch लगभग चार रुपये per piece रहेगा।",
])
def test_a_claim_is_never_cut_in_two_before_the_guard_sees_it(claim):
    """In pieces, all three got past the reply guard (found 2026-11-30)."""
    assert any(guard_sentence(p, kit_amount=199, english=False)[1] for p in _pieces(claim))


def test_the_kit_price_stays_in_one_piece():
    line = "हमारा sample kit free है, बस one ninety nine rupees shipping charges लगते हैं।"
    assert _pieces(line) == ["हमारा sample kit free है,", "बस one ninety nine rupees shipping charges लगते हैं।"]
    bye = "जी, आपका time देने के लिए thank you! Packaging की ज़रूरत हो, तो Pouch Wale को ज़रूर याद कीजिए।"
    assert _pieces(bye)[0] == "जी, आपका time देने के लिए thank you!"


def test_an_ordinary_long_start_is_still_cut_early():
    first = _pieces("coffee beans के लिए quad seal bag pouch best रहेगा freshness के लिए।")[0]
    assert len(first) <= 40  # the voice can start while the rest is being written


# ---------------------------------------------------------------- English replies on a Hindi call
def test_an_english_reply_is_written_for_the_voice_in_english(monkeypatch):
    """It used to reach the voice as "Our एम ओ क्यू is एक हज़ार पीसेस पर डिज़ाइन." (7 of 11 such replies)."""
    cfg = {"voice": "aparna_hi_customer", "language_code": "hi-IN", "pronunciations": ["MOQ = एम ओ क्यू", "GP3 = G P three"]}
    assert speakable("Our MOQ is 1,000 pieces per design.", english_text_cfg(cfg)) == "Our MOQ is 1,000 pieces per design."
    assert english_text_cfg(cfg)["pronunciations"] == ["GP3 = G P three"]
    used: list[dict] = []
    send = FakeTTSStream.send_sentence

    async def keep(self, text):
        used.append(getattr(self, "text_cfg", self.cfg))
        await send(self, text)

    monkeypatch.setattr(FakeTTSStream, "send_sentence", keep)

    async def scenario():
        llm = ScriptedLLM(["Our MOQ is one thousand pieces per design.", "जी, MOQ एक हज़ार pieces है।"])
        s, t = await _session("+919480007210", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        for i, said in enumerate(("What is your minimum order quantity?", "अच्छा MOQ कितना है?"), 1):
            await stt.say(said)
            await _wait(lambda: len(llm.calls) == i and s.state == "listening")
        run.cancel()

    asyncio.run(scenario())
    assert [c["language_code"] for c in used] == ["en-IN", "hi-IN"]


def test_the_session_class_is_whole():
    assert callable(CallSession._last_check) and callable(CallSession._words_since)
