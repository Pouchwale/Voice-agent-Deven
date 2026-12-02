"""The customer decides when a call ends (services/endings.py).

Call 99 (2026-11-30): "Ma'am कितनी बार बताऊँ मुझे 2000 piece की quantity चाहिए।" got "disturb करने के लिए sorry ..." and a hang-up.
Of the 35 calls Heer had ended herself, about half had no customer who wanted to stop. The lines below are from them."""
from __future__ import annotations

import asyncio
import time

import pytest

from app.services import session as session_mod
from app.services import end_reader
from app.services.endings import (_asks_when, asked_no_calls, asks_anything_else, is_busy, is_goodbye, left_open, may_end, maybe_no,
                                  no_thats_all, not_now, nothing_more, only_a_time, only_thanks, put_off, says_bye,
                                  turns_us_down, wants_later,
                                  wants_to_end_call, will_contact_us, wrong_number)
from app.services.prompts import JUST_OK_NOTE, detect_mood, says_already_told, static_system_prompt
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services.session import CallSession, asks_for_info

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM
from .test_humanize_live import _agent_lines, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)


GOODBYE = "जी, आपका time देने के लिए thank you! Pouch Wale को ज़रूर याद कीजिए।"


def _h(text: str) -> dict:
    return {"role": "assistant", "content": text}


def _c(text: str) -> dict:
    return {"role": "user", "content": text}


class _Said:
    """What this turn's notes need of a live session."""
    _cut_answer = None
    _last_agent_text = CallSession._last_agent_text

    def __init__(self, cfg, history):
        self.cfg, self.history = cfg, history


def _notes(cfg: dict, history: list[dict], text: str) -> list[str]:
    return CallSession._turn_notes(_Said(cfg, history), text, None, None, None)


# ---------------------------------------------------------------- the words
@pytest.mark.parametrize("said, stop", [
    ("ठीक है तो फिर रखो रखो phone रखो", True), ("Please phone रख दीजिए।", True), ("call cut कर दो", True),
    ("call disconnect कर दीजिए", True), ("फोन रखता हूँ", True), ("अब रखो phone", True), ("please hang up", True), ("end this call", True),
    # the line dropped, or they want her to stay: each of these used to get a goodbye
    ("हाँ जी, अभी call cut हो गया था, मुझे 2000 pouch चाहिए", False), ("आपका phone बंद आ रहा था", False),
    ("phone रखने से पहले rate बता दो", False), ("please don't hang up, one minute", False), ("आपने call काट दिया था", False),
    ("why did you cut the call", False), ("phone मत रखना", False), ("call मत काटना", False), ("500 pieces रख दो", False),
    ("When you have finished recording you may hang up.", False), ("phone पर बता दो", False),
])
def test_asking_to_hang_up(said, stop):
    assert wants_to_end_call(said) is stop


@pytest.mark.parametrize("said, no_calls", [
    ("अरे मत call करना आप।", True), ("मुझे दोबारा call मत करना", True), ("call नहीं करना मुझे", True), ("call back मत करना", True),
    ("Please don't call me again", True), ("no more calls please", True),
    # they want her to stay, complain about a missing call back, or want the answer now (call 45)
    ("एक minute, phone मत रखना", False), ("call मत काटना", False), ("कल आपका call back नहीं आया", False),
    ("मैडम call back नहीं आप इसी call पे बता दीजिए ना मुझे।", False), ("I got no call back yet", False),
    ("please don't cut the call", False), ("आपने call नहीं किया", False),
])
def test_dont_call_me(said, no_calls):
    assert asked_no_calls(said) is no_calls


@pytest.mark.parametrize("said, refuses", [
    ("interested नहीं हूँ", True), ("हमें ज़रूरत नहीं है", True), ("अभी packaging की ज़रूरत नहीं है", True), ("Hello जाने दे।", True),
    ("नहीं, रहने दो", True), ("मुझे कुछ नहीं चाहिए", True), ("हमें pouch नहीं चाहिए", True), ("we don't need it", True),
    # a detail they turn down, not us
    ("center seal नहीं चाहिए", False), ("sample kit रहने दो", False), ("design की ज़रूरत नहीं है", False),
    ("नहीं चाहिए Madam नहीं चाहिए।", False), ("foil नहीं चाहिए मुझे", False), ("zipper की ज़रूरत नहीं है", False),
    ("मुझे 3 side seal pouch नहीं चाहिए, coffee beans के pouches चाहिए मुझे।", False), ("नहीं नहीं अभी तो मैं सोच रहा हूँ।", False),
    ("1,00,000 pieces की मुझे ज़रूरत है।", False),
])
def test_turning_the_whole_thing_down(said, refuses):
    assert turns_us_down(said) is refuses


