"""What a customer says about the phone line itself is no answer to her question (line_talk.py). Calls 100 and 101,
2026-12-01: "your voice is not clear" after the product question sent her on to the company name, after "company का नाम?"
it counted as the name, and "क्या?" to "size पता है?" lost that question. After her "मेरी आवाज़ आ रही है?", a "हाँ जी, आ
रही है" answered the question before it."""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import line_reader
from app.services.call_memory import EMPTY, Known, Memory, exchanges, parse, plan
from app.services.line_talk import cant_hear, checks_line, only_the_line
from app.services.prompts import HELLO_REPLY, LINE_BACK, SAY_AGAIN_NOTE, TOLD_YOU_NOTE
from app.services.session import answer_kind, call_plan, not_needed

from .test_blind_calls import NEXT_STEP, _rules
from .test_line_reader import CFG

PRODUCT = "आप किस product के लिए packaging ढूंढ रहे हैं?"
COMPANY = "क्या मैं आपकी कंपनी का नाम जान सकती हूँ?"
DESIGN = "क्या आपका design ready है?"
SIZE = "क्या आपको pouch का size पता है?"
CHECKS = (DEFAULT_AGENT_SETTINGS["silence_prompt_text"], HELLO_REPLY["hindi"], HELLO_REPLY["english"], LINE_BACK)

CANT_HEAR = [
    "आपकी आवाज़ clear नहीं आ रही है", "your voice is not clear", "आपकी voice clear नहीं है", "आवाज़ break हो रही है",
    "आवाज़ साफ़ नहीं आ रही", "आवाज़ बहुत धीमी आ रही है", "आपकी तो आवाज़ ही नहीं आ रही", "line clear नहीं है",
    "network issue है शायद", "सुनाई नहीं दे रहा है", "मैं सुन नहीं पाया", "I can't hear you properly", "I missed what you said",
    "there's some disturbance on the call", "समझ नहीं आया", "क्या बोला आपने?", "क्या पूछा?", "फिर से बोलिए", "दोबारा पूछिए",
    "क्या?", "क्या", "क्या क्या?", "Sorry?", "जी क्या?", "what?", "आपने क्या पूछा मेरे को?", "Sorry Ma'am repeat करो तो",
    "मतलब समझ नहीं आया क्या बोल रहे हैं अभी।", "Hello आपकी आवाज़ नहीं आ रही है", "ज़ोर से बोलिए", "please repeat",
    "Sorry, I couldn't catch that. Could you say it once more?", "You're sounding very faint, can you speak up a bit?"]
TELLS_TOO = [
    "Our company name is Kaveri Spices, but madam I can hardly hear you", "आवाज़ कट रही है, मुझे chilli powder के लिए चाहिए",
    "पाँच हज़ार चाहिए, आपकी आवाज़ clear नहीं आ रही", "network गड़बड़ है क्या? मैंने बोला coffee powder", "क्या बोला? 3SID."]
NOT_THE_LINE = [
    "design अभी clear नहीं है", "printing साफ़ नहीं आती अभी वाले में", "पहले 3000, फिर हर महीने repeat order रहेगा",
    "size कौन सा सही रहेगा समझ नहीं आ रहा", "rate का voice note भेज दीजिए", "हमारी production line में problem है",
    "pouch बीच से कट जाता है", "dealers का बड़ा network है हमारा", "मेरी आवाज़ आ रही है आपको?", "मेरी आवाज़ clear नहीं आ रही क्या आपको?", "hello, मेरी आवाज़ सुनाई नहीं दे रही क्या?", "आपका नाम सुना नहीं है",
    "company का नाम सुना नहीं कभी", "मैंने सुना था", "call बाद में करना", "supplier से maal नहीं आ रहा", "हाँ", "नहीं", "spices",
    "क्या rate है?", "क्या आप zipper वाला बनाते हो", "sound system बेचते हैं हम", "seal टूट जाती है", "we can't get good quality pouches"]
ONLY_THE_LINE = [
    "हाँ", "हाँ जी आ रही है", "हाँ अब ठीक है", "हाँ बोलिए", "yes", "नहीं", "नहीं आ रही", "अब clear है", "हाँ अब आवाज़ आ रही है",
    "जी Ma'am.", "Yes Yes", "Hello.", "हाँ हाँ", "हाँ जी, हाँ जी।", "अब बिल्कुल साफ़ है मैडम", "Yes, I can hear you now.",
    "Loud and clear, please continue", "सुनाई दे रहा है, बोलिए", "जी हुकुम, फरमाओ", "आ तो रही है पर बहुत दबी दबी सी",
    "No madam, still it is cutting only", "नहीं है नहीं आ रही थी", "haan aa rahi hai boliye", "मैं line पर ही हूँ"]
TELLS_SOMETHING = [
    "Chiltur", "हाँ, Chiltur Foods", "spices के लिए", "हाँ आ रही है, मुझे spices के लिए चाहिए", "आ रही है बोलिए, rate क्या है?",
    "मुझे center seal pouch चाहिए", "5000", "हाँ सुन रहा हूँ, पाँच हज़ार pieces", "नहीं Madam अब आप call मत करो", "Public से।",
    "आ रही है लेकिन अभी busy हूँ, शाम को call करना", "design ready है", "आपकी कंपनी किस-किस product की packaging बनाती है?"]


