"""Calls 103 and 104 (2026-12-01), with two directors. What she got wrong, and what must hold on every call:
- A question that doesn't look like one, a word they put right, a worry, a request for help: answered or cleared up before
  anything of hers. She had said "समझ गई" and asked her next question.
- Our name whenever they ask who we are. The exact place once they know the area.
- An explanation when they ask for one, and nothing made up.
- "हम्म" while they talk. "अच्छा" only after they have finished, with her answer right behind it.
- A reply that a noise stopped is said after all."""
from __future__ import annotations

import asyncio
import copy
import unicodedata
from types import SimpleNamespace

import pytest

from sqlalchemy import select

from app.db import SessionLocal
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.models import Call
from app.services import call_memory, llm
from app.services import session as session_mod
from app.services.endings import asked_no_calls, no_calls_if
from app.services.line_talk import cant_hear
from app.services.prompts import (ACK_WORDS, ANSWER_THEN_WAIT_NOTE, ASK_WHICH_COMPANY_NOTE, COMPANY_INTRO_NOTE, DETAIL_NOTE,
                                  ENGLISH_PREFERRED_NOTE, HAND_OVER_NOTE, KIT_HELP_ANSWER_NOTE, KIT_HELP_NOTE,
                                  LISTENING_SOUNDS, LOCATION_NOTE, MOOD_NOTES,
                                  NO_CALLS_NOTE, OUR_NAME_NOTE, SAY_AGAIN_NOTE, THEIR_LINE_NOTE, address_note, address_parts,
                                  build_analysis_prompt, static_system_prompt)
from app.services.session import (PRINT_TECH_NOTE, CallSession, ack_fits, area_told, asks_for_info, asks_print_tech, asks_our_location, asks_our_name, asks_which_company,
                                  asks_who_we_are, location_note, place_told, wants_detail, wants_now, with_our_name)

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM
from .test_humanize_live import _agent_lines, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)
from .test_reply_speed import SlowFirst

INTRO = "हम Pouch Wale हैं, गुजरात में अहमदाबाद के पास स्थित एक packaging company।"
SPOKEN = "अहमदाबाद के नज़दीक मेहसाणा है, वहाँ देदियासन GIDC में हमारी company है।"
ADDRESS = f'"{SPOKEN}" Full address: 302, GIDC Phase 2, Mehsana, Gujarat.'
ASKED_PRODUCT = "आप किस product के लिए packaging ढूंढ रहे हैं?"
ASKED_DESIGN = "क्या आपका design ready है?"


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    c["kb_company"] += "\nWhere we are: near Ahmedabad, Gujarat.\nExact address: " + ADDRESS
    return c


PHONES = (f"+9194831031{n:02d}" for n in range(100))  # one lead per number


def _notes(cfg: dict, said: str, last: str = ASKED_DESIGN, *, before=(), mood=None, no_calls=None, language=None) -> list[str]:
    history = [*before, {"role": "assistant", "content": last}]
    stub = SimpleNamespace(history=history, cfg=cfg, notes=call_memory.EMPTY, _cut_answer=None, meant={}, order_reads={},
                           end_reads={}, ask_reads={}, _last_agent_text=lambda upto=None: last)
    return CallSession._turn_notes(stub, said, mood, no_calls, language)


# ---------------------------------------------------------------- what their line needs comes first
@pytest.mark.parametrize("said", [
    "Flexible packaging मतलब समझा नहीं।", "अच्छा अब पन्नी बनाते हैं।",
    "But not relot, retot. मुझे pouch pack करते वक्त पहले retot process करनी पड़ती है।",
    "आ शु छे? Hybrid LED तो पहली बार सुना।", "बहुत लंबा समय है ये तो Madam.",
    "design के लिए मैं ही madam struggle कर रहा हूँ मेरे पास कोई अच्छा designer भी नहीं है",
    "हाँ लेकिन मुझे तो कई और digital printing companies 15 दिन के अंदर delivery करके देने के लिए तैयार हैं",
])
def test_every_line_that_is_no_plain_question_is_read_for_what_it_needs(cfg, said):
    for text in (said, unicodedata.normalize("NFD", said)):
        notes = _notes(cfg, text)
        assert THEIR_LINE_NOTE in notes, text
        later = notes[notes.index(THEIR_LINE_NOTE) + 1:]
        assert not any("YOUR NOTES" in n for n in later)  # it comes after her next question, so it is the stronger one