@pytest.mark.parametrize("said, busy", [
    ("बाद में बात करिएगा मैं अभी busy हूं।", True), ("अभी meeting में हूँ", True), ("call me later", True), ("अभी बात नहीं हो पाएगी", True),
    ("time नहीं है मेरे पास", True), ("अभी नहीं, बाद में", True),
    ("sample kit वो बाद में decide करते हैं।", False), ("बाद में decide करूँगा कि कहाँ से लेना", False),
    ("quickly मुझे बता सकते हैं", False), ("कल एक बजे meeting रखो", False), ("printing में कितना time लगता है", False),
])
def test_being_busy(said, busy):
    assert is_busy(said) is busy
    assert (detect_mood(said) == "busy") is busy


def test_small_endings():
    assert says_bye("ok bye") and says_bye("अच्छा रखता हूँ") and says_bye("चलो ठीक है, नमस्ते")
    assert not says_bye("बायोडिग्रेडेबल pouch चाहिए") and not says_bye("नमस्ते, मुझे pouch चाहिए")
    assert only_thanks("Okay thank you") and only_thanks("नहीं नहीं thank you।")
    assert not only_thanks("अच्छा जी, धन्यवाद। हम brands के लिए custom fitted pouches बना रहे हैं।")  # call 26 went on
    assert will_contact_us("हम second time आपको contact करेंगे।") and will_contact_us("मैं आपको बाद में बताता हूँ")
    assert will_contact_us("आ ठीक है मैं देखता हूँ चलो ना") and will_contact_us("I'll let you know")
    assert not will_contact_us("अच्छा तो ठीक है चलो हम") and not will_contact_us("हम namkeen बनाते हैं")
    assert wrong_number("मैंने कोई call नहीं किया, wrong number है।") and not wrong_number("कोई बात नहीं")
    assert asks_anything_else("हमारी team details भेज देगी। कोई और पूछना है?") and asks_anything_else("और कुछ बताऊँ आपको?")
    assert not asks_anything_else("कोई और type देखना है तो standup अच्छा है। कितने pieces चाहिए?")
    assert nothing_more("hmm No.") and nothing_more("नहीं नहीं ठीक है मैम।") and nothing_more("No, thank you.")
    assert not nothing_more("नहीं, rate क्या है?") and not nothing_more("हाँ")


@pytest.mark.parametrize("sentence, goodbye", [
    ("Pouch Wale को ज़रूर याद कीजिए।", True), ("माफ़ कीजिए, disturb करने के लिए sorry।", True), ("आपका time देने के लिए thank you!", True),
    ("जब आप free हों, तो बात कर लेंगे।", True), ("Have a great day!", True), ("आपका दिन अच्छा रहे।", True),
    ("Whenever you need packaging, feel free to reach out to Pouch Wale.", True), ("Call करने के लिए thank you जी!", True),
    ("जी, thank you!", False), ("माफ़ कीजिए जी, 2000 pieces समझ गई।", False), ("हमारे expert आपको call करेंगे।", False),
    ("माफ़ कीजिए, आवाज़ साफ़ नहीं आई, एक बार फिर बोलेंगे?", False), ("आपको packaging कब तक चाहिए?", False),
])
def test_her_goodbye_sentences(sentence, goodbye):
    assert is_goodbye(sentence) is goodbye


def test_the_first_inbound_reply_may_thank_them_for_calling():
    assert not is_goodbye("जी, call करने के लिए thank you!", first_reply=True)
    assert is_goodbye("आपका time देने के लिए thank you!", first_reply=True)


# ---------------------------------------------------------------- the decision
def _ends(said: str, last: str = "", *, before: list[str] = (), left: bool = False) -> bool:
    history = []
    for line in before:
        history += [{"role": "user", "content": line}, {"role": "assistant", "content": "जी।"}]
    if last:
        history.append({"role": "assistant", "content": last})
    return may_end(said, history, asks=asks_for_info(said), complains=says_already_told(said), unclear=False,
                   questions_left=left).ok


