"""Phase 3 (14 Dec 2026): four ordinary customer sentences the word rules misread, and lines that must keep their
meaning. None of these lines were in the sets the rules were written from; on the 1,631 customer lines of the 121
stored calls the new rules change no decision (checked when this was written).

(a) "आज call मत कीजिए, कल सुबह कीजिए": a call back tomorrow morning, not Do-Not-Call;
(b) "हाँ, नमकीन और मसाले दोनों मैं रखता हूँ": what they stock, not "I'm putting the phone down";
(c) "Season में बहुत busy रहते हैं, इसलिए जल्दी चाहिए": urgency, not "can't talk now";
(d) her "आपका design कब तक ready हो जाएगा?" answered "कल शाम 5 बजे तक": a design deadline, not an expert call time.
"""
from __future__ import annotations

import pytest

from app.services import endings
from app.services import session as session_mod
from app.services.prompts import TIME_AGREED_NOTE

STILL_NO_CALLS = ["मुझे call मत करो", "अब call मत करना", "आज के बाद call मत करना", "कभी call मत करना",
                  "please don't call me again", "दोबारा call मत करना", "मेरे को phone मत करो, interest नहीं है", "don't call me",
                  "मुझे आगे से call मत करना", "call मत करो यार, मना किया था ना"]
ONLY_NOT_NOW = ["आज call मत कीजिए, कल सुबह कीजिए", "रविवार को call मत करना, सोमवार को करना", "अभी call मत करो, शाम को करना",
                "सुबह call मत किया करो, दोपहर में करना", "don't call now, call me tomorrow", "don't call me on sundays",
                "इस हफ्ते call मत करना, अगले हफ्ते करना", "अभी phone मत करो, मीटिंग में हूँ"]


@pytest.mark.parametrize("line", STILL_NO_CALLS)
def test_a_real_dont_call_me_stays_do_not_call(line):
    assert endings.asked_no_calls(line)


@pytest.mark.parametrize("line", ONLY_NOT_NOW)
def test_dont_call_now_or_on_a_day_is_a_call_back_request(line):
    assert not endings.asked_no_calls(line)
    assert endings.wants_later(line)  # the call may end politely, as for "busy, call later"


@pytest.mark.parametrize("line", ["ठीक है मैं रखता हूँ", "अच्छा जी, अब रखता हूँ", "चलो फिर, मैं रखती हूँ", "ok bye",
                                  "ठीक है जी, फोन रखता हूँ"])
def test_a_real_goodbye_is_still_a_goodbye(line):
    assert endings.says_bye(line) or endings.wants_to_end_call(line)


@pytest.mark.parametrize("line", ["हाँ, नमकीन और मसाले दोनों मैं रखता हूँ", "मैं सिर्फ़ ड्राई फ्रूट्स रखता हूँ",
                                  "जी मैं अचार और पापड़ रखती हूँ"])
def test_what_they_stock_is_no_goodbye(line):
    assert not endings.says_bye(line)
    assert not endings.may_end(line, [{"role": "assistant", "content": "आप कौन से products रखते हैं?"}],
                               asks=False, complains=False, unclear=False, questions_left=True).ok


@pytest.mark.parametrize("line", ["अभी busy हूँ", "मैं थोड़ा busy हूँ, बाद में बात करते हैं", "busy हूँ अभी, meeting में हूँ",
                                  "sorry, I'm busy right now", "मैं driving कर रहा हूँ"])
def test_busy_now_is_still_busy(line):
    assert endings.is_busy(line)


@pytest.mark.parametrize("line", ["Season में बहुत busy रहते हैं, इसलिए जल्दी चाहिए",
                                  "दिवाली में हम बहुत busy होते हैं, तो pouch जल्दी चाहिए",
                                  "हम लोग busy रहते हैं, इसलिए जल्दी बनवाना है",
                                  "festival season में काम ज़्यादा रहता है, जल्दी deliver कर दोगे?"])
def test_a_busy_season_is_urgency_not_busy_now(line):
    assert not endings.is_busy(line)
    assert not endings.wants_later(line)


def test_urgency_is_recognised():
    assert endings.needs_it_quickly("Season में बहुत busy रहते हैं, इसलिए जल्दी चाहिए")
    assert not endings.needs_it_quickly("अभी busy हूँ")


@pytest.mark.parametrize("question, when_to_call", [
    ("मैं आपको कब call करूँ?", True), ("किस time पर call करना ठीक रहेगा?", True), ("आपसे कब बात कर सकती हूँ?", True),
    ("आपका design कब तक ready हो जाएगा?", False), ("आपको pouch कब तक चाहिए?", False), ("order कब तक देना है?", False),
])
def test_her_question_about_calling_is_told_from_one_about_their_order(question, when_to_call):
    assert endings.asks_when_to_call(question) is when_to_call


class _Said:
    _last_agent_text = session_mod.CallSession._last_agent_text

    def __init__(self, *agent):
        self.history = [{"role": "assistant", "content": a} for a in agent]


def _notes(text, *agent):
    return session_mod.CallSession._turn_notes(_Said(*agent), text, None, None, None)


def test_a_design_deadline_is_not_an_expert_call_time():
    assert TIME_AGREED_NOTE not in _notes("कल शाम 5 बजे तक", "अच्छा, आपका design कब तक ready हो जाएगा?")
    assert TIME_AGREED_NOTE in _notes("कल शाम 5 बजे", "जी, आपको कब call करना ठीक रहेगा?")  # the real case still works