def test_it_comes_after_what_the_other_notes_ask(cfg):
    """Call 104: "कोई मेरे को design करके दे दे" came with "ask ONLY which company's packaging they use"."""
    said = "अभी तो Madam मैं plain pouches use कर रहा हूँ।"
    notes = _notes(cfg, said, "क्या आप अभी कोई packaging use कर रहे हैं?")
    assert notes.index(ASK_WHICH_COMPANY_NOTE) < notes.index(THEIR_LINE_NOTE)
    assert "nothing that a note above wants you to ask" in THEIR_LINE_NOTE and "Never make up" in THEIR_LINE_NOTE
    english = _notes(cfg, "We make mayonnaise and we are still working on the design ourselves", language=ENGLISH_PREFERRED_NOTE)
    assert THEIR_LINE_NOTE in english and "English" in english[-1]  # (the language still has the last word)


@pytest.mark.parametrize("said", ["हाँ जी", "जी", "ठीक है", "अच्छा।", "नहीं"])
def test_a_short_answer_just_goes_on(cfg, said):
    assert THEIR_LINE_NOTE not in _notes(cfg, said)


def test_the_other_rules_stay_in_charge(cfg):
    line = "हम लोग namkeen बनाते हैं और Rajkot में हमारी factory है"
    assert THEIR_LINE_NOTE in _notes(cfg, line)
    assert THEIR_LINE_NOTE not in _notes(cfg, "zip lock लगेगा क्या इसमें?")  # a plain question has its own note
    assert THEIR_LINE_NOTE not in _notes(cfg, line, mood=MOOD_NOTES["busy"])
    assert THEIR_LINE_NOTE not in _notes(cfg, line, mood=MOOD_NOTES["irritated"])
    assert THEIR_LINE_NOTE not in _notes(cfg, line, no_calls=NO_CALLS_NOTE)
    assert THEIR_LINE_NOTE not in _notes(cfg, "आपकी आवाज़ नहीं आ रही है")


@pytest.mark.parametrize("said", [
    "मेरे को ये समझ में नहीं आ रहा कि zip वाला लूँ या बिना zip वाला", "समझ नहीं आ रहा कौन सा pouch लेना चाहिए",
    "मुझे समझ नहीं आता कि इतने में मुनाफ़ा कैसे होगा", "समझ नहीं आ रहा क्या करूँ, design भी नहीं है",
    "size कौन सा सही रहेगा समझ नहीं आ रहा",
])
def test_a_doubt_of_their_own_gets_an_answer(cfg, said):
    """She took these for "I didn't understand you", so she would have said sorry and repeated her last line."""
    for text in (said, unicodedata.normalize("NFD", said)):  # (after the product question: no kit offer gets in the way)
        assert not cant_hear(text), text
        notes = _notes(cfg, text, ASKED_PRODUCT)
        assert SAY_AGAIN_NOTE not in notes and notes, text
        assert {THEIR_LINE_NOTE, ANSWER_THEN_WAIT_NOTE, HAND_OVER_NOTE, KIT_HELP_NOTE, KIT_HELP_ANSWER_NOTE} & set(notes), text


@pytest.mark.parametrize("said", [
    "समझ में नहीं आया", "क्या बोला आपने? समझ नहीं आया", "आपकी बात समझ में नहीं आ रही",
    "समझ नहीं आ रहा आप क्या बोल रहे हो", "समझ नहीं आ रहा कि आप क्या पूछ रही हैं", "आवाज़ साफ़ नहीं आ रही समझ नहीं आ रहा",
    "समझ नहीं आ रहा आपकी आवाज़ कैसी आ रही है",
])
def test_she_still_says_it_again_when_they_didnt_understand_her(cfg, said):
    for text in (said, unicodedata.normalize("NFD", said)):
        assert cant_hear(text), text
        # (a question word in such a line already gave it the answer note)
        assert asks_for_info(text) or SAY_AGAIN_NOTE in _notes(cfg, text, ASKED_PRODUCT), text