@pytest.mark.parametrize("call, said, last", [
    (99, "Ma'am कितनी बार बताऊँ मुझे 2000 piece की quantity चाहिए।", "अच्छा जी, आपकी quantity कितनी होगी?"),
    (63, "2 મિનિટ", "हमारी team detail में बात करेगी। कुछ और पूछना है?"),
    (69, "अच्छा बढ़िया बढ़िया", "हमारी company गुजरात में है।"),
    (77, "हां yes yes.", "WhatsApp इसी number पर ठीक रहेगा?"),
    (44, "जी जी confirm।", "क्या आप confirm कर सकते हैं कि आपको sample kit चाहिए?"),
    (7, "इसी के लिए नहीं जुड़ रहा", "क्या आप किस product के लिए packaging ढूँढ रहे हैं?"),
    (24, "Hello आप शीट वेट करोगे बाद में बाद में आप 2 मिनट रुक सकते हो", "बस दो minute लूँगी, अभी बात कर सकते हैं?"),
    (67, "Thank you भाई जबाब।", "आपकी quantity लगभग कितनी होगी?"),        # "thank you" is no answer to her question
    (81, "OK.", "क्या दोपहर पाँच बजे ठीक रहेगा?"),
    (19, "Yes", "क्या यह number सही है?"),
    (0, "center seal नहीं चाहिए", "center seal pouch ठीक रहेगा?"),
    (0, "thank you, और rate क्या है?", "MOQ एक हज़ार है।"),
    (0, "हाँ", "और कुछ जानना है आपको?"),
    (0, "ठीक है", "जी, size हमारी team final कर देगी।"),
])
def test_the_call_goes_on(call, said, last):
    assert not _ends(said, last)


@pytest.mark.parametrize("call, said, last", [
    (80, "Please phone रख दीजिए।", "समय बताइए।"), (33, "Hello जाने दे।", ""), (74, "नहीं नहीं ठीक है मैम।", "कोई और पूछना है?"),
    (75, "Okay धन्यवाद।", "शाम को पाँच बजे हमारे expert आपको call करेंगे।"), (43, "hmm No.", "Anything else I can help you with?"),
    (62, "आ ठीक है मैं देखता हूँ चलो ना", "sample लेना चाहेंगे?"), (82, "No, thank you.", "Anything else I can help with?"),
    (0, "अरे मत call करना आप।", ""), (0, "wrong number है", ""), (0, "नहीं", "क्या मैं आपसे 2 मिनट बात कर सकती हूँ?"),
])
def test_the_call_may_end(call, said, last):
    assert _ends(said, last)


def test_busy_ends_once_the_call_back_is_settled():
    assert _ends("अभी busy हूँ, कल करना", "आपका product क्या है?")
    assert _ends("शाम को पाँच बजे", "कोई बात नहीं जी, कब call करूँ?", before=["अभी busy हूँ"])
    assert not _ends("हाँ", "coffee के लिए quad seal pouch अच्छा रहेगा।", before=["थोड़ा busy हूँ पर बताइए"])


@pytest.mark.parametrize("said", [
    "अभी नहीं discuss कर सकते, call करो कल शाम चार तीस को", "shop में भीड़ है अभी", "मेरे पास अभी time नहीं है", "ज़्यादा time नहीं है मेरे पास",
    "हाँ हाँ कल सुबह 10 बजे बात करेंगे", "तो क्या हम कल बात करें", "एक घंटे बाद phone कीजिए", "call back करना कल"])
def test_not_now(said):
    assert wants_later(said)


@pytest.mark.parametrize("said", [
    "shop में भीड़ है, जल्दी बोलो", "हमारे पास time नहीं है, जल्दी चाहिए pouch", "design अभी नहीं हो पाएगा, अगले हफ्ते होगा", "कल तक चाहिए",
    "sample kit बाद में decide करते हैं", "मैडम call back नहीं आप इसी call पे बता दीजिए ना मुझे।", "आपका call कल आया था", "design में time लगता है"])
def test_wants_to_talk_now(said):
    assert not wants_later(said)


def test_a_complaint_is_a_firm_no_to_ending():
    """Call 99: nobody even asks the AI whether "कितनी बार बताऊँ" means goodbye."""
    end = may_end("Ma'am कितनी बार बताऊँ मुझे 2000 piece की quantity चाहिए।", [_h("आपकी quantity कितनी होगी?")],
                  asks=False, complains=True, unclear=False, questions_left=False)
    assert (end.ok, end.why, end.unsure) == (False, "they complained", False)


