"""S2-5 (SUPER CHAT_2): how Heer says numbers, units, prices and English packaging words inside Hindi sentences, on a
table of her real reply sentences from stored calls (call ids in the table), with the live voice (aparna_hi_customer)
and the shipped pronunciation fixes. Audit: audit-2026-12-02/super/s2/speakable.md."""
from __future__ import annotations

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import sarvam
from app.services.sarvam import english_sentence, speakable

CFG = {**DEFAULT_AGENT_SETTINGS, "voice": "aparna_hi_customer", "language_code": "hi-IN"}

REAL = [  # (call, what she wrote, what the voice is sent today)
    (13, "क्या आपको कल सुबह 10 बजे हमारी packaging expert से बात करनी है?",
     "क्या आपको कल सुबह दस बजे हमारी पैकेजिंग एक्सपर्ट से बात करनी है?"),
    (44, "क्या आप अभी भी 1000 center seal pouches की बात कर रहे हैं?",
     "क्या आप अभी भी एक हज़ार सेंटर सील पाउचेस की बात कर रहे हैं?"),
    (49, "क्या आप free sample kit (बस ₹199 shipping charges) लेना चाहेंगे, ताकि आप quality देख सकें?",
     "क्या आप फ़्री सैंपल किट (बस वन नाइंटी नाइन रुपये शिपिंग चार्जेस) लेना चाहेंगे, ताकि आप क्वालिटी देख सकें?"),
    (98, "समझ गई, 4-5 variants चाहिए।", "समझ गई, चार-पाँच वेरिएंट्स चाहिए।"),
    (98, "अच्छा जी, 8-10 types हैं dry fruits के।", "अच्छा जी, आठ-दस टाइप्स हैं ड्राई फ़्रूट्स के।"),
    (101, "हम 3-layer और 4-layer pouches दोनों बनाते हैं।", "हम तीन लेयर और चार लेयर पाउचेस दोनों बनाते हैं।"),
    (37, "ten gram मसाले के लिए 3-side seal pouch का सही size आमतौर पर 30 से 40 ग्राम का होगा।",
     "टेन ग्राम मसाले के लिए थ्री साइड सील पाउच का सही साइज़ आमतौर पर तीस से चालीस ग्राम का होगा।"),
    (49, "तो आपको 3 से 5 thousand pouches चाहिए।", "तो आपको तीन से पाँच थाउज़ेंड पाउचेस चाहिए।"),
    (2, "spices के लिए center seal या 3-side seal pouch अक्सर best रहते हैं।",
     "स्पाइसेस के लिए सेंटर सील या थ्री साइड सील पाउच अक्सर बेस्ट रहते हैं।"),
    # "inch" is not in the built-in words: it reaches the Hindi voice in English letters (see the lexicon test below)
    (103, "ठीक है, 12 by 8 inch size समझ गई।", "ठीक है, बारह by आठ inch साइज़ समझ गई।"),
]


@pytest.mark.parametrize("call, written, spoken", REAL, ids=[f"call{c}-{i}" for i, (c, _, _) in enumerate(REAL)])
def test_her_real_sentences_are_said_as_a_person_says_them(call, written, spoken):
    assert speakable(written, CFG) == spoken


def test_no_digit_reaches_the_hindi_voice_in_her_real_sentences():
    for _, written, _ in REAL:
        assert not any(ch.isdigit() for ch in speakable(written, CFG)), written


def test_the_team_fixes_a_word_in_settings_without_a_release():
    """Settings -> Pronunciation fixes is the team's lexicon: "inch = इंच" puts the one left-over word right."""
    cfg = {**CFG, "pronunciations": [*CFG["pronunciations"], "inch = इंच", "by = बाय"]}
    assert speakable("ठीक है, 12 by 8 inch size समझ गई।", cfg) == "ठीक है, बारह बाय आठ इंच साइज़ समझ गई।"


ENGLISH = [  # English replies on Hindi calls (calls 15, 21, 23, before the session marked English replies)
    (23, "Got it! I will schedule a call for you tomorrow between 9 to 5. Thank you for your time!"),
    (21, "Okay, just to confirm, you would like the call at 10 AM, right?"),
    (15, "Sure! Your order is confirmed, and our packaging expert will call you tomorrow at 10 am to discuss everything."),
]


@pytest.mark.parametrize("call, written", ENGLISH)
def test_an_english_sentence_on_a_hindi_call_is_half_hindi_with_the_switch_off(call, written, caplog, monkeypatch):
    import logging

    monkeypatch.setattr(sarvam.settings, "speakable_english_v1", False)  # as before 5 Dec
    with caplog.at_level(logging.INFO, logger="sarvam"):
        out = speakable(written, CFG)
    assert any(ch.isdigit() is False and "\u0900" <= ch <= "\u097f" for ch in out)  # today: Hindi words in it
    assert "English sentence on a Hindi call" in caplog.text  # counted in the log (shadow)


@pytest.mark.parametrize("call, written", ENGLISH)
def test_with_the_switch_on_it_is_read_the_english_way(call, written):
    assert sarvam.settings.speakable_english_v1 is True  # on since 5 Dec (the user's decision)
    out = speakable(written, CFG)
    assert out == speakable(written, sarvam.english_text_cfg(CFG))  # exactly as a marked English reply
    assert not any("\u0900" <= ch <= "\u097f" for ch in out)


def test_hindi_sentences_never_count_as_english():
    for _, written, _ in REAL:
        assert not english_sentence(written)
    assert not english_sentence("MOQ 1000 pieces")  # (no Hindi, but no English sentence either)
    assert english_sentence("Thank you for your time")
    assert not english_sentence("Thank you")  # two English words ("Thank you", "Okay sir") are no sentence


def test_long_digit_strings_are_never_read_out():
    """By design (phone numbers, GST, ids). A range written with 8 digits ("1000-1500") is taken for one: no real reply
    has one (audit); the KB writes ranges in words."""
    assert speakable("इसी number पर +91 98765 43210 call करेंगे", CFG) == "इसी नंबर पर कॉल करेंगे"
    assert speakable("1000-1500 pieces चाहिए", CFG) == "पीसेस चाहिए"  # (reported in the audit, not changed)


def test_with_the_fix_on_the_company_name_stays_as_the_hindi_voice_says_it_right():
    """19 Nov: written in English letters, the Hindi voice said "पूच / टॉउच वाले" (the team chose "पाउच वाले")."""
    said = speakable("We don't do logo design at PouchWale, as we focus on packaging.", CFG)
    assert said == "We don't do logo design at पाउच वाले, as we focus on packaging."


def test_a_list_of_pouch_names_is_no_english_sentence():
    assert not english_sentence("quad seal bag, standup pouch, spout pouch")
    assert speakable("quad seal bag, standup pouch, spout pouch", CFG).startswith("क्वाड सील")  # Hindi letters, as before