def test_her_core_rules_say_the_same(cfg):
    p = static_system_prompt(cfg, "outbound", None)
    assert "WHAT THEY MEAN COMES FIRST" in p and "FEEL WITH THEM" in p and "up to four short sentences" in p
    assert "Never make up how we produce" in ANSWER_THEN_WAIT_NOTE


# ---------------------------------------------------------------- our name
@pytest.mark.parametrize("said, asks", [
    ("आप कौन सी company से बात कर रहे हैं, Madam?", True), ("कौनसी कंपनी से बोल रही हो", True),
    ("किस company से हो आप?", True), ("company कौन सी है आपकी?", True), ("which company is this?", True),
    ("What company are you calling from?", True),
    ("मैं ABC company से बोल रहा हूँ", False), ("आप किस company से pouch लेते हैं?", False),
    ("हम किसी company से नहीं लेते", False), ("अच्छी company से ही बनवाना है", False),
])
def test_asks_which_company_this_is(said, asks):
    assert asks_which_company(said) is asks


@pytest.mark.parametrize("said", [
    "आप कौन सी company से बात कर रहे हैं, Madam?", "लेकिन Madam आपका कुछ नाम तो होगा ना?", "कौन बोल रहा है?",
    "अपनी company के बारे में बताइए", "who is this?", "आपकी company का नाम क्या है?",
])
def test_who_we_are_in_any_words(said):
    assert asks_who_we_are(said)


def test_where_we_are_is_no_question_about_our_name():
    for said in ("आपकी company कहाँ है?", "Ahmedabad के पास कहाँ पे?", "हमारी company का नाम Balaji है", "zip लगेगा?"):
        assert not asks_who_we_are(said), said


def test_the_notes_for_who_we_are(cfg):
    assert COMPANY_INTRO_NOTE in _notes(cfg, "आप कौन सी company से बात कर रहे हैं, Madam?", ASKED_PRODUCT)
    said = "लेकिन Madam आपका कुछ नाम तो होगा ना? एक packaging company थोड़ी ना नाम होता है।"
    assert asks_our_name(said) and OUR_NAME_NOTE in _notes(cfg, said, ASKED_PRODUCT)
    assert "our NAME comes first" in COMPANY_INTRO_NOTE


def test_our_name_is_put_in_front_when_it_is_missing():
    bare = "जी, हम अहमदाबाद के नज़दीक एक packaging company हैं।"
    assert with_our_name(bare, "Pouch Wale", False) == "जी, हम Pouch Wale हैं। हम अहमदाबाद के नज़दीक एक packaging company हैं।"
    assert with_our_name("We are near Ahmedabad.", "Pouch Wale", True) == "We are Pouch Wale. We are near Ahmedabad."
    for said in (INTRO, "मैं PouchWale से बोल रही हूँ।", "हम पाउच वाले हैं।", unicodedata.normalize("NFD", "हम पाउचवाले हैं।"), ""):
        assert with_our_name(said, "Pouch Wale", False) == said
    assert with_our_name(bare, "", False) == bare  # (no company name in Settings)
    # her own name: ours comes right after it
    assert with_our_name("मैं Tara हूँ।", "Pouch Wale", False, agent="Tara") == "मैं Tara हूँ, Pouch Wale से।"
    assert with_our_name("I'm Tara.", "Pouch Wale", True, agent="Tara") == "I'm Tara, from Pouch Wale."
    # after "जी Madam," there is no second "जी"
    assert with_our_name("हम एक packaging company हैं।", "Pouch Wale", False, True).startswith("हम Pouch Wale हैं।")