def test_an_ok_to_the_agreed_call_back_is_the_goodbye():
    """A busy customer who said "कल शाम साढ़े चार बजे call करो" answered every confirmation with "ठीक है", and got one more of
    her questions each time. Their "ठीक है" closes the call; for a customer who only told her when to call it doesn't."""
    asked = [_h("design ready है?"), _c("अभी नहीं discuss कर सकते, कल शाम साढ़े चार बजे call करो"),
             _h("जी, कल शाम साढ़े चार बजे हमारे expert आपको call करेंगे।")]
    end = may_end("हौ, ठीक है", asked, asks=False, complains=False, unclear=False, questions_left=True)
    assert end.ok and end.why == "the call back is settled"
    assert put_off(asked) and not_now(asked, "हौ, ठीक है") and not not_now(asked, "नहीं नहीं, अभी बोल लो")
    ours = [_h("हमारे expert call करेंगे, कब call करना ठीक रहेगा?"), _c("कल 11 बजे call कीजिए"),
            _h("जी, कल ग्यारह बजे हमारे expert आपको call करेंगे।")]
    assert not put_off(ours)
    assert not may_end("ठीक है", ours, asks=False, complains=False, unclear=False, questions_left=True).ok
    anytime = [_h("बात हो सकती है?"), _c("अभी busy हूँ"), _h("कब call करना ठीक रहेगा?"), _c("कभी भी कर लीजिए आप"), _h("जी।")]
    assert put_off(anytime)  # an answer to "when?", even without a time
    on = [_h("बात हो सकती है?"), _c("shop में भीड़ है अभी"), _h("कब call करूँ?"), _c("नहीं नहीं, मुझे 2000 pouch चाहिए"), _h("जी।")]
    assert put_off(on[:2]) and put_off(on[:3])
    assert not put_off(on[:2] + [_h("कोई बात नहीं जी।"), _c("मुझे 2000 pouch चाहिए")])  # they talk about pouches again


def test_the_agreed_time_said_again_is_not_a_new_topic():
    """"नहीं, कल शाम साढ़े चार बजे, ठीक है?" used to count as talking on, and a busy customer got the next question."""
    call = [_h("design ready है?"), _c("अभी बात नहीं कर सकता, कल शाम साढ़े चार बजे फोन call करो।"),
            _h("जी, कल शाम साढ़े चार बजे हमारे expert आपको call करेंगे।"), _c("नहीं, कल शाम साढ़े चार बजे, ठीक है?"),
            _h("जी, कल शाम साढ़े चार बजे call confirm है।")]
    assert put_off(call) and not_now(call, "हौ, ठीक है।")
    assert may_end("हौ, ठीक है।", call, asks=False, complains=False, unclear=False, questions_left=True).ok
    for said in ("कल शाम साढ़े चार बजे call करो।", "हाँ कल 4 बजे", "tomorrow at 11 am", "सोमवार को"):
        assert only_a_time(said), said
    for said in ("ठीक है", "कल मुझे 2000 pouch चाहिए", "चार designs हैं", ""):
        assert not only_a_time(said), said


def test_ok_back_and_forth_ends_when_nothing_is_left():
    """Six times "ठीक है" / "जी, ठीक है।" in a practice call."""
    call = [_h("हमारी team आज call करेगी।"), _c("ठीक है"), _h("जी, ठीक है।")]
    ask = dict(asks=False, complains=False, unclear=False)
    assert may_end("ठीक है", call, **ask, questions_left=False).why == "nothing more"
    assert not may_end("ठीक है", call, **ask, questions_left=True).ok          # she still has questions
    assert not may_end("ठीक है", call[:1], **ask, questions_left=False).ok     # the first "ठीक है" only reacts
    told = [_h("जी।"), _c("अच्छा"), _h("MOQ एक हज़ार pieces है।")]             # ... and so does one after an answer
    assert not may_end("okay", told, **ask, questions_left=False).ok


@pytest.mark.parametrize("said, ends", [
    ("नहीं, अभी बहुत noise है, पर ठीक है, ज्यादा pouch नहीं। बस जल्दी contact करो।", True), ("नहीं, अभी इतना ही", True),
    ("No, that's all for now", True), ("बस इतना ही जी", True),
    ("नहीं नहीं कुछ नहीं continue", False),  # call 37: go on
    ("नहीं, अभी इतना ही. pouch तो चाहिए अपने को.", False), ("नहीं, एक और सवाल है", False), ("बस एक बात पूछनी थी", False),
    ("बस एक design है", False), ("हाँ बस एक बात और", False),
    ("नहीं, बस pouch चाहिए। अभी कोई और सवाल नहीं।", True), ("no more questions", True), ("एक सवाल है", False)])
def test_a_no_to_anything_else_in_a_longer_line(said, ends):
    assert no_thats_all(said) is ends
    for last in ("हमारी team call करेगी। और कुछ जानना है आपको?", "कोई और बात हो तो बताइए।"):
        assert _ends(said, last) is ends, last
    assert not _ends(said, "आपका design ready है?", before=["coffee के लिए चाहिए"])  # only when she has left it open
    assert left_open("कोई और मदद चाहिए तो बताइए।") and not left_open("जी, बताइए।")