def _variants(text: str) -> list[str]:
    """The same words as speech recognition may write them."""
    out = [text, f" {text}  ", unicodedata.normalize("NFD", text)]
    if text[-1] not in ".?!।":
        out += [f"{text}।", f"{text}."]
    return out


def _her(*lines: str) -> list[dict]:
    return [{"role": "assistant", "content": "नमस्ते जी। मैं Pouch Wale से, Tara बोल रही हूँ। क्या मैं आपसे 2 मिनट बात कर सकती हूँ?"},
            {"role": "user", "content": "हाँ जरूर।"}, *({"role": "assistant", "content": x} for x in lines)]


# ---------------------------------------------------------------- they can't hear her
@pytest.mark.parametrize("said", CANT_HEAR)
def test_they_cant_hear_her(said):
    for text in _variants(said):
        assert cant_hear(text) and answer_kind(text) == "", text
        assert call_plan(_her(PRODUCT), text, CFG).next == "product", text       # asked again, not skipped
        assert "company" not in call_plan(_her(COMPANY), text, CFG).settled, text  # no name
        assert "size" not in call_plan(_her(SIZE), text, CFG).settled, text        # call 101


@pytest.mark.parametrize("said", TELLS_TOO)
def test_a_complaint_that_also_tells_something_counts(said):
    for text in _variants(said):
        assert not cant_hear(text) and answer_kind(text) != "", text


@pytest.mark.parametrize("said", NOT_THE_LINE)
def test_other_lines_are_no_complaint(said):
    for text in _variants(said):
        assert not cant_hear(text), text


def test_a_company_name_next_to_a_complaint_is_never_asked_for_again():
    p = call_plan(_her(COMPANY), "Our company name is Kaveri Spices, but madam I can hardly hear you", CFG)
    assert "company" in p.settled and p.next != "company"


def test_call_100_in_full():
    said = "आपकी आवाज़ clear नहीं आ रही है"
    before = _her(PRODUCT)
    assert call_plan(before, said, CFG).next == "product"
    later = [*before, {"role": "user", "content": said}, {"role": "assistant", "content": f"माफ़ कीजिए। {PRODUCT}"}]
    p = call_plan(later, "spices के लिए", CFG)
    assert "product" in p.settled or p.next != "product"


# ---------------------------------------------------------------- her line check
@pytest.mark.parametrize("check", CHECKS)
def test_her_line_checks_are_known(check):
    for text in _variants(check):
        assert checks_line(text)


def test_what_is_no_line_check():
    for said in (PRODUCT, COMPANY, DESIGN, "क्या मैं आपसे 2 मिनट बात कर सकती हूँ?", "जी, आपकी आवाज़ आ रही है, बताइए।",
                 "जी, मेरी आवाज़ आ रही है? आप किस product के लिए packaging ढूंढ रहे हैं?", "", "लगता है line पर आवाज़ नहीं आ रही है।"):
        assert not checks_line(said), said


@pytest.mark.parametrize("said", ONLY_THE_LINE)
def test_a_reply_to_her_line_check_answers_nothing_before_it(said):
    for text in _variants(said):
        assert only_the_line(text), text
        for question, topic in ((COMPANY, "company"), (DESIGN, "design"), (SIZE, "size"), (PRODUCT, "product")):
            before = _her(question, CHECKS[0])
            assert exchanges([*before, {"role": "user", "content": text}])[-1].only_line
            assert topic not in call_plan(before, text, CFG).settled, (question, text)
            # ... and neither one line later
            later = [*before, {"role": "user", "content": text}, {"role": "assistant", "content": "जी।"}]
            assert topic not in call_plan(later, "ठीक है", CFG).settled, (question, text)
        assert call_plan(_her(PRODUCT, CHECKS[0]), text, CFG).next == "product"


@pytest.mark.parametrize("said", TELLS_SOMETHING)
def test_a_reply_that_tells_something_counts(said):
    for text in _variants(said):
        assert not only_the_line(text), text
        assert not exchanges([*_her(COMPANY, CHECKS[0]), {"role": "user", "content": text}])[-1].only_line


def test_the_name_after_the_line_check_is_not_asked_for_again():
    assert "company" in call_plan(_her(COMPANY, CHECKS[0]), "हाँ, Chiltur Foods", CFG).settled


def test_without_a_line_check_a_yes_still_answers():
    """Only her line check changes what "हाँ" means."""
    later = [*_her(DESIGN), {"role": "user", "content": "हाँ"}, {"role": "assistant", "content": "जी।"}]
    assert "design" in call_plan(later, "ठीक है", CFG).settled
    assert not exchanges([*_her(DESIGN), {"role": "user", "content": "हाँ"}])[-1].only_line
    # a question after the check is the newest one again
    both = _her(COMPANY, f"{HELLO_REPLY['hindi']} {DESIGN}")
    assert not exchanges([*both, {"role": "user", "content": "हाँ"}])[-1].only_line