@pytest.mark.parametrize("reply, starts", [
    ("जी, हम अहमदाबाद के नज़दीक एक packaging company हैं।", "जी, हम Pouch Wale हैं।"),          # call 104, as she said it
    ("जी Madam, हम एक packaging company हैं।", "जी Madam, हम Pouch Wale हैं।"),
    ("जी, हम Pouch Wale हैं, अहमदाबाद के पास एक packaging company।", "जी, हम Pouch Wale हैं, अहमदाबाद"),
    ("जी Madam, हम Pouch Wale हैं, अहमदाबाद के पास।", "जी Madam, हम Pouch Wale हैं, अहमदाबाद"),
])
def test_she_says_our_name_on_the_call(monkeypatch, reply, starts):
    async def scenario():
        s, t = await _session(next(PHONES), ScriptedLLM([reply]), monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].say("आप कौन सी company से बात कर रहे हैं, Madam?")
        await _wait(lambda: len(_agent_lines(t)) >= 2 and s.state == "listening")
        run.cancel()
        return _agent_lines(t)[-1]

    said = asyncio.run(scenario())
    assert said.startswith(starts) and said.count("Pouch Wale") == 1


# ---------------------------------------------------------------- where we are
@pytest.mark.parametrize("said, asks", [
    ("ठीक है, कौन से city में? अहमदाबाद के नज़दीक?", True), ("city कौन सा है?", True), ("किस शहर में हो आप?", True),
    ("लेकिन Ahmedabad के पास कहाँ पे?", True), ("आपका PIN code क्या है?", True), ("pin code बता दीजिए", True),
    ("which city are you in?", True), ("अहमदाबाद में किस area में?", True), ("exactly कौन सा इलाका है आपका?", True),
    ("किस इलाके में पड़ता है?", True), ("कौन से इलाके में courier करते हो?", False),
    ("कौन से city में delivery करते हो?", False), ("अहमदाबाद में delivery कहाँ तक होती है?", False),
    ("मेरा PIN code 380001 है", False), ("आप कौन से area में supply करते हो?", False),
    ("हम Ahmedabad में रहते हैं", False), ("हमारी city में बहुत market है", False),
])
def test_asks_for_the_place(said, asks):
    for text in (said, unicodedata.normalize("NFD", said)):
        assert asks_our_location(text) is asks, text


def test_the_exact_place_once_they_know_the_area(cfg):
    told = [{"role": "assistant", "content": f"जी, {INTRO}"}]
    assert area_told(told) and not place_told(told) and not area_told([{"role": "user", "content": "हम अहमदाबाद से हैं"}])
    assert location_note(told, None, cfg) == address_note(ADDRESS)
    # the first ask too (the user, 2026-12-02)
    assert location_note([{"role": "assistant", "content": ASKED_PRODUCT}], None, cfg) == address_note(ADDRESS)
    note = address_note(ADDRESS)
    assert f'Say: "{SPOKEN}"' in note and "302, GIDC Phase 2, Mehsana, Gujarat" in note
    assert "never say or guess one" in note and "never only the general area" in note  # (the PIN code, the area)


def test_the_address_line_as_the_team_writes_it():
    assert address_parts(ADDRESS) == (SPOKEN, "302, GIDC Phase 2, Mehsana, Gujarat")
    assert address_parts("302 GIDC Phase 2, Mehsana, Gujarat.") == ("", "302 GIDC Phase 2, Mehsana, Gujarat.")
    assert address_parts(f"“{SPOKEN}”") == (SPOKEN, "")
    assert "302 GIDC Phase 2" in address_note("302 GIDC Phase 2, Mehsana, Gujarat.")  # the old line works as before


def test_a_question_about_the_place_in_other_words(cfg):
    """The patterns don't know it, but the AI does: she has told them the area, so this time it gets the exact place."""
    asked = "मतलब किधर side में?"
    assert not asks_our_location(asked)
    told = [{"role": "assistant", "content": f"जी, {INTRO}"}, {"role": "user", "content": "अच्छा"}]
    notes = _notes(cfg, asked, before=told)
    assert any(SPOKEN in n and "Otherwise don't mention it" in n for n in notes) and notes[-1] == ANSWER_THEN_WAIT_NOTE
    assert not any(SPOKEN in n for n in _notes(cfg, asked))  # she hasn't told them the area yet
    again = [*told, {"role": "assistant", "content": SPOKEN}, {"role": "user", "content": "अच्छा"}]
    assert place_told(again) and not any(SPOKEN in n for n in _notes(cfg, asked, before=again))