@pytest.mark.parametrize("last, when", [
    ("नमस्ते जी! मैं Pouch Wale से call कर रही हूँ। क्या मैं आपसे 2 मिनट बात कर सकती हूँ?", False),
    ("आपने हमें call किया था, उस वक़्त हम बात नहीं कर पाए। अभी दो minute बात हो सकती है?", False),
    ("जी, packaging कब तक चाहिए आपको?", False), ("आपका design कब तक ready हो जाएगा?", False),
    ("ये decision कब तक हो जाएगा?", False), ("आपको pouches किस time चाहिए?", False),
    ("हमारी team आपको call करेगी। और कुछ जानना है आपको?", False), ("क्या किसी और से भी बात करनी होगी?", False),
    ("जी, कब call करूँ आपको?", True), ("क्या हमारे expert आपको call करें?", True), ("आप कल किस time बात करना चाहेंगे?", True),
    ("कितने बजे ठीक रहेगा?", True), ("What would be a good time for you?", True), ("जी, कल कब ठीक रहेगा।", False),
    ("कब call करूँ? ठीक है, कल सुबह call करेंगे।", False)])
def test_when_to_call_them_is_asked(last, when):
    assert _asks_when(last) is when


def test_call_me_tomorrow_after_the_greeting_means_not_now():
    """It was taken for the answer to "when should we call?": after their "ठीक है" she went on with her questions."""
    hello = _h("नमस्ते Rahul जी! मैं Pouch Wale से Heer बोल रही हूँ। क्या मैं आपसे 2 मिनट बात कर सकती हूँ?")
    call = [hello, _c("कल शाम को call करना"), _h("जी ज़रूर, कल शाम को call करेंगे।")]
    assert put_off(call) and not_now(call, "ठीक है")


@pytest.mark.parametrize("said", ["ठीक है", "Okay.", "okay okay", "ठीक है ना", "अच्छा", "जी ठीक है", "fine"])
def test_an_ok_never_ends_a_call(said):
    """Also after "और कुछ जानना है?" (call 72 went on after "ठीक")."""
    assert not nothing_more(said) and not _ends(said, "हमारी team आज call करेगी। और कुछ जानना है आपको?", left=False)


@pytest.mark.parametrize("said, refuses, read_it", [
    ("मेरे packets मेरे भाई की factory से आते हैं, हमें अलग से pouches की ज़रूरत नहीं है।", True, False), ("नहीं, मुझे रुचि नहीं है", True, False),
    ("हमें बाहर से कोई packaging नहीं चाहिए", True, False), ("नहीं चाहिए Madam नहीं चाहिए।", False, True),
    ("हमें बाहर से लेने की ज़रूरत ही नहीं पड़ती", False, True), ("we don't need that", False, True),
    ("मुझे 10 दिन नहीं चाहिए क्योंकि मेरा launching है", False, False), ("sample kit रहने दो", False, False),
    ("mango shape का रहने दो, standup कर दो", False, False), ("design की ज़रूरत नहीं है", False, False),
    ("मुझे center seal pouch नहीं चाहिए, coffee beans के लिए pouch चाहिए", False, False)])
def test_which_refusals_are_clear_and_which_the_ai_reads(said, refuses, read_it):
    assert turns_us_down(said) is refuses and maybe_no(said) is read_it


@pytest.mark.parametrize("answer, notes_say_goodbye", [(True, True), (False, False)])
def test_an_unclear_refusal_is_read_by_the_ai_before_she_answers(monkeypatch, answer, notes_say_goodbye):
    asked = []

    async def ask(history, text):
        asked.append(text)
        return answer

    async def scenario():
        llm = ScriptedLLM(["जी, ठीक है।"] * 4)
        s, t = await _session("+919480773901" if answer else "+919480773902", llm, monkeypatch)
        monkeypatch.setattr(end_reader, "ask", ask)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].on_event("final", {"text": "नहीं चाहिए Madam नहीं चाहिए।"})
        await _wait(lambda: len(llm.calls) == 1)
        run.cancel()
        return llm

    notes = " ".join(str(m["content"]) for m in asyncio.run(scenario()).calls[0] if m["role"] == "system")
    assert asked == ["नहीं चाहिए Madam नहीं चाहिए।"] and ("They are closing the conversation" in notes) is notes_say_goodbye


