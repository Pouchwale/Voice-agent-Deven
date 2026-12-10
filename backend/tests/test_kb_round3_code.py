"""The head's Round 3 answers (10 Dec 2026) that the Knowledge base alone could not carry:
- our PIN code may be said when a caller asks for it ("PIN code: ..." in Company), digit by digit, never as a big number;
- "पन्नी / plain / polythene बनाते हो?" asks about one kind of packaging: the Knowledge base answers it, not the
  what-we-make line (which never said yes or no to it)."""
from __future__ import annotations

import copy
import unicodedata

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services.knowledge import facts_text, heer_text, pin_code, render_business_knowledge
from app.services.numbers import digits_spoken, speak_numbers_hindi
from app.services.prompts import (ANSWER_THEN_WAIT_NOTE, WHAT_WE_MAKE_NOTE, address_note, static_system_prompt,
                                  where_next_note)
from app.services.session import asks_what_we_make, location_note

from .test_calls_103_104 import _notes

ONE_LINE = "अहमदाबाद के नज़दीक मेहसाणा में हमारी Pouch Wale company है।"
PIN = "384002"
PIN_HI = "तीन आठ चार शून्य शून्य दो"
PIN_EN = "three eight four zero zero two"
ASKED_PRODUCT = "आप किस product के लिए packaging ढूंढ रहे हैं?"


def _cfg(pin_line: str | None = f"PIN code: {PIN}") -> dict:
    c = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    c["kb_company"] += f'\nWhere we are: Mehsana, near Ahmedabad, Gujarat.\nExact address: "{ONE_LINE}"'
    if pin_line:
        c["kb_company"] += "\n" + pin_line
    c["kb_products"] += ("\nPouch types: we also make paper pouches, plain (unprinted) pouches and plain polythene bags "
                         "(पन्नी).")
    return c


# ---------------------------------------------------------------- the PIN code line
@pytest.mark.parametrize("line, pin", [
    (f"PIN code: {PIN}", PIN), ("PIN code: 384 002", PIN), (f"Pin-code: {PIN} (Mehsana)", PIN), (f"pin code:{PIN}", PIN),
    ("PIN code: 012345", ""), ("PIN code: 38400", ""), ("PIN code: 3840021", ""), ("PIN code: our team shares it", ""),
    (None, ""),
])
def test_the_pin_code_line(line, pin):
    assert pin_code(_cfg(line)) == pin


def test_the_pin_code_stays_out_of_her_prompt_and_her_facts():
    cfg = _cfg()
    assert PIN not in heer_text(cfg, "kb_company") and "PIN code" not in render_business_knowledge(cfg)
    assert PIN not in facts_text(cfg)
    assert f"PIN code: {PIN}" in render_business_knowledge(cfg, for_agent=False)  # the review agent sees what she was given
    assert ONE_LINE not in render_business_knowledge(cfg)  # (the address line too, as before)


# ---------------------------------------------------------------- what she is told when they ask
def test_with_a_pin_code_she_gets_it_digit_by_digit():
    address = f'"{ONE_LINE}"'
    note = address_note(address, PIN)
    assert f'Say: "{ONE_LINE}"' in note
    assert f'"हमारा PIN code {PIN_HI} है"' in note and f'"Our PIN code is {PIN_EN}"' in note
    assert "say only that" in note and "never say or guess one" not in note and PIN not in note
    assert note.endswith("Your reply must NOT contain a question mark.")


def test_without_a_pin_code_nothing_changes():
    address = f'"{ONE_LINE}" Full address: 302, GIDC Phase 2, Mehsana, Gujarat.'
    assert address_note(address) == address_note(address, "")
    assert "add that our team will share it: never say or guess one" in address_note(address)
    plain = "302 GIDC Phase 2, Mehsana, Gujarat."
    assert "PIN" not in address_note(plain)  # an address without quotes: the note is as it was
    assert PIN_HI in address_note(plain, PIN)


