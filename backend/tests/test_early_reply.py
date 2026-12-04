"""Roadmap B2 (4 Dec 2026): the early reply in either script, restarted from the newest partial transcript.

The early reply is written from the partial transcript the moment the customer stops; the final one decides whether
it is used. Up to 4 Dec it was thrown away when the final wrote the same words in the other script ("मटेरियल" /
"material"), and once dropped it was never started again for that turn. With the setting early_reply_v2 (off by
default: the call behaves as before) the two are compared in either script, numbers and negations exactly, and a
newer partial after they stopped starts it again. Speech recognition and the AI are fakes: nothing reaches a provider."""
from __future__ import annotations

import asyncio

import pytest

from app.services import early_reply as er
from app.services import session as session_mod
from app.services.session import CallSession

from .fakes import FakeSTT, ScriptedLLM
from .test_humanize_live import REAL_PREFETCH, _agent_lines, _session, _wait, fakes  # noqa: F401  (the fixture)


# ---------------------------------------------------------------- the same words, whatever the script
@pytest.mark.parametrize("partial,final", [
    ("मिल्क पाउडर के रिगार्डिंग चाहिए", "milk powder के regarding चाहिए"),       # logged on a call (words differ)
    ("और कोई मटेरियल", "और कोई material"),
    ("मेरा स्पाइस का बिजनेस है", "मेरा spices का business है"),
    ("राउंड वन मंथ", "around 1 month"),
    ("फिर हम थ्री साइड सील पाउच", "फिर हम 3 side seal pouch"),
    ("कौन सा मटेरियल आप यूज करेंगे", "कौन सा material आप use करेंगे"),
    ("तो क्या आप डिजाइन में मदद करेंगे", "तो क्या आप design में मदद करेंगे"),
    ("मुझे 1 लाख पीसेस चाहिए", "मुझे 1,00,000 pieces चाहिए"),             # numbers written two ways, the same value
    ("पर मंथ 3 थाउजेंड", "per month 3000"),
    ("नो", "no"),
    ("हाँ जी ओके", "okay"),                                                # reactions are not the words
])
def test_the_same_words_in_either_script(partial, final):
    assert er.same_words(partial, final)


@pytest.mark.parametrize("partial,final", [
    ("मुझे 5 हज़ार pouch चाहिए", "मुझे 6 हज़ार pouch चाहिए"),             # a number: exactly
    ("मुझे 1 लाख pieces", "मुझे 10 लाख pieces"),
    ("1.50 लाख", "150 लाख"),                                              # a decimal is not a digit group
    ("design चाहिए", "design नहीं चाहिए"),                                # a negation: exactly
    ("नहीं चाहिए", "अभी चाहिए"),
    ("ठीक है करो", "ठीक है करे"),                                          # one script: equal only (a vowel is grammar)
    ("मुझे rice", "मुझे rice के लिए pouch चाहिए"),                          # more words: not the same
    ("पाउच का fix करो ठीक है दस दस दस", "पाउच का fix करो ठीक है"),         # logged: the partial ran on
    ("साउथ", "pouch"),                                                     # logged: other words
    ("टेंडर द पाउच", "stand up pouch"),
])
def test_other_words_numbers_or_negations_are_not_the_same(partial, final):
    assert not er.same_words(partial, final)


def test_the_sound_of_a_word_is_the_same_in_both_scripts():
    assert er.sound("मिल्क") == er.sound("milk") == "mlk"
    assert er.sound("पाउडर") == er.sound("powder") == "pdr"
    assert er.sound("राउंड") == "rnd" and er.sound("सर्च") == er.sound("search") == "src"


# ---------------------------------------------------------------- on a call
async def _stop_with(stt, partial: str) -> None:
    await stt.on_event("speech_start", {})
    await stt.on_event("partial", {"text": partial})
    await stt.on_event("speech_end", {})