def test_the_second_opinion_is_asked_only_when_nothing_says_either_way(monkeypatch):
    asked = []

    async def ask(history, text):
        asked.append(text)
        return True

    monkeypatch.setattr(end_reader, "ask", ask)
    s, said = _talk(monkeypatch, "+919480773903", [f"{GOODBYE} [END_CALL]"], ["हमारा तो सब वहीं से बन जाता है"], wait_end=True)
    assert asked == ["हमारा तो सब वहीं से बन जाता है"] and said[-1] == GOODBYE and not s.guard_events
    asked.clear()
    s, said = _talk(monkeypatch, "+919480773904", [f"{GOODBYE} [END_CALL]"], ["आपका MOQ कितना है?"])
    assert not asked and not s.ending and "thank you" not in said[-1]  # they asked something: no need to ask anyone


def test_the_real_second_opinion(monkeypatch, real_end_ask):
    from types import SimpleNamespace

    from app.services import llm as llm_mod

    def client(content):
        async def create(**kwargs):
            if isinstance(content, Exception):
                raise content
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
        return lambda: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    for content, want in (('{"wants_to_end": "yes"}', True), ('{"wants_to_end": "no"}', False), ("oops", False),
                          ('{"wants_to_end": "maybe"}', False), (RuntimeError("down"), False)):
        monkeypatch.setattr(llm_mod, "client", client(content))
        assert asyncio.run(real_end_ask([_h("बताइए?")], "हमारा तो भाई ही बना देता है")) is want, content
    rq = end_reader.build_request([_h(f"line {i}") for i in range(30)], "बस")
    assert rq["messages"][1]["content"].count("\n") == end_reader.MAX_MESSAGES and "(the LAST line): बस" in rq["messages"][1]["content"]


def test_when_everything_is_settled_an_ok_gets_a_short_reply():
    """Without it she read out the next step and what she had noted after every "ठीक है"."""
    cfg = {**DEFAULT_AGENT_SETTINGS, "qualification_questions": ["आपका product क्या है?"]}
    call = [_h("आपका product क्या है?"), _c("coffee"), _h("हमारी team आज आपको call करेगी। और कुछ जानना है आपको?")]
    assert JUST_OK_NOTE in _notes(cfg, call, "ठीक है")
    assert JUST_OK_NOTE not in _notes(cfg, call, "ठीक है, sample kit में क्या आता है?")
    assert JUST_OK_NOTE not in _notes(cfg, [*call[:2], _h("जी।")], "ठीक है")  # the next step comes first
    assert JUST_OK_NOTE not in _notes(dict(DEFAULT_AGENT_SETTINGS), call, "ठीक है")  # she still has questions


def test_a_busy_customer_gets_none_of_her_questions(monkeypatch):
    s, said = _talk(monkeypatch, "+919480773905", ["जी, कोई बात नहीं। आपको कितने pieces चाहिए?"], ["अभी busy हूँ, बाद में बात करते हैं"])
    assert said[-1] == "जी, कोई बात नहीं।" and [e["kind"] for e in s.guard_events] == ["busy_question"]
    s, said = _talk(monkeypatch, "+919480773906", ["आपको कितने pieces चाहिए?"], ["अभी busy हूँ, बाद में बात करते हैं"])
    assert said[-1] == "जी, ठीक है।"  # never silence, and not "could you say that again?"
    s, said = _talk(monkeypatch, "+919480773907", ["जी, कोई बात नहीं। कब call करना ठीक रहेगा?"], ["अभी busy हूँ"])
    assert said[-1].endswith("कब call करना ठीक रहेगा?") and not s.guard_events


def test_the_busy_mood_ends_when_they_talk_on():
    class Busy:
        cfg, mood, _short_answers = {"mood_matching": True}, "busy", 0
        last = "कोई बात नहीं जी, कब call करूँ?"

        def _last_agent_text(self, upto=None):
            return self.last

    s = Busy()
    for said, mood in (("ठीक है", "busy"), ("कल शाम को", "busy"), ("नहीं नहीं, अभी बोल लो", None), ("MOQ कितना है?", None)):
        assert CallSession._next_mood(s, said)[0] == mood, said
    s.last = "जी, हम custom pouch बनाते हैं।"
    assert CallSession._next_mood(s, "मुझे 2000 pouch चाहिए")[0] is None and CallSession._next_mood(s, "हाँ ठीक है")[0] == "busy"


def test_an_english_first_reply_may_thank_them_for_calling():
    assert not is_goodbye("Hello Meera ji, thanks for calling!", first_reply=True) and is_goodbye("Thanks for calling!")
    assert is_goodbye("Thank you for your time.", first_reply=True)


