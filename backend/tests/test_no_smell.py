"""Tara never talks about smell (the user, 2026-11-30: "remove the aroma").

It was never in the Knowledge base: her built-in instructions had it as a reason for a pouch, and she said "aroma" in 16
lines of 10 real calls. The first sentences below are from them."""
from __future__ import annotations

import asyncio

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services.llm import SentenceChunker
from app.services.no_smell import SAFE, about_smell, mentions_smell, without_smell
from app.services.prompts import ENGLISH_LAST_NOTE, SMELL_NOTE, SMELL_SAID_NOTE, static_system_prompt
from app.services.reply_guard import SAFE_LINES, guard_sentence
from app.services.session import SMELL_NOTE as SESSION_NOTE

from .fakes import FakeSTT, ScriptedLLM
from .test_endings import _talk
from .test_humanize_live import _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)

HINDI, ENGLISH = SAFE


@pytest.mark.parametrize("said, spoken", [
    # real calls: 99, 99, 97, 68, 74, 90, 90, 95, 82
    ("coffee beans के लिए quad seal bag pouch मिलता है, जो freshness और aroma को बनाए रखता है।",
     "coffee beans के लिए quad seal bag pouch मिलता है, जो freshness को बनाए रखता है।"),
    ("center seal pouch में foil layer लगाना possible है, जो moisture और aroma को बचाता है।",
     "center seal pouch में foil layer लगाना possible है, जो moisture को बचाता है।"),
    ("आमतौर पर 3 से 5 layers होती हैं, जो moisture, oxygen और aroma को रोकती हैं।",
     "आमतौर पर 3 से 5 layers होती हैं, जो moisture और oxygen को रोकती हैं।"),
    ("spices के लिए भी stand-up pouch या center seal pouch बढ़िया रहता है, क्योंकि aroma और moisture से बचाता है।",
     "spices के लिए भी stand-up pouch या center seal pouch बढ़िया रहता है, क्योंकि moisture से बचाता है।"),
    ("dry fruits के लिए standup pouch best रहेगा क्योंकि ये moisture और aroma दोनों को अच्छे से रोकता है और shelf पर भी अच्छा दिखता है।",
     "dry fruits के लिए standup pouch best रहेगा क्योंकि ये moisture को अच्छे से रोकता है और shelf पर भी अच्छा दिखता है।"),
    ("zipper pouch ठीक रहेगा क्योंकि ये airtight होता है और aroma को बाहर जाने नहीं देता।", "zipper pouch ठीक रहेगा क्योंकि ये airtight होता है।"),
    ("इसलिए high-barrier pouch या vacuum pouch सबसे सही रहेगा, जिससे freshness बनी रहे और smell leak न हो।",
     "इसलिए high-barrier pouch या vacuum pouch सबसे सही रहेगा, जिससे freshness बनी रहे।"),
    ("standup pouch या center seal pouch aroma और shelf life के लिए अच्छे विकल्प हैं।",
     "standup pouch या center seal pouch shelf life के लिए अच्छे विकल्प हैं।"),
    ("packaging की quality, moisture और aroma से protection बहुत ज़रूरी होती है, ताकि product fresh रहे।",
     "packaging की quality और moisture से protection बहुत ज़रूरी होती है, ताकि product fresh रहे।"),
    # practice calls and others
    ("इससे product की freshness और खुशबू बनी रहती है।", "इससे product की freshness बनी रहती है।"),
    ("aroma बनाए रखने के लिए quad seal bag best रहेगा।", "quad seal bag best रहेगा।"),
    ("गुलाब की खुशबू वाले phenyl के लिए spout pouch best रहेगा।", "spout pouch best रहेगा।"),
    ("खुशबू के बारे में हमारे expert आपको बताएँगे।", "इसके बारे में हमारे expert आपको बताएँगे।"),
    ("जी, quad seal pouch में 4-layer material होता है, जो aroma अच्छी तरह से रखता है।", "जी, quad seal pouch में 4-layer material होता है।"),
    ("ये aroma, moisture और oxygen से बचाता है।", "ये moisture और oxygen से बचाता है।"),
    ("ये moisture, aroma, oxygen से बचाता है।", "ये moisture, oxygen से बचाता है।"),
    ("ये moisture, aroma और कीड़ों से बचाता है।", "ये moisture और कीड़ों से बचाता है।"),
    # nothing is left without it: our expert
    ("जी, quad seal pouch aroma ठीक से रखता है, क्योंकि इसमें layers होती हैं जो खुशबू बचाए रखती हैं।", HINDI),
    ("खुशबू बनी रहती है।", HINDI), ("ख़ुशबू अच्छी रहेगी।", HINDI), ("smell leak नहीं होगी।", HINDI),
    ("क्या आपको aroma वाला pouch चाहिए?", "")])