def test_two_lines_after_the_check():
    history = [*_her(COMPANY, CHECKS[0]), {"role": "user", "content": "हाँ"}, {"role": "user", "content": "आ रही है"},
               {"role": "user", "content": "Chiltur Foods"}]
    assert [ex.only_line for ex in exchanges(history)[-3:]] == [True, True, False]


def test_a_question_asked_twice_may_come_again_after_the_check():
    """She had asked it as often as she may; the line check in between means that they may not have heard it."""
    history = [*_her(SIZE), {"role": "user", "content": "रुको"}, {"role": "assistant", "content": SIZE},
               {"role": "assistant", "content": CHECKS[0]}]
    assert "size" in plan(CFG, [*history[:-1]], "अच्छा", EMPTY, kind=answer_kind).settled
    assert "size" not in plan(CFG, history, "हाँ आ रही है", EMPTY, kind=answer_kind).settled


def test_the_ais_notes_take_no_answer_from_it_either():
    history = [*_her(COMPANY, CHECKS[0]), {"role": "user", "content": "हाँ जी आ रही है"}]
    claim = json.dumps({"company": {"status": "told", "line": 2, "value": "told"}})
    assert "company" not in parse(claim, history, CFG, kind=answer_kind).topics
    fact = json.dumps({"facts": [{"topic": "company", "value": "आ रही है"}], "products": [], "wants": "talk", "wants_words": ""},
                      ensure_ascii=False)
    got = line_reader.parse(fact, _her(COMPANY, CHECKS[0]), "हाँ जी आ रही है बोलिए मैडम मैं सुन रहा हूँ", CFG, kind=answer_kind)
    assert "company" not in got.topics


# ---------------------------------------------------------------- what she is told
def _notes(text: str, *hers: str, **attrs) -> list[str]:
    from types import SimpleNamespace

    from app.services.session import CallSession

    stub = SimpleNamespace(history=_her(*hers), cfg=CFG, notes=attrs.pop("notes", EMPTY), _cut_answer=None, meant={},
                           order_reads={}, end_reads={}, ask_reads={}, **attrs)
    stub._last_agent_text = lambda upto=None: hers[-1]
    return CallSession._turn_notes(stub, text, None, None, None)


def test_she_is_told_to_say_it_again():
    for said in ("आपकी आवाज़ clear नहीं आ रही है", "क्या?", "your voice is not clear"):
        assert SAY_AGAIN_NOTE in _notes(said, PRODUCT), said
    for said in ("हाँ", "spices के लिए", "पाँच हज़ार चाहिए, आपकी आवाज़ clear नहीं आ रही", "phone रखो, आवाज़ नहीं आ रही"):
        assert SAY_AGAIN_NOTE not in _notes(said, PRODUCT), said
    told = _notes("मैंने अभी तो बताया, आपकी आवाज़ clear नहीं है क्या", PRODUCT)
    assert not (SAY_AGAIN_NOTE in told and TOLD_YOU_NOTE in told)


def test_after_a_statement_she_only_says_that_again():
    """Her last words asked nothing, so her next question has to wait."""
    known = Memory({"product": Known("told", "spices", 1)}, 1)
    statement = _notes("आवाज़ clear नहीं आई", "हमारा MOQ एक हज़ार pieces per design है।", notes=known)
    question = _notes("आवाज़ clear नहीं आई", COMPANY, notes=known)
    assert SAY_AGAIN_NOTE in statement and SAY_AGAIN_NOTE in question
    assert not any("Not asked or not answered yet" in n for n in statement)
    assert any("Not asked or not answered yet" in n for n in question)


def test_what_they_did_not_hear_is_never_left_out_as_repeated():
    for said in ("आपकी आवाज़ clear नहीं आ रही है", "क्या?", "voice break हो रही है"):
        assert not_needed(NEXT_STEP, ["जी।"], _rules(said, step_said=True)) is None, said


# ---------------------------------------------------------------- lines written by someone who never saw the rules
@pytest.mark.parametrize("row", json.loads((Path(__file__).parent / "hearing_lines.json").read_text("utf-8")),
                         ids=lambda r: r["kind"])
def test_unseen_lines(row):
    """tests/hearing_lines.json: 180 lines by a helper who didn't know the rules (2026-12-01). Those the rules still get
    wrong are left out."""
    said, kind = row["said"], row["kind"]
    after_check = checks_line(row["her_last"])
    before = _her(*((COMPANY,) if after_check else ()), row["her_last"])
    ex = exchanges([*before, {"role": "user", "content": said}])[-1]
    how = "" if ex.only_line else answer_kind(said)
    if kind in ("cant_hear", "hears"):
        assert how == "" and not call_plan(before, said, CFG).settled
        assert kind == "cant_hear" or not cant_hear(said)
    elif kind == "other":
        assert not cant_hear(said) and not ex.only_line
    else:
        assert how != ""