def test_a_plain_no_after_a_quiet_moment_leaves_her_questions():
    """"और कुछ जानना है आपको?" after a silence, "नहीं": they have no question, she still has some."""
    assert not _ends("नहीं", "और कुछ जानना है आपको?", left=True)
    assert _ends("नहीं", "और कुछ जानना है आपको?", left=False)
    assert _ends("बस, thank you", "और कुछ जानना है आपको?", left=True)


def test_dont_call_me_with_a_question_is_answered_first():
    assert not _ends("call मत करना, वैसे MOQ कितना है?")
    assert _ends("call मत करना")


def test_the_prompt_says_who_ends_the_call():
    for direction in ("outbound", "inbound"):
        ending = static_system_prompt(dict(DEFAULT_AGENT_SETTINGS), direction, None).split("# Ending the call")[1]
        assert "Say goodbye ONLY when THEY want to stop" in ending and "qualification done" not in ending
        assert "carry on" not in ending  # it made her add a question to plain answers
        assert "[END_CALL]" in ending and "याद कीजिए" in ending


# ---------------------------------------------------------------- on a live call
def _talk(monkeypatch, phone: str, replies: list[str], lines: list[str], *, wait_end: bool = False, **cfg):
    """The customer says `lines`, the model writes `replies`. Returns the session and what she really said."""
    async def scenario():
        llm = ScriptedLLM(replies)
        s, t = await _session(phone, llm, monkeypatch, **cfg)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        for i, said in enumerate(lines, 1):
            await stt.say(said)
            await _wait(lambda: len(llm.calls) >= i and (s.ending or s.state == "listening"))
        if wait_end:
            await _wait(lambda: s.ending)
        await asyncio.sleep(0.1)
        run.cancel()
        return s, t

    s, t = asyncio.run(scenario())
    return s, _agent_lines(t)[1:]


def test_a_goodbye_nobody_asked_for_is_never_spoken(monkeypatch):
    s, said = _talk(monkeypatch, "+919480107001",
                    ["अच्छा जी, coffee के लिए quad seal bag अच्छा रहेगा।",
                     "माफ़ कीजिए, disturb करने के लिए sorry। जब आप free हों, तो बात कर लेंगे। Pouch Wale को ज़रूर याद कीजिए। [END_CALL]"],
                    ["coffee beans के लिए चाहिए।", "Ma'am कितनी बार बताऊँ मुझे 2000 piece की quantity चाहिए।"])
    assert not s.ending and s.kept_going == 1
    heard = " ".join(FakeTTSStream.sentences)
    assert said[-1].startswith("माफ़ कीजिए, ")  # the apology stays: they had told her
    assert "disturb" not in heard and "याद कीजिए" not in heard and "बात कर लेंगे" not in heard
    assert said[-1].endswith("?") and "quantity" not in said[-1]  # she carries on with the next open question
    assert {e["kind"] for e in s.guard_events} == {"early_goodbye"}


def test_the_rest_of_the_reply_is_kept_and_she_asks_whether_there_is_more(monkeypatch):
    s, said = _talk(monkeypatch, "+919480107002",
                    ["हमारी team आपको call करेगी। आपका time देने के लिए thank you! Pouch Wale को ज़रूर याद कीजिए। [END_CALL]"],
                    ["हाँ yes yes."], qualification_questions=[])
    assert not s.ending and said == ["हमारी team आपको call करेगी। और कुछ जानना है आपको?"]


def test_a_question_never_comes_with_a_hang_up(monkeypatch):
    """Call 12: "और कुछ जानना हो तो बताइए?" and the line was dead."""
    s, said = _talk(monkeypatch, "+919480107003",
                    ["जी, और कुछ जानना है आपको? आपका दिन अच्छा रहे! [END_CALL]"], ["ठीक है, thank you"])
    assert not s.ending and said == ["जी, और कुछ जानना है आपको?"]


def test_not_even_their_bye_comes_with_a_hang_up_after_her_question(monkeypatch):
    """She asked: they get to answer."""
    s, said = _talk(monkeypatch, "+919480107013",
                    ["जी, ठीक है।", "जी, और कुछ जानना है आपको? आपका दिन अच्छा रहे! [END_CALL]"],
                    ["coffee के लिए चाहिए।", "ठीक है bye"])
    assert not s.ending and said[-1] == "जी, और कुछ जानना है आपको?" and s.kept_going == 1


def test_a_customer_who_wants_to_stop_gets_the_goodbye_and_the_call_ends(monkeypatch):
    goodbye = "जी, आपका time देने के लिए thank you! Pouch Wale को ज़रूर याद कीजिए।"
    s, said = _talk(monkeypatch, "+919480107004", [goodbye + " [END_CALL]"], ["ठीक है bye"], wait_end=True)
    assert s.end_reason == "agent_ended" and said[-1] == goodbye and not s.guard_events and not s.kept_going