def test_her_sentence_without_smell(said, spoken):
    assert without_smell(said) == spoken and not mentions_smell(spoken)


@pytest.mark.parametrize("said, spoken", [
    ("A quad seal bag keeps moisture and aroma in.", "A quad seal bag keeps moisture in."),
    ("It protects the aroma and freshness of your coffee.", "It protects the freshness of your coffee."),
    ("To keep the aroma in, a quad seal bag works best.", "A quad seal bag works best."),
    ("Stand-up pouches are good for coffee because they keep the aroma fresh.", "Stand-up pouches are good for coffee."),
    ("The smell won't escape.", ENGLISH), ("Our expert will tell you about the aroma.", "Our expert will tell you about that.")])
def test_her_english_sentence_without_smell(said, spoken):
    assert without_smell(said, english=True) == spoken and not mentions_smell(spoken)


@pytest.mark.parametrize("said", [
    "हमारा MOQ एक हज़ार pieces per design है।", "ये moisture और oxygen से बचाता है, जिससे product fresh रहता है।",
    "दो fragrance हैं, नींबू और गुलाब, समझ गई।", "Your lemon fragrance is one design and the rose one is another.",
    "We can do up to eight colours."])
def test_everything_else_stays_as_it_is(said):
    assert without_smell(said) == without_smell(said, english=True) == said


def test_an_answer_about_smell_is_always_our_expert():
    trimmed = "चाय की खुशबू बाहर न जाने के लिए 4-layer pouch best रहेगा।"
    assert without_smell(trimmed) == "4-layer pouch best रहेगा।" and without_smell(trimmed, asked=True) == HINDI
    assert without_smell("जी, 4-layer pouch best रहेगा।", asked=True) == "जी, 4-layer pouch best रहेगा।"
    assert without_smell("क्योंकि ये aroma को बचाता है।", begun=True) == ""  # it only went on a finished part


@pytest.mark.parametrize("said", [
    "चाय की खुशबू बाहर तो नहीं जाएगी?", "कौन सा material चाय की खुशबू बाहर नहीं जाने देगा?", "aroma बना रहेगा क्या?", "खुशबू बनी रहेगी ना?",
    "smell तो नहीं आएगी pouch से?", "pouch से smell आती है क्या?", "aroma के लिए कौन सा pouch best है?", "aroma?", "और खुशबू का?",
    "चाय की खुशबू बाहर नहीं निकलनी चाहिए", "packet में से महक नहीं आनी चाहिए", "पिछली बार खुशबू उड़ जाती थी",
    "Will it keep the aroma in?", "does the smell stay inside"])
def test_a_customer_who_brings_up_smell(said):
    assert about_smell(said)


@pytest.mark.parametrize("said", [
    "भूनते-भूनते खुशबू भी आती है, लोग वही प्यार से sattu खरीदते हैं", "दो तरह के fragrance हैं, एक नींबू वाला और एक गुलाब वाला",
    "हम खुशबू वाली अगरबत्ती बनाते हैं, moisture से बचना चाहिए", "हम खुशबू वाली अगरबत्ती बाहर भेजते हैं", "हम perfume बनाते हैं", "freshness बनी रहेगी?", "Aroma Foods से बोल रहा हूँ"])
def test_a_product_with_a_smell_of_its_own(said):
    assert not about_smell(said)


def test_the_guard_takes_it_out_and_still_checks_the_rest():
    assert guard_sentence("ये moisture और aroma से बचाता है।", kit_amount=199) == ("ये moisture से बचाता है।", "smell")
    assert guard_sentence("खुशबू बनी रहती है।", kit_amount=199) == (HINDI, "smell")
    assert guard_sentence("ये moisture और aroma से बचाता है, दो रुपये per piece में।", kit_amount=199) == (SAFE_LINES["money"][0], "money")
    assert guard_sentence("चाय की खुशबू के लिए 4-layer pouch best है।", kit_amount=199, smell_asked=True) == (HINDI, "smell")
    assert guard_sentence("ये moisture से बचाता है।", kit_amount=199) == ("ये moisture से बचाता है।", None)