# ---------------------------------------------------------------- an explanation, when they ask for one
@pytest.mark.parametrize("said, detail", [
    ("क्या detail होता है उसके अंदर थोड़ा explain करेंगे Madam अलग pouch से spout pouch में क्या अलग होता है?", True),
    ("अच्छा क्या रहेगा 4 layer में?", True), ("What are the 4 layers called?", True), ("थोड़ा समझा दीजिए ना?", True),
    ("pouch कैसे बनता है?", True), ("दोनों में फर्क क्या है?", True), ("why does it take longer?", True),
    ("zip lock लगेगा?", False), ("sample kit में क्या आता है?", False), ("MOQ कितना है?", False),
])
def test_asks_for_an_explanation(said, detail):
    for text in (said, unicodedata.normalize("NFD", said)):
        assert wants_detail(text) is detail, text


def test_the_request_really_gets_the_longer_limit(monkeypatch):
    sent = []

    class Stream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

        async def close(self):
            pass

    class Completions:
        async def create(self, **kw):
            sent.append(kw["max_tokens"])
            return Stream()

    monkeypatch.setattr(llm, "client", lambda: SimpleNamespace(chat=SimpleNamespace(completions=Completions())))

    async def ask(*notes):
        return [w async for w in llm.stream_reply([{"role": "system", "content": n} for n in notes])]

    asyncio.run(ask(ANSWER_THEN_WAIT_NOTE, DETAIL_NOTE))
    asyncio.run(ask(ANSWER_THEN_WAIT_NOTE))
    assert sent == [llm.DETAIL_TOKENS, llm.settings.llm_max_tokens]


def test_what_hybrid_led_is(cfg):
    """Call 103. "हम Hybrid LED technology use करते हैं" again would be no answer, and nothing may be made up about it."""
    first = _notes(cfg, "Madam आप कौन सी printing process follow करते हैं?")
    assert PRINT_TECH_NOTE in first
    for said in ("Hybrid LED technology क्या होती है?", "हाइब्रिड LED printing process क्या है?", "Hybrid LED क्या है?"):
        assert _notes(cfg, said, "हम Hybrid LED technology use करते हैं।")[-1] in (ANSWER_THEN_WAIT_NOTE, DETAIL_NOTE), said
    assert THEIR_LINE_NOTE in _notes(cfg, "आ शु छे? Hybrid LED तो पहली बार सुना।", "हम Hybrid LED technology use करते हैं।")
    assert asks_print_tech("sealed pouch की printing process क्या है?")  # ("led" only as its own word)


def test_an_explanation_gets_more_room(cfg):
    notes = _notes(cfg, "अच्छा क्या रहेगा 4 layer में?")
    assert notes[-2:] == [ANSWER_THEN_WAIT_NOTE, DETAIL_NOTE]
    asked = [{"role": "system", "content": n} for n in notes]
    assert llm.reply_limit(asked) == llm.DETAIL_TOKENS > llm.reply_limit(asked[:-1]) == llm.settings.llm_max_tokens
    # (their own words can't change it)
    assert llm.reply_limit([{"role": "user", "content": DETAIL_NOTE}]) == llm.settings.llm_max_tokens
    assert DETAIL_NOTE not in _notes(cfg, "zip lock लगेगा?")
    price = _notes(cfg, "rate detail में समझा दो, per piece क्या पड़ेगा?")
    assert HAND_OVER_NOTE in price and DETAIL_NOTE not in price  # what only our expert can give stays with them


# ---------------------------------------------------------------- small sounds
def test_only_hmm_while_they_talk():
    assert LISTENING_SOUNDS == {"hindi": ["हम्म।"], "english": ["Mm-hmm."]}


TELLS = "हम लोग पिछले पाँच साल से मसाले बनाते हैं और Rajkot में बेचते हैं"