@pytest.mark.parametrize("v2", [False, True])
def test_an_early_reply_in_the_other_script_is_used_only_with_the_setting(monkeypatch, v2):
    monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)
    monkeypatch.setattr(session_mod.settings, "early_reply_v2", v2)

    async def scenario():
        llm = ScriptedLLM(["जी, laminated material अच्छा रहेगा।", "जी, laminated material अच्छा रहेगा।"], delay=0.02)
        s, t = await _session(f"+91948000021{int(v2)}", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stop_with(stt, "मुझे मटेरियल के बारे में बताइए")
        await _wait(lambda: len(llm.calls) == 1)
        await asyncio.sleep(0.2)
        await stt.on_event("final", {"text": "मुझे material के बारे में बताइए"})
        await _wait(lambda: any("laminated" in x for x in _agent_lines(t)))
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert (s.prefetch_used, len(llm.calls)) == ((1, 1) if v2 else (0, 2))
    assert s.history[-2] == {"role": "user", "content": "मुझे material के बारे में बताइए"}  # the final words are what is kept


@pytest.mark.parametrize("v2", [False, True])
def test_a_newer_partial_after_they_stopped_starts_the_early_reply_again(monkeypatch, v2):
    monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)
    monkeypatch.setattr(session_mod.settings, "early_reply_v2", v2)

    async def scenario():
        llm = ScriptedLLM(["(for the first words)", "जी, rice के लिए stand-up pouch।", "जी, rice के लिए stand-up pouch।"],
                          delay=0.02)
        s, t = await _session(f"+91948000022{int(v2)}", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stop_with(stt, "मुझे rice")
        first = s._prefetch
        await _wait(lambda: len(llm.calls) == 1)
        await stt.on_event("partial", {"text": "मुझे rice के लिए pouch चाहिए"})  # re-decoded after they stopped
        restarted = s._prefetch
        await asyncio.sleep(0.2)
        await stt.on_event("final", {"text": "मुझे rice के लिए pouch चाहिए"})
        await _wait(lambda: any("stand-up" in x for x in _agent_lines(t)))
        run.cancel()
        return s, t, llm, first, restarted

    s, t, llm, first, restarted = asyncio.run(scenario())
    assert first is not None and first is not restarted
    assert not any("for the first words" in x for x in _agent_lines(t))
    if v2:
        assert restarted is not None and restarted.key == session_mod._turn_key("मुझे rice के लिए pouch चाहिए")
        assert s.prefetch_used == 1 and len(llm.calls) == 2  # the restarted one was used: no third request
    else:
        assert restarted is None and s.prefetch_used == 0 and len(llm.calls) == 2  # as before: written again


def test_a_newer_partial_while_they_still_speak_does_not_start_it(monkeypatch):
    monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)
    monkeypatch.setattr(session_mod.settings, "early_reply_v2", True)

    async def scenario():
        llm = ScriptedLLM(["(too early)", "जी, बताइए।"])
        s, t = await _session("+919480000203", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await _stop_with(stt, "मुझे pouch")
        await stt.on_event("speech_start", {})  # they go on
        await stt.on_event("partial", {"text": "मुझे pouch चाहिए अभी"})
        assert s._prefetch is None
        run.cancel()

    asyncio.run(scenario())


def test_english_calls_get_an_early_reply_with_the_setting(monkeypatch):
    monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)
    monkeypatch.setattr(session_mod.settings, "early_reply_v2", True)

    async def scenario():
        llm = ScriptedLLM(["Sure.", "Right, five thousand pouches."], delay=0.02)
        s, t = await _session("+919480000204", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.say("Please talk in English", partial_first=False)
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")
        await _stop_with(stt, "फाइव थाउजेंड पाउच")  # Sarvam's partials in an English call are in Devanagari
        assert s._prefetch is not None
        await _wait(lambda: len(llm.calls) == 2)
        await asyncio.sleep(0.2)
        await stt.on_event("final", {"text": "5,000 pouch"})
        await _wait(lambda: any("five thousand" in x for x in _agent_lines(t)))
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert s.prefetch_used == 1 and len(llm.calls) == 2