def test_the_guard_on_a_call_knows_what_was_said_before(cfg_stub=None):
    from app.services.session import CallSession

    class S:
        english, uuid, cfg, guard_events = False, "test-smell", dict(DEFAULT_AGENT_SETTINGS), []
        history = [{"role": "user", "content": "coffee के लिए pouch चाहिए"}]
        _allowed_numbers, _facts_numbers = CallSession._allowed_numbers, None  # (what _guard asks since N-3)

    s = S()
    assert CallSession._guard(s, "क्योंकि ये aroma को बचाता है।", ["quad seal bag coffee के लिए सही रहता है"], 1) == ""
    assert CallSession._guard(s, "क्योंकि ये aroma को बचाता है।", [], 1) == HINDI
    s.history = [*s.history, {"role": "user", "content": "खुशबू बनी रहेगी?"}]
    assert CallSession._guard(s, "quad seal bag में खुशबू और freshness बनी रहती है।", [], 2) == HINDI


def test_her_instructions_have_no_aroma_but_the_rule():
    assert SESSION_NOTE is SMELL_NOTE
    for direction in ("outbound", "inbound"):
        prompt = static_system_prompt(dict(DEFAULT_AGENT_SETTINGS), direction, None)
        assert "oxygen, shelf life" in prompt and "(6) anything about smell: never bring it up" in prompt
        assert prompt.lower().count("aroma") == 1  # only in "never say "aroma""


def _pieces(sentence: str) -> list[str]:
    """The pieces a reply is spoken in, as the AI writes it word by word."""
    chunker, out = SentenceChunker(), []
    for word in sentence.split(" "):
        out += chunker.feed(word + " ")
    return [p for p in (*out, chunker.flush()) if p]


def test_the_first_piece_never_ends_before_the_list_is_complete():
    """"ये freshness और" | "aroma को बनाए रखता है": the second half alone couldn't be put right."""
    for whole in ("इसमें आपके product की freshness और aroma लंबे समय तक बनी रहती है।",
                  "ये standup pouch आपके लिए सही है और aroma को बाहर जाने नहीं देता।"):
        assert _pieces(whole) == [whole]
    assert without_smell(_pieces("इसमें आपके product की freshness और aroma लंबे समय तक बनी रहती है।")[0]) == \
        "इसमें आपके product की freshness लंबे समय तक बनी रहती है।"
    # the text comes letter by letter: wherever the first piece is cut, it never ends with the word that joins the next one
    for join in ("और", "क्योंकि", "and"):
        cut = set()
        for long in range(12, 46):
            chunker, pieces = SentenceChunker(), []
            whole = f"{'क' * 8} {'ख' * (long - 9)} {join} shelf पर अच्छा दिखता है।"
            for letter in whole:
                pieces += chunker.feed(letter)
            pieces = [p for p in (*pieces, chunker.flush()) if p]
            assert " ".join(pieces) == whole and not any(p.endswith(f" {join}") for p in pieces), pieces
            cut.add(pieces[1].split()[0] if len(pieces) > 1 else "")
        assert join in cut


def _notes_for(monkeypatch, phone: str, line: str, **cfg) -> list[str]:
    async def scenario():
        llm = ScriptedLLM(["जी।"])
        s, _ = await _session(phone, llm, monkeypatch, **cfg)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].say(line)
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")
        run.cancel()
        return [m["content"] for m in llm.calls[0] if m["role"] == "system"]

    return asyncio.run(scenario())


def test_she_gets_the_rule_when_they_bring_it_up(monkeypatch):
    assert _notes_for(monkeypatch, "+919481101001", "चाय की खुशबू बाहर तो नहीं जाएगी?")[-1] == SMELL_NOTE
    said = _notes_for(monkeypatch, "+919481101002", "चाय की खुशबू बाहर नहीं निकलनी चाहिए")
    assert SMELL_SAID_NOTE in said and SMELL_NOTE not in said
    english = _notes_for(monkeypatch, "+919481101003", "Can you speak in English please? Will it keep the aroma in?")
    assert any(n in english for n in (SMELL_NOTE, SMELL_SAID_NOTE)) and english[-1].startswith(ENGLISH_LAST_NOTE[:40])
    variants = _notes_for(monkeypatch, "+919481101004", "दो fragrance हैं, एक नींबू और एक गुलाब")
    assert SMELL_NOTE not in variants and SMELL_SAID_NOTE not in variants


def test_on_a_call_she_never_says_it(monkeypatch):
    s, said = _talk(monkeypatch, "+919481101005",
                    ["जी, coffee के लिए quad seal bag अच्छा है। ये freshness और aroma को बनाए रखता है।",
                     "जी, 4-layer pouch से खुशबू बाहर नहीं जाएगी।"],
                    ["coffee beans के लिए pouch चाहिए", "खुशबू बाहर तो नहीं जाएगी?"], qualification_questions=[])
    assert said == ["जी, coffee के लिए quad seal bag अच्छा है। ये freshness को बनाए रखता है।", HINDI]
    assert [e["kind"] for e in s.guard_events] == ["smell", "smell"]