async def _reply(phone: str, monkeypatch, said: str, replies, *, stall=(), **cfg):
    """One line of theirs. (her line, what played in order, her small sounds, the session)."""
    played: list[str] = []
    real = CallSession._agent_audio

    async def spy(self, pcm, turn, *, count_first=True):
        played.append("reply" if count_first else "sound")
        await real(self, pcm, turn, count_first=count_first)

    s, t = await _session(phone, SlowFirst(list(replies), list(stall)), monkeypatch, natural_variation=False, **cfg)
    run = asyncio.create_task(s.run())
    await _wait(lambda: s.greeted and s.state == "listening" and any(k.startswith("filler_") for k in s.clips))
    monkeypatch.setattr(CallSession, "_agent_audio", spy)
    for n, line in enumerate([said] if isinstance(said, str) else said, start=1):
        await FakeSTT.instances[-1].say(line)
        await _wait(lambda: len(_agent_lines(t)) >= n + 1 and s.state == "listening")
    run.cancel()
    return _agent_lines(t)[1:], played, s.sounds, s


def test_achha_comes_with_her_answer(monkeypatch):
    lines, played, sounds, s = asyncio.run(_reply(next(PHONES), monkeypatch, TELLS, ["अच्छा, मसाले! Pouch type तय है?"]))
    assert played[:2] == ["sound", "reply"]
    assert [x["kind"] for x in sounds] == ["before her answer"] and sounds[0]["word"].startswith(ACK_WORDS)
    assert lines == ["मसाले! Pouch type तय है?"]  # (not "अच्छा" twice)


def test_achha_is_not_said_twice_in_a_row(monkeypatch):
    _, played, sounds, _ = asyncio.run(_reply(next(PHONES), monkeypatch, [TELLS, TELLS.replace("पाँच", "दस")],
                                              ["मसाले, बढ़िया।", "जी, बढ़िया काम है आपका।"]))
    assert [x["kind"] for x in sounds] == ["before her answer"] and played.count("sound") == 1


@pytest.mark.parametrize("said", [
    "हाँ जी मसाले बनाते हैं",                                                                      # short
    "आप लोग मसाले के लिए कौन से pouch बनाते हैं और कैसे मिलेंगे?",                                  # a question
    "पता नहीं इसमें हमें कौन सा pouch लेना पड़ेगा मसालों के लिए",                                     # a question, "full" by its words
    "ये तो बहुत लंबा समय है Madam इतने दिन में तो मेरा season निकल जाएगा",                           # a worry
    "design के लिए मैं ही madam struggle कर रहा हूँ मेरे पास कोई अच्छा designer भी नहीं है",          # a problem
    "मुझे अभी pouch नहीं चाहिए हमने पिछले महीने ही बहुत सारे बनवा लिए थे",                          # a no
])
def test_achha_would_sound_wrong_here(monkeypatch, said):
    _, _, sounds, _ = asyncio.run(_reply(next(PHONES), monkeypatch, said, ["जी, बताती हूँ।"]))
    assert not [x for x in sounds if x["word"].startswith(ACK_WORDS)]


@pytest.mark.parametrize("reply, starts, played", [
    ("जी, मसाले बढ़िया काम है।", "जी, मसाले", True), ("अच्छा जी, मसाले। Pouch type तय है?", "मसाले।", True),
    ("अच्छा काम है आपका। Pouch type तय है?", "अच्छा काम है", True),  # (not the sound "अच्छा", so it stays)
    ("माफ़ कीजिए, आवाज़ साफ़ नहीं आई।", "माफ़ कीजिए", False), ("अरे, पाँच साल! बढ़िया।", "अरे", False),
    ("बिल्कुल जी, मसाले के लिए बनाते हैं।", "बिल्कुल जी", False),
])
def test_achha_fits_her_own_first_words(monkeypatch, reply, starts, played):
    for text in (reply, unicodedata.normalize("NFD", reply)):
        lines, _, sounds, _ = asyncio.run(_reply(next(PHONES), monkeypatch, TELLS, [text]))
        assert unicodedata.normalize("NFC", lines[0]).startswith(starts) and bool(sounds) is played, text


def test_no_achha_before_a_goodbye():
    assert not ack_fits("आपका time देने के लिए thank you! Pouch Wale को ज़रूर याद कीजिए।") and not ack_fits("ठीक है जी, आपका दिन शुभ हो।")
    assert not ack_fits("अच्छा जी।") and not ack_fits("अच्छा")  # (it would be all she says, twice)
    assert ack_fits("मसाले के लिए standup pouch अच्छा रहता है।") and ack_fits("ज़रूरत के हिसाब से pouch बनता है।")