def test_the_location_note_reads_the_pin_from_the_knowledge_base():
    told = [{"role": "assistant", "content": ASKED_PRODUCT}]
    assert location_note(told, None, _cfg()) == address_note(f'"{ONE_LINE}"', PIN)
    assert location_note(told, None, _cfg(None)) == address_note(f'"{ONE_LINE}"')
    assert PIN_HI in where_next_note(f'"{ONE_LINE}"', PIN)


@pytest.mark.parametrize("said", ["आपका PIN code क्या है?", "pin code बता दीजिए", "PIN code क्या है आपका?"])
def test_a_caller_asking_for_the_pin_code_gets_it(said):
    for text in (said, unicodedata.normalize("NFD", said)):
        notes = _notes(_cfg(), text, ASKED_PRODUCT)
        assert any(PIN_HI in n for n in notes), text
        assert not any(PIN_HI in n for n in _notes(_cfg(None), text, ASKED_PRODUCT))


def test_after_the_area_a_question_in_other_words_gets_the_pin_code_too():
    """She has said we are near Ahmedabad; "मतलब किधर side में?" is a question about the place the patterns don't know,
    so the note for it carries the exact place, and with it the PIN code for when that is what they meant."""
    told = [{"role": "assistant", "content": "जी, हम Pouch Wale हैं, गुजरात में अहमदाबाद के पास स्थित एक packaging company।"},
            {"role": "user", "content": "अच्छा"}]
    notes = _notes(_cfg(), "मतलब किधर side में?", before=told)
    assert any("Otherwise don't mention it" in n and PIN_HI in n for n in notes)
    assert not any(PIN_HI in n for n in _notes(_cfg(None), "मतलब किधर side में?", before=told))


def test_her_rules_allow_only_our_own_pin_code():
    prompt = static_system_prompt(_cfg())
    assert "GST number, pincode, order id" not in prompt
    assert "the customer's pincode" in prompt and "Our own PIN code only when a note for this reply gives it" in prompt


# ---------------------------------------------------------------- the voice
@pytest.mark.parametrize("text, spoken", [
    (f"हमारा PIN code {PIN} है।", f"हमारा PIN code {PIN_HI} है।"),
    (f"पिन कोड: 384 002", f"पिन कोड: {PIN_HI}"),
    (f"PIN {PIN}", f"PIN {PIN_HI}"),
    (f"{PIN} pieces", "तीन लाख चौरासी हज़ार दो pieces"),  # a quantity is still a number
    ("हमारा address है 302, GIDC Phase 2", "हमारा address है तीन सौ दो, GIDC Phase दो"),
])
def test_a_pin_code_is_read_digit_by_digit(text, spoken):
    assert speak_numbers_hindi(text) == spoken


def test_digits_spoken():
    assert digits_spoken(PIN) == PIN_HI and digits_spoken(PIN, english=True) == PIN_EN
    assert digits_spoken("384 002") == PIN_HI


# ---------------------------------------------------------------- "पन्नी बनाते हो?"
@pytest.mark.parametrize("said", [
    "अच्छा, पन्नी बनाते हैं?", "पन्नी भी बनाते हो क्या?", "plain pouch बनाते हो?", "polythene bag बनाते हो?",
    "सादे pouch बनाते हो क्या?", "बिना print वाले pouch बनाते हो?", "आप प्लेन पाउच बनाते हैं?", "क्या आप पॉलिथीन बनाते हैं?",
])
def test_a_kind_of_plain_packaging_is_answered_from_the_knowledge_base(said):
    for text in (said, unicodedata.normalize("NFD", said)):
        assert not asks_what_we_make(text), text
        notes = _notes(_cfg(), text, ASKED_PRODUCT)
        assert WHAT_WE_MAKE_NOTE not in notes and ANSWER_THEN_WAIT_NOTE in notes, text


@pytest.mark.parametrize("said", ["आप क्या बनाते हो?", "आप लोग क्या क्या बनाते हैं?", "आप क्या बनाते हो, explain कीजिए?",
                                  "what do you make?"])
def test_what_do_you_make_still_gets_the_what_we_make_line(said):
    assert asks_what_we_make(said)
    assert WHAT_WE_MAKE_NOTE in _notes(_cfg(), said, ASKED_PRODUCT)