def test_english_calls_carry_on_in_english(monkeypatch):
    s, said = _talk(monkeypatch, "+919480107005",
                    ["Sure, our MOQ is one thousand pieces per design.",
                     "Thank you for your time! Have a great day! [END_CALL]"],
                    ["Can you speak in English please?", "Okay sounds good to me."], qualification_questions=[])
    assert not s.ending and said[-1] == "Is there anything else you'd like to know?"


def test_speaking_during_the_silence_goodbye_keeps_the_call(monkeypatch):
    """She used to hang up 0.1 s after they began to speak."""
    monkeypatch.setattr(session_mod, "tts_rest", _slow_clip)

    async def scenario():
        llm = ScriptedLLM(["जी, MOQ एक हज़ार pieces है।"])
        s, t = await _session("+919480107006", llm, monkeypatch, silence_timeout_sec=0.6, silence_final_wait_sec=0.3)
        run = asyncio.create_task(s.run())
        goodbye = s._cfg_line("silence_goodbye_text")
        await _wait(lambda: goodbye in _agent_lines(t))
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "रुकिए मुझे MOQ बताइए"})
        assert not s.ending
        await stt.on_event("speech_end", {})
        await stt.on_event("final", {"text": "रुकिए मुझे MOQ बताइए"})
        await _wait(lambda: len(llm.calls) == 1 and s.kept_going == 1)
        going = not s.ending
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return going

    assert asyncio.run(scenario())


def test_a_hello_under_the_silence_goodbye_keeps_the_call_too(monkeypatch):
    monkeypatch.setattr(session_mod, "tts_rest", _slow_clip)

    async def scenario():
        s, t = await _session("+919480107007", ScriptedLLM([]), monkeypatch, silence_timeout_sec=0.6,
                              silence_final_wait_sec=0.3)
        run = asyncio.create_task(s.run())
        goodbye = s._cfg_line("silence_goodbye_text")
        await _wait(lambda: goodbye in _agent_lines(t))
        await FakeSTT.instances[-1].say("Hello?")
        await _wait(lambda: _agent_lines(t)[-1] == session_mod.HELLO_REPLY["hindi"], timeout=6)
        going = not s.ending
        await s.end("manual_hangup")
        await asyncio.wait_for(run, timeout=5)
        return going

    assert asyncio.run(scenario())


def test_the_time_limit_line_is_said_to_the_end(monkeypatch):
    """Call 97: the customer's voice cut it after 0.3 s and the line was dead in the middle of their sentence."""
    monkeypatch.setattr(session_mod, "tts_rest", _slow_clip)

    async def scenario():
        s, t = await _session("+919480107008", ScriptedLLM([]), monkeypatch)
        s.t0 = time.monotonic() - 10_000  # far past the limit
        run = asyncio.create_task(s.run())
        await _wait(lambda: s._last_line)
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "रुकिए एक बात और पूछनी थी"})
        cut = s.barge_ins
        await _wait(lambda: s.ending, timeout=6)
        await asyncio.wait_for(run, timeout=5)
        return s, cut

    s, cut = asyncio.run(scenario())
    assert s.end_reason == "max_duration" and not cut and not t_cleared(s)


def t_cleared(s) -> int:
    return s.t.clears


def test_words_under_her_goodbye_are_answered(monkeypatch):
    """Too quiet to stop her, so they wait for the end of her sentence: the call must not be gone by then."""
    async def scenario():
        FakeTTSStream.ms_per_sentence = 900
        try:
            llm = ScriptedLLM(["जी, Pouch Wale को ज़रूर याद कीजिए। [END_CALL]", "जी, exact rate हमारे expert बता देंगे।"])
            s, t = await _session("+919480107009", llm, monkeypatch)
            s._too_far_to_barge = lambda now: True  # a soft voice on the phone
            run = asyncio.create_task(s.run())
            await _wait(lambda: s.greeted and s.state == "listening")
            stt = FakeSTT.instances[-1]
            await stt.say("ठीक है bye")
            await _wait(lambda: s.agent_audible())
            await stt.say("एक minute, 5000 pieces का rate क्या होगा?")
            await _wait(lambda: len(llm.calls) == 2)
            going = not s.ending
            run.cancel()
            return s, going
        finally:
            FakeTTSStream.ms_per_sentence = 300

    s, going = asyncio.run(scenario())
    assert going and s.kept_going == 1


async def _slow_clip(text: str, cfg: dict, sample_rate: int) -> bytes:
    from .fakes import tone
    return tone(900, sample_rate)