def test_hmm_fills_the_gap_and_achha_still_comes_with_the_answer(monkeypatch):
    _, played, sounds, _ = asyncio.run(_reply(next(PHONES), monkeypatch, TELLS, ["मसाले, बढ़िया।"], stall=[0.7],
                                              filler_delay_ms=200, filler_words=["हम्म", "जी", "अच्छा"]))
    assert [(x["kind"], x["word"]) for x in sounds] == [("while she thinks", "हम्म"), ("before her answer", "अच्छा")]
    assert played[:3] == ["sound", "sound", "reply"]


def test_never_two_acknowledgements(monkeypatch):
    """Without "हम्म" in the settings "जी" fills the gap, and "अच्छा" is left out. The pause after it is kept."""
    _, _, sounds, _ = asyncio.run(_reply(next(PHONES), monkeypatch, TELLS, ["मसाले, बढ़िया।"], stall=[0.9],
                                         filler_delay_ms=200, filler_words=["जी", "अच्छा"]))
    assert [x["kind"] for x in sounds] == ["while she thinks", "pause"] and sounds[0]["word"] == "जी"
    assert sounds[1]["pause_ms"] > 100


def test_achha_never_fills_a_gap(monkeypatch):
    async def scenario():
        s, _ = await _session(next(PHONES), ScriptedLLM([]), monkeypatch, filler_words=["हम्म", "जी", "अच्छा", "अच्छा जी"])
        await s._prepare_clips()
        for text in ("zip lock लगेगा?", "हमें rice के लिए pouch चाहिए", TELLS) * 8:
            s._pick_filler(text)
        return {s._filler_texts[k] for k in s._recent_fillers}

    assert asyncio.run(scenario()) == {"हम्म", "जी"}


def test_the_small_sounds_are_saved_with_the_call(monkeypatch):
    async def scenario(said):
        s, t = await _session(next(PHONES), ScriptedLLM(["मसाले, बढ़िया।"]), monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening" and any(k.startswith("filler_") for k in s.clips))
        await FakeSTT.instances[-1].say(said)
        await _wait(lambda: len(_agent_lines(t)) >= 2 and s.state == "listening")
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        with SessionLocal() as db:
            return db.scalar(select(Call).where(Call.uuid == s.uuid)).metrics, s.sounds

    metrics, sounds = asyncio.run(scenario(TELLS))
    assert metrics["sounds"] == sounds and set(sounds[0]) == {"at_ms", "kind", "word"}
    metrics, sounds = asyncio.run(scenario("हाँ जी"))
    assert sounds == [] and "sounds" not in metrics  # (nothing is saved for a call without any)


# ---------------------------------------------------------------- a reply that a noise had stopped
def _noises(monkeypatch, *texts: str) -> None:
    """The finals that have no voice behind them."""
    heard: list[str] = []
    real = CallSession._heard

    def hear(self, text):
        heard.append(text)
        return real(self, text)

    monkeypatch.setattr(CallSession, "_heard", hear)
    monkeypatch.setattr(CallSession, "_no_voice", lambda self, now: (heard[-1] in texts, 0.1))


async def _stopped_by(phone: str, monkeypatch, final: str, partial: str = "regular pouch से", wait: float = 0.3):
    llm_ = SlowFirst(["(stopped)", "spout pouch में एक ढक्कन होता है।"], [5.0, 0])
    s, t = await _session(phone, llm_, monkeypatch)
    run = asyncio.create_task(s.run())
    await _wait(lambda: s.greeted and s.state == "listening")
    stt = FakeSTT.instances[-1]
    asked = "spout pouch में क्या अलग होता है?"
    await stt.say(asked)
    await _wait(lambda: len(llm_.calls) == 1)
    await stt.on_event("speech_start", {})
    await stt.on_event("partial", {"text": partial})
    await _wait(lambda: llm_.stopped == [0])
    await stt.on_event("speech_end", {})
    await asyncio.sleep(wait)
    await stt.on_event("final", {"text": final})
    with_reply = True
    try:
        await _wait(lambda: len(_agent_lines(t)) >= 2 and s.state == "listening", timeout=2.5)
    except AssertionError:
        with_reply = False
    run.cancel()
    return s, t, llm_, asked, with_reply


@pytest.mark.parametrize("final", ["से।", ""])  # a word made of noise, or no words at all
def test_a_reply_stopped_by_a_noise_is_said_after_all(monkeypatch, final):
    """Call 104: a question about spout pouches got no answer for 10 s, until "मेरी आवाज़ आ रही है आपको?"."""
    _noises(monkeypatch, "से।")
    s, t, llm_, asked, answered = asyncio.run(_stopped_by(next(PHONES), monkeypatch, final))
    assert answered and len(llm_.calls) == 2 and _agent_lines(t)[-1] == "spout pouch में एक ढक्कन होता है।"
    assert [m["content"] for m in s.history if m["role"] == "user"] == [asked]  # their question is in there once
    assert s.turns == 1 and not s.pending_user


def test_three_words_are_somebody_speaking(monkeypatch):
    """Call 104: "regular pouch से।" was 19% voice-like, so it was taken for noise."""
    _noises(monkeypatch, "regular pouch से।")
    s, _, llm_, asked, answered = asyncio.run(_stopped_by(next(PHONES), monkeypatch, "regular pouch से।"))
    assert answered and s.noise_ignored == 0
    assert [m["content"] for m in s.history if m["role"] == "user"] == [asked, "regular pouch से।"]  # both are answered
    assert len(llm_.calls) == 2


def test_not_after_a_long_time(monkeypatch):
    monkeypatch.setattr(session_mod, "ANSWER_AGAIN_SEC", 0.1)
    _noises(monkeypatch, "से।")
    s, _, llm_, _, answered = asyncio.run(_stopped_by(next(PHONES), monkeypatch, "से।"))
    assert not answered and len(llm_.calls) == 1 and s.noise_ignored == 1


def test_a_reply_they_heard_the_start_of_is_not_said_again(monkeypatch):
    _noises(monkeypatch, "से।")
    monkeypatch.setattr(FakeTTSStream, "ms_per_sentence", 2500)

    async def scenario():
        llm_ = ScriptedLLM(["spout pouch में एक ढक्कन होता है।", "(never)"])
        s, _ = await _session(next(PHONES), llm_, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.say("spout pouch में क्या अलग होता है?")
        await _wait(lambda: s._turn_first_audio > 0 and s.agent_audible())
        await asyncio.sleep(0.3)
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "regular pouch से"})
        await _wait(lambda: not s.agent_audible())
        await stt.on_event("final", {"text": "से।"})
        await asyncio.sleep(0.5)
        run.cancel()
        return len(llm_.calls), s._unsaid

    assert asyncio.run(scenario()) == (1, None)


# ---------------------------------------------------------------- "don't call if ..." (only with the user's OK)
@pytest.mark.parametrize("said, conditional", [
    ("पर अगर इतना लंबा समय लेने वाले हैं तो call मत करना।", True), ("if it takes 25 days then don't call me", True),
    ("अगर rate ज़्यादा है तो मुझे call मत करो", True),
    ("मुझे call मत करना", False), ("don't call me again", False), ("if you don't mind, don't call me", False),
    ("हो सके तो मत call करना, अगर ज़रूरत हुई तो मैं करूँगा", False), ("अगर rate कम है तो call करना", False),
])
def test_a_condition_is_a_worry(said, conditional):
    for text in (said, unicodedata.normalize("NFD", said)):
        assert no_calls_if(text) is conditional, text
        if conditional:
            assert not asked_no_calls(text)
            history = [{"role": "assistant", "content": ASKED_DESIGN}]
            assert wants_now(history, text, {(text, ASKED_DESIGN): "no_calls"}) == ""  # also when the AI read it as a no
    assert asked_no_calls("मुझे call मत करना") and asked_no_calls("if you don't mind, don't call me")


def test_the_scoring_after_the_call_knows_it_too(cfg):
    assert "only under a condition" in build_analysis_prompt(cfg, None, "CUSTOMER: हाँ", "outbound")[0]["content"]
