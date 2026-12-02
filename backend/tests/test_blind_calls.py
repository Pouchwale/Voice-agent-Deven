"""What twelve practice calls with customers nobody on the code had seen showed (2026-11-30).

A "bye" said to a child ended a call, a pouch described in everyday words wasn't understood, a company name in English
letters turned the next reply to English, a complaint about another printer put "माफ़ कीजिए" at the start of eleven replies,
and our next step was repeated until it sounded like a goodbye. "पर variant 1000 pieces का order रखते हैं" is from a real
call (69): the code heard it as "bye"."""
from __future__ import annotations

import asyncio
import copy

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import end_reader
from app.services.call_memory import EMPTY, introduces, plan, without_name
from app.services.endings import (Ending, asks_anything_else, bye_to_somebody_else, may_end, no_thats_all, not_now, says_bye,
                                  wants_later, will_contact_us, without_asked_it)
from app.services.order_size import Pieces, numbers_said, pieces_said, right_numbers, types_named, types_refused
from app.services.prompts import (COMPANY_NAME_NOTE, LET_THEM_TALK_NOTE, company_name_note, detect_mood, known_quantity_note,
                                  language_request, says_already_told, spoke_english)
from app.services.reply_guard import SAFE_LINES, guard_sentence
from app.services.session import (CallSession, _ReplyRules, answer_kind, asks_for_info, asks_our_location, didnt_get_it,
                                  gives_next_step, needs_expert, not_needed, order_note, sorry_once, under_minimum, wants_our_expert,
                                  wants_to_speak)
from app.services.order_size import order_so_far

from .fakes import FakeSTT, ScriptedLLM, tone
from .test_call_memory import CFG
from .test_endings import _c, _h, _talk
from .test_humanize_live import NEAR, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)
from .test_order_and_corrections import MOQ_TEXT

TO_A_CHILD = "एक ही design होगा। bye बेटा, पानी की bottle ले ली ना? अच्छा bye। हाँ sorry, आप बोलिए।"
CHANGED_TYPE = ("पहले मैंने कहा था कि biscuit के थैली जैसा, जिसमें पीछे बीच में जोड़ आता है। पर वैसे वो पीछे जोड़ वाला रहने दीजिए, "
                "shelf पर लेटा रहेगा, जो अपने आप खड़ी रहती है वो कर दीजिए।")
NEXT_STEP = "हमारी sales team आज ही आपको call करके exact quote और details बताएगी।"
ASK_MORE = "और कुछ जानना है आपको?"


# ---------------------------------------------------------------- nobody asked to end the call
@pytest.mark.parametrize("said", [
    TO_A_CHILD, "bye बेटा। हाँ जी बोलिए", "bye, हाँ आप क्या कह रही थीं", "Bye sweetie. Sorry, go ahead", "बेटा bye बोलो। हाँ बताइए"])
def test_a_bye_to_somebody_else(said):
    assert bye_to_somebody_else(said) and not says_bye(said)


@pytest.mark.parametrize("said", [
    "पर variant 1000 pieces का order रखते हैं।", "quantity 2000 रखते हैं", "standup ही रखता हूँ", "मैं 500 रखता हूँ stock में",
    "ठीक है, यही रखते हैं", "तो 1000 रखते हैं", "मैं रखता हूँ stock में", "अब रखती हूँ दुकान में भी"])
def test_keeping_a_quantity_is_no_bye(said):
    assert not says_bye(said)


@pytest.mark.parametrize("said", [
    "bye", "ok bye", "बाय", "चलो ठीक है, नमस्ते", "अच्छा रखता हूँ", "अब रखती हूँ, नमस्ते।", "ठीक है तो रखता हूँ", "मैं phone रखता हूँ",
    "अब रखते हैं", "ठीक है बेटा, bye", "चलो bye, आप WhatsApp पर बता दीजिए", "take care"])
def test_a_real_bye_is_still_a_bye(said):
    assert says_bye(said) and not bye_to_somebody_else(said)


def _ending(said: str, *before: dict, left: bool = False) -> Ending:
    return may_end(said, list(before), asks=asks_for_info(said), complains=False, unclear=False, questions_left=left)


def test_a_bye_to_a_child_keeps_the_call_and_the_call_order_too():
    asked = _h("आपको कितने अलग-अलग designs या flavours चाहिए?")
    assert not _ending(TO_A_CHILD, asked, left=True).ok and not asks_for_info(TO_A_CHILD)
    assert not _ending("पर variant 1000 pieces का order रखते हैं।", asked).ok


def test_a_bye_among_many_other_words_is_read_by_the_ai_first():
    long = _ending("पानी की bottle ले लेना और tiffin भी, अच्छा bye बेटा", _h("जी, समझ गई।"))
    assert not long.ok and long.unsure
    assert _ending("ठीक है जी, बहुत धन्यवाद, bye", _h("जी, समझ गई।")).ok
    assert "another person near them" in end_reader.PROMPT


@pytest.mark.parametrize("said", [
    "अच्छा सुनिए, गाड़ी आ गई, अब बात नहीं हो पाएगी, बाकी कल ग्यारह बजे के बाद पूछ लीजिए", "अब बात नहीं हो पाएगी", "बाकी कल पूछ लेना",
    "बाकी बात कल करते हैं", "आज बात नहीं कर पाऊँगा"])
def test_they_cannot_talk_now(said):
    assert wants_later(said) and not_now([_h("क्या आपको pouch का size पता है?")], said)


@pytest.mark.parametrize("said", [
    "अपनी team से पूछ लीजिए", "आज बात नहीं हो पाई थी आपसे", "कल पूछ के बताता हूँ design का", "कल तक design दे दूँगा"])
def test_they_can_talk(said):
    assert not wants_later(said)


def test_that_was_all_they_wanted_to_know():
    said = "अच्छा, यही पूछना था। मैं समूह में पूछकर फिर खुद phone करूँगी।"
    assert will_contact_us(said) and not asks_for_info(said) and _ending(said, _h("जी, सिर्फ़ ₹199 shipping है।")).ok
    assert "पूछना था" not in without_asked_it(said) and "खुद phone करूँगी" in without_asked_it(said)
    last = "अभी तो बस इतना ही पूछना था, आगे आपकी team से बात करूँगा। धन्यवाद!"
    assert no_thats_all(last) and not wants_our_expert(last) and _ending(last, _h(ASK_MORE)).ok
    assert wants_our_expert("मुझे आपके manager से बात करनी है") and wants_our_expert("आपकी team से बात करनी है")
    assert not no_thats_all("यही पूछना था कि rate क्या है, और एक सवाल है") and not no_thats_all("नहीं बस, आगे बढ़ो")
    assert not will_contact_us("हम खुद design बनाते हैं") and not will_contact_us("मैं packing खुद करूँगा")


def test_a_thank_you_for_an_answer_goes_on():
    """Real thank-yous came when the talk was wrapped up (calls 21, 22, 75, 81, 82, 92, 95), never after a plain answer."""
    answer = _h("हमारा MOQ एक हज़ार pieces per design है।")
    for_the_answer = _ending("अच्छा, thank you", answer, left=True)
    assert not for_the_answer.ok and for_the_answer.unsure  # a goodbye the model writes is read by the AI first
    assert _ending("अच्छा, thank you", answer).ok           # everything is settled
    for wrapped_up in (_h("जी, समझ गई। और कुछ जानना है आपको?"), _h("कुछ और पूछना हो तो बताइए।"), _h("आपका दिन अच्छा रहे!")):
        assert _ending("Okay thank you", wrapped_up, left=True).ok, wrapped_up
    assert may_end("Okay, thank you.", [_h("दोपहर 3 बजे हमारे expert आपको call करेंगे।")], asks=False, complains=False,
                   unclear=False, questions_left=True, step_given=True).ok
    # "thank you" - "और कुछ जानना है?" - "नहीं": they are done, whatever she still has to ask
    assert not _ending("नहीं", _c("सौंफ के लिए"), _h(ASK_MORE), left=True).ok
    assert _ending("नहीं", _c("ठीक है, thank you"), _h(ASK_MORE), left=True).ok


def test_on_a_call_a_thank_you_for_the_minimum_goes_on(monkeypatch):
    s, said = _talk(monkeypatch, "+919480909013",
                    ["हमारा MOQ एक हज़ार pieces per design है।",
                     "जी, आपका time देने के लिए thank you! Pouch Wale को ज़रूर याद कीजिए। [END_CALL]"],
                    ["minimum quantity क्या है?", "अच्छा, thank you"], qualification_questions=CFG["qualification_questions"])
    assert not s.ending and s.kept_going == 1 and "याद कीजिए" not in said[-1]
    s, said = _talk(monkeypatch, "+919480909014",
                    ["दोपहर तीन बजे हमारे expert आपको call करेंगे।",
                     "जी, आपका time देने के लिए thank you! Pouch Wale को ज़रूर याद कीजिए। [END_CALL]"],
                    ["कल दोपहर तीन बजे call करना", "Okay, thank you."], wait_end=True,
                    qualification_questions=CFG["qualification_questions"])
    assert s.end_reason == "agent_ended"


def test_they_will_contact_us_with_the_design():
    assert will_contact_us("बहुत बढ़िया Heer। अभी तो मैं designer से design लेकर आपसे contact करूँगी, thanks।")
    assert will_contact_us("मैं कल design लेकर आपको call करूँगा")
    assert not will_contact_us("मैं आपको design भेज दूँगा") and not will_contact_us("वो समूह में पूछकर ही बता पाऊँगी")


def test_not_telling_a_name_asks_nothing():
    """"नाम जानकर क्या करोगी, वो छोड़ो" was answered with our minimum and our next step."""
    assert not asks_for_info("नाम जानकर क्या करोगी, वो छोड़ो") and not asks_for_info("rate बताकर क्या होगा")
    assert asks_for_info("नाम जानकर क्या करोगी? MOQ कितना है?")


def test_asking_for_another_product_is_not_anything_else():
    """After a no to gutka, "कोई और product है आपके पास?" became "और कुछ जानना है आपको?"."""
    assert not asks_anything_else("कोई और product है आपके पास?") and asks_anything_else("कोई और सवाल है?")


def test_on_a_call_a_bye_to_a_child_never_ends_it(monkeypatch):
    s, said = _talk(monkeypatch, "+919480909001",
                    ["जी, design एक ही, समझ गई। आपका time देने के लिए thank you! Pouch Wale को ज़रूर याद कीजिए। [END_CALL]"],
                    [TO_A_CHILD], qualification_questions=CFG["qualification_questions"])
    assert not s.ending and s.kept_going == 1
    assert "याद कीजिए" not in said[-1] and "thank you" not in said[-1]


# ---------------------------------------------------------------- the product, the pouch and how many
@pytest.mark.parametrize("said, kinds", [
    ("biscuit के packet जैसा pouch बोला था, जिसमें पीछे बीच में जोड़ आता है।", {"center seal"}),
    ("जो pouch चाहिए, उसकी पीठ पर बीच में जोड़ होता है, ऊपर और नीचे से चिपकी रहती है।", {"center seal"}),
    ("I want the boxy kind, with seal on all four corners, so it sits square, no zip.", {"quad seal"}),
    ("चारों कोनों पर seal वाला", {"quad seal"}), ("मुझे bone के shape वाली pouch चाहिए", {"special shape"}),
    ("आम के आकार में चाहिए", {"special shape"}), ("जिसमें टोंटी होती है वो चाहिए", {"spout"}),
    ("वैसे, वो पीछे जोड़ वाला pouch छोड़ दीजिए, जो अपने आप खड़ी रहती है वो कर दीजिए।", {"standup"}),
    # not a pouch they want
    ("हमारा product standup में आता है", set()), ("अभी जो packet है उसमें पीछे seal आता है, मुझे standup चाहिए", {"standup"}),
    ("अभी center seal use करते हैं", set()), ("पुराने pouch में बीच में seal खुल जाती थी", set()),
    ("pouch के shape में कुछ नया", set()), ("किस shape में मिलेगा?", set())])
def test_the_pouch_in_their_own_words(said, kinds):
    assert types_named(said) == kinds


@pytest.mark.parametrize("said, wanted, refused", [
    (CHANGED_TYPE, {"standup"}, {"center seal"}), ("center seal रहने दो, quad seal कर दो", {"quad seal"}, {"center seal"}),
    ("standup नहीं, मतलब standup ही चाहिए", {"standup"}, set()), ("3 side seal चाहिए, standup नहीं", {"3-side seal"}, {"standup"}),
    ("our quad seal bags burst, so we want to switch to center seal", {"center seal"}, set()),
    ("sachet cancel कर दीजिए", set(), {"sachet"}),
    # what they pack in now ("sachet pouch में इतनी quantity नहीं हो पाएगी" to someone who had said zipper)
    ("हाँ, अभी simple plastic पुड़िया में देते हैं। sample kit बाद में देख लेंगे।", set(), set()),
    ("अभी सादे plastic packet में देते हैं, चेन वाली चाहिए", {"zipper"}, set()), ("आप standup pouch देते हैं क्या?", {"standup"}, set())])
def test_the_last_word_about_a_type_decides(said, wanted, refused):
    assert (types_named(said), types_refused(said)) == (wanted, refused)


def test_a_change_of_type_replaces_the_old_one():
    order = order_so_far([_h("pouch type decide है?"), _c("पीछे जोड़ वाला चाहिए")], CHANGED_TYPE)
    assert order.types == {"standup"}
    keeps = order_so_far([_c("chain वाली pouch चाहिए"), _h("जी, zipper pouch समझ गई।")], "हाँ, अभी सादी पुड़िया में देते हैं।")
    assert keeps.types == {"zipper"}


@pytest.mark.parametrize("said, told", [
    (CHANGED_TYPE, False), ("पहले पाँच हज़ार बोला था, अब पक्का है, कुल आठ हज़ार चाहिए।", False),
    ("मैंने पहले standup कहा था लेकिन अब center seal चाहिए", False), ("पहले 500 बोला था, उसकी जगह 1000 कर दो", False),
    ("मैंने पहले ही बताया था", True), ("पहले बताया था ना मैंने", True), ("अभी तो बताया था", True),
    ("मैंने पहले बताया था, अब फिर से पूछ रही हो", True), ("पहले बोला था, अब और कितनी बार बताऊँ", True),
    ("मैंने पहले बताया था, अब क्या बताऊँ", True)])
def test_a_change_of_mind_is_no_complaint(said, told):
    assert says_already_told(said) is told


def test_a_number_nobody_said_is_put_right():
    """"पचास सौ pieces के लिए" (5,000) to a customer of 500."""
    def right(sentence: str, *theirs: str, english: bool = False) -> str:
        return right_numbers(sentence, Pieces(500, 500), theirs[0], list(theirs), english, frozenset({500, 1000}))

    assert right("पचास सौ pieces के लिए sample kit best option है।", "पाँच सौ pieces चाहिए") == \
        "पाँच सौ pieces के लिए sample kit best option है।"
    assert right("For 5,000 pieces, our team will check.", "I need 500 pieces", english=True) == "For 500 pieces, our team will check."
    for fine in ("एक हज़ार pieces के लिए window नहीं हो पाती।", "हम 5,000 pieces का order भी लेते हैं।", "दो pouches में से चुन सकते हैं।"):
        assert right(fine, "पाँच सौ pieces चाहिए") == fine
    total = "पंद्रह सौ pieces के लिए हमारी team contact करेगी।"
    assert right(total, "हर flavour के पाँच सौ, total पंद्रह सौ") == total
    before = "तीन हज़ार pieces के लिए आपको पिछली बार पच्चीस दिन लगे थे।"
    assert right(before, "पाँच सौ pieces चाहिए", "पिछली बार तीन हज़ार बनवाए थे") == before


def test_on_a_call_our_own_minimum_stays_as_it_is(monkeypatch):
    rule = "एक हज़ार pieces के लिए window नहीं हो पाती।"
    s, said = _talk(monkeypatch, "+919480909015", ["जी, इतनी quantity भी हो जाएगी।", rule],
                    ["एक design के छह सौ pieces चाहिए", "window हो जाएगी क्या?"], qualification_questions=[], kb_moq_orders=MOQ_TEXT)
    assert said[-1] == rule and not s.guard_events


@pytest.mark.parametrize("said, pieces", [
    ("जी ठीक है, दो-तीन सौ थैली लगेगी हमारे समूह को।", (200, 300)), ("पाँच हज़ार थैलियाँ चाहिए", (5000, 5000)),
    ("अच्छा, ठीक है। तो कुल आठ हज़ार pieces रखिए क्योंकि green tea ज़्यादा बिकती है।", (8000, 8000)),
    ("एक लाख पुड़िया बनवानी है", (100000, 100000)), ("600 pieces चाहिए क्योंकि हम महीने में 200 बेचते हैं", (600, 600)),
    # not what they order now
    ("पिछली बार बारह हज़ार थैलियाँ बनवाई थीं", None), ("हमने 5000 थैलियाँ बनवाई थीं", None),
    ("महीने में 500 थैली लगेगी", None), ("box में 500 थैली आती है", None)])
def test_how_many_in_their_own_words(said, pieces):
    got = pieces_said(said)
    assert (None if got is None else tuple(got)) == pieces


def test_what_comes_in_a_box_is_no_order_even_when_she_asked():
    asked = "अभी आपको कितने pieces चाहिए?"
    assert pieces_said("500 थैली", asked) == Pieces(500, 500)
    assert pieces_said("एक box में 500 थैली आती है", asked) is None
    assert pieces_said("एक बोरी में 500 थैली आती हैं", asked) is None


def test_a_changed_quantity_replaces_the_old_one():
    """"green tea ज़्यादा बिकती है" made 8,000 a number of sales: she went on with 5,000."""
    changed = "तो कुल आठ हज़ार pieces रखिए क्योंकि green tea ज़्यादा बिकती है।"
    order = order_so_far([_h("अभी आपको कितने pieces चाहिए?"), _c("पाँच हज़ार pieces")], changed)
    assert tuple(order.pieces) == (8000, 8000) and order.new_pieces
    assert not any(n.ruled_out for n in numbers_said(changed))  # the notes may keep it too (call_memory)


# ---------------------------------------------------------------- never asked again
def _plan(history: list[dict], said: str):
    return plan(CFG, history, said, EMPTY, kind=answer_kind)


@pytest.mark.parametrize("said", [
    "Hi, मेरा dog treats का brand है Snuffle Jar, तीन flavour हैं", "मेरी company है GP3", "my brand is Zaika",
    "Our company name is Malnad Mornings", "मेरे brand का नाम Namkeenwala है"])
def test_a_brand_they_name_counts_for_the_rest_of_the_call(said):
    assert "company" in _plan([], said).settled
    later = [_c(said), _h("अच्छा जी, समझ गई। क्या आपका design ready है?")]
    assert "company" in _plan(later, "नहीं, designer बना रहा है").settled
    assert introduces(said) and company_name_note(said) == COMPANY_NAME_NOTE  # so she doesn't say it back


@pytest.mark.parametrize("said", [
    "हमारा brand है Delhi में", "मेरी company है छोटी सी", "अपनी company का नाम pouch पर print करवाना है",
    "my business is in Kerala", "हमारा brand है लेकिन design नहीं है", "मेरा business है नमकीन का"])
def test_no_name_was_given(said):
    assert "company" not in _plan([_c(said), _h("जी।")], "नहीं, designer बना रहा है").settled


@pytest.mark.parametrize("said", [
    "हाँ बेटी, ये अच्छा होगा। अभी हम कागज़ के लिफ़ाफ़े में देते हैं, अब कुछ better चाहिए।", "अभी तो है ना वो थैली में हम देते हैं",
    "अभी सादी पन्नी में बाँधकर देते हैं", "अभी plastic के डिब्बे में sticker लगाकर देती हूँ", "simple silver packet पर label चिपकाते हैं",
    "online से plain brown pouch मँगाकर sticker लगाते हैं"])
def test_what_they_pack_in_now_is_not_asked(said):
    assert "packaging_now" in _plan([_h("जी, 4,500 pieces बढ़िया quantity है।")], said).settled


@pytest.mark.parametrize("said", [
    "डिब्बे में देना है", "packet पर logo लगाना है", "आप packet में label लगाते हैं क्या", "मुझे कौन सा pouch use करना चाहिए",
    "pouch पर brand name print होना चाहिए"])
def test_what_they_want_is_not_what_they_pack_in_now(said):
    assert "packaging_now" not in _plan([_h("जी।")], said).settled


@pytest.mark.parametrize("clip", [True, False])
def test_two_questions_about_one_topic_are_asked_once(monkeypatch, clip):
    """Both were put in the team's words: "क्या आपको pouch का size पता है? क्या आपको pouch का size पता है?"."""
    question = "क्या आपको pouch का size पता है?"

    async def scenario():
        llm = ScriptedLLM(["जी, चार designs। Pouch का size क्या होगा? क्या आपको size पता है?"])
        s, t = await _session("+91948090900" + ("2" if clip else "8"), llm, monkeypatch, qualification_questions=CFG["qualification_questions"])
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        s.steady = {question: b"\x00\x00" * 800} if clip else {}
        await FakeSTT.instances[-1].say("चार design चाहिए, हर screw का अलग")
        await _wait(lambda: len(llm.calls) >= 1 and s.state == "listening")
        run.cancel()
        return s

    s = asyncio.run(scenario())
    said = [m["content"] for m in s.history if m["role"] == "assistant"][-1]
    assert said == f"जी, चार designs। {question if clip else 'Pouch का size क्या होगा?'}"


# ---------------------------------------------------------------- one language, one mood
@pytest.mark.parametrize("said", [
    "Morning Griddle Foods.", "three side seal", "Stand up pouch.", "Okay, thank you.", "No, thank you.", "uh within 2 or 3 days.",
    "Okay, sample kit.", "The Spice Company", "May first week", "10 am tomorrow morning", "US and Canada export",
    "તમે જે વ્યક્તિને call કર્યો છે તેને તમારો call hold પર", "ભાઈ, what is your rate"])
def test_a_name_or_a_phrase_is_not_english(said):
    assert not spoke_english(said)


@pytest.mark.parametrize("said", [
    "I am looking for spices pouches", "Is there any sales person", "uh we are using spout pouches.", "What is the price",
    "I don’t know the size", "Please go ahead madam", "Hi Heer, this is Rosanne.", "Let's go with center seal pouch."])
def test_an_english_sentence_is_english(said):
    assert spoke_english(said)


@pytest.mark.parametrize("said, language", [
    ("मेरे label English में हैं", None), ("design का text English में है", None), ("label हिंदी नहीं English चाहिए", None),
    ("pouch पर नाम English में लिखना है", None), ("Hindi और English दोनों में छापना है", None),
    ("Sorry, can you talk in English? I don't understand Hindi.", "english"), ("हिंदी कम समझ आती है, English please", "english"),
    ("मुझे हिंदी नहीं आती", "english"), ("Hindi नहीं, English में बोलिए", "english"),
    ("pouch के बारे में English में बताइए", "english"), ("मुझे English कम समझ आती है", "hindi"),
    ("English नहीं आती, हिंदी में बात करो", "hindi"), ("हिंदी में बोलिए", "hindi")])
def test_asking_for_a_language(said, language):
    assert language_request(said) == language


def test_a_company_name_in_english_letters_keeps_the_call_in_hindi(monkeypatch):
    s, said = _talk(monkeypatch, "+919480909003", ["ठीक है जी, आपकी company का नाम क्या है?", "जी, ठीक है।"],
                    ["डोसा mix के लिए pouch चाहिए", "Morning Griddle Foods."])
    assert not s.english and s._english_streak == 0 and said[-1] == "जी, ठीक है।"


def test_one_english_sentence_is_counted_once_when_they_go_on(monkeypatch):
    """The held reply counted it, the next one again: after one English sentence the whole call was in English."""
    async def scenario():
        llm = ScriptedLLM(["(held)", "Sure, we can do that."], delay=0.15)
        s, _ = await _session("+919480909004", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.say("We are looking for spice pouches")
        await _wait(lambda: s.responding() and len(llm.calls) == 1)
        assert s._english_streak == 1
        s.on_user_audio(tone(20, 16000, amp=NEAR))
        await stt.on_event("speech_start", {})
        await _wait(lambda: not s.responding())
        assert s._english_streak == 0
        await stt.say("and we need them in two sizes", partial_first=False)
        await _wait(lambda: len(llm.calls) == 2 and s.state == "listening")
        run.cancel()
        return s

    s = asyncio.run(scenario())
    assert s._english_streak == 1 and not s.english


def test_a_complaint_about_somebody_else_is_not_about_us():
    for said in ("देवास के Bluekite Printers ने परेशान कर दिया, मेरी pouch पर उनकी printing का color उतर रहा है।",
                 "पुराने supplier से परेशान हूँ", "packaging को लेकर परेशान हूँ"):
        assert detect_mood(said) is None, said
    for said in ("मुझे परेशान मत करो", "आप लोग बार बार call करके परेशान करते हो", "call कर कर के परेशान कर दिया", "क्यों परेशान कर रहे हो"):
        assert detect_mood(said) == "irritated", said


class _Mood:
    _next_mood = CallSession._next_mood
    _last_agent_text = CallSession._last_agent_text

    def __init__(self, mood, *history):
        self.cfg, self.mood, self._short_answers, self.history = {}, mood, 0, list(history)


def test_irritation_ends_when_they_talk_on():
    sorry = _h("माफ़ कीजिए जी, अब ध्यान रखूँगी।")
    assert _Mood("irritated", sorry)._next_mood("मुझे मीठी सौंफ के लिए pouch चाहिए")[0] is None
    assert _Mood("irritated", sorry)._next_mood("rate क्या है?")[0] is None
    assert _Mood("irritated", sorry)._next_mood("ठीक है")[0] == "irritated"
    assert _Mood("irritated", sorry)._next_mood("फिर वही, परेशान मत करो")[0] == "irritated"


def _rules(text: str, *, last: str = "", ok: bool = False, asks: bool = False, later: bool = False, told: bool = False,
           small: bool = False, step_said: bool = False, kit_said: bool = False) -> _ReplyRules:
    rules = _ReplyRules(CFG, _plan([], text), Ending(ok, "test"), text=text, may_ask=True, english=False, first=False,
                        last=last, told=told, later=later, asks=asks)
    rules.small, rules.step_said, rules.kit_said = small, step_said, kit_said
    return rules


def test_sorry_is_not_said_twice_in_a_row():
    rules = _rules("दो दिन में बदलवाकर दे दूँगी", last="माफ़ कीजिए जी, परेशानी हुई।")
    assert sorry_once("माफ़ कीजिए Vandana जी, design दो दिन में ready हो जाएगा।", [], rules) == \
        "जी Vandana जी, design दो दिन में ready हो जाएगा।"
    assert sorry_once("माफ़ कीजिए जी, समझ गई।", [], rules) == "जी, समझ गई।"
    assert sorry_once("माफ़ कीजिए,", [], rules) == "जी,"
    assert sorry_once("Sorry, our team will check that.", [], rules) == "Our team will check that."
    first = "माफ़ कीजिए, flat bottom pouch हम नहीं बनाते।"
    assert sorry_once(first, [], _rules("flat bottom चाहिए", last="जी, बताइए।")) == first           # the first sorry stays
    assert sorry_once(first, ["जी।"], rules) == first                                                # and one in the middle
    for again in (_rules("कितनी बार बताऊँ", last=rules.last, told=True), _rules("परेशान मत करो", last=rules.last),
                  _rules("bye", last=rules.last, ok=True)):
        assert sorry_once(first, [], again) == first
    repeat = "माफ़ कीजिए, आवाज़ साफ़ नहीं आई, एक बार फिर बोलेंगे?"
    assert sorry_once(repeat, [], rules) == repeat


def test_on_a_call_sorry_is_said_once(monkeypatch):
    _, said = _talk(monkeypatch, "+919480909016",
                    ["माफ़ कीजिए जी, flat bottom pouch हम नहीं बनाते।", "माफ़ कीजिए जी, design दो दिन में, समझ गई।"],
                    ["flat bottom बनाते हो?", "design दो दिन में दे दूँगी"], qualification_questions=[])
    assert said == ["माफ़ कीजिए जी, flat bottom pouch हम नहीं बनाते।", "जी, design दो दिन में, समझ गई।"]


# ---------------------------------------------------------------- said once is enough
@pytest.mark.parametrize("sentence, step", [
    (NEXT_STEP, True), ("हमारी team आपको contact करेगी।", True), ("हमारे expert आपको call करेंगे।", True),
    ("Our team will call you today with the exact quote and next steps.", True),
    ("हमारी team आज ही आपको exact quote और आगे की details WhatsApp पर भेज देगी।", True),
    ("हमारी team आपको sample kit की details WhatsApp पर भेज देगी।", False),
    ("Exact rate हमारे expert आपकी quantity देखकर बता देंगे।", False), ("exact quote हमारे expert बताएँगे।", False),
    ("हमारी team सही size चुनने में help करेगी।", False), ("कल ग्यारह बजे हमारी team आपको call करेगी?", False)])
def test_our_next_step(sentence, step):
    assert gives_next_step(sentence) is step


def test_our_next_step_is_said_once():
    assert not_needed(NEXT_STEP, [], _rules("print साफ़ होना चाहिए")) is None
    told = _rules("print साफ़ होना चाहिए", step_said=True)
    assert not_needed(NEXT_STEP, [], told) == not_needed(NEXT_STEP, ["जी, समझ गई।"], told) == "repeated"
    for needed in (_rules("quote कब मिलेगा?", step_said=True, asks=True), _rules("तो आपकी team call करेगी", step_said=True),
                   _rules("अभी तुरंत करवा दीजिए", step_said=True, last="क्या मैं आपका preferred time note कर लूँ?"),
                   _rules("ठीक है bye", step_said=True, ok=True), _rules("अभी busy हूँ", step_said=True, later=True)):
        assert not_needed(NEXT_STEP, ["जी।"], needed) is None, needed.text


def test_what_they_did_not_hear_is_said_again():
    """"सुना नहीं, ज़रा ज़ोर से बोलो": the sentence she repeated for them was left out as "repeated"."""
    for said in ("सुना नहीं, ज़रा ज़ोर से बोलो।", "सुनाई नहीं दिया", "जोर से बोलिए", "could you speak up", "Hello? Hello?"):
        assert not_needed(NEXT_STEP, ["जी।"], _rules(said, step_said=True)) is None, said
    for said in ("सुना नहीं, ज़रा ज़ोर से बोलो।", "जोर से बोलिए", "मैंने सुना नहीं।"):
        assert didnt_get_it(said), said
    for said in ("आपका नाम सुना नहीं है", "company का नाम सुना नहीं कभी", "मैंने सुना था"):
        assert not didnt_get_it(said), said


def test_an_agreed_time_is_said_the_first_time():
    """Calls 68 and 81: "हाँ" to "तीन बजे?", and the time she then confirmed was the first time she named it."""
    confirms = "ठीक है, हमारी team तीन बजे आपको call करेगी।"
    rules = _rules("हाँ", step_said=True)
    assert not_needed(confirms, [], rules) is None
    assert not_needed("Our team will call you tomorrow.", [], rules) is None
    rules.step_when = frozenset({"तीन"})
    assert not_needed(confirms, [], rules) == "repeated"
    assert not_needed("कल तीन बजे हमारी team आपको call करेगी।", [], rules) is None  # another day


def test_a_line_the_guard_put_in_is_never_left_out():
    told = _rules("तो कुल आठ हज़ार pieces रखिए", step_said=True)
    assert all(not_needed(line, ["जी।"], told) is None for pair in SAFE_LINES.values() for line in pair)


def test_a_changed_quantity_is_noted_not_ordered():
    said, kind = guard_sentence("आठ हज़ार pieces का order आपका note कर लिया।", kit_amount=199)
    assert (said, kind) == ("जी, note कर लिया।", "order")
    assert guard_sentence("आपका order confirm हो गया।", kit_amount=199) == (SAFE_LINES["order"][0], "order")


def test_a_sentence_she_has_begun_is_never_cut_in_half():
    told = _rules("print साफ़ होना चाहिए", step_said=True)
    assert not_needed(NEXT_STEP, ["आपकी quantity और design के हिसाब से"], told) is None
    assert not_needed(NEXT_STEP, ["आपकी quantity और design के हिसाब से,"], told) is None


def test_the_pitch_check_never_leaves_half_a_sentence(monkeypatch):
    """"जी नहीं," + what we make: the second half went, and "जी नहीं," was all she said."""
    class S:
        history = [_h("हम custom pouch बनाते हैं।")]

    pitch = "हम standup और zipper pouch बनाते हैं।"
    assert CallSession._no_repeat_pitch(S(), pitch, "flat bottom मिलेगा?", ["जी नहीं,"], 1) == pitch
    assert CallSession._no_repeat_pitch(S(), pitch, "flat bottom मिलेगा?", ["जी, अच्छा रहेगा।"], 1) == ""


def test_the_kit_is_offered_once():
    offer = "आपकी quantity सात सौ से आठ सौ है, इसलिए sample kit से आपको मदद मिलेगी।"
    assert not_needed(offer, ["जी।"], _rules("दो, एक plain और एक onion वाला", kit_said=True)) == "repeated"
    assert not_needed(offer, ["जी।"], _rules("दो, एक plain और एक onion वाला")) is None
    for needed in (_rules("sample kit में क्या मिलेगा", kit_said=True, asks=True), _rules("हाँ, kit भेज दो", kit_said=True),
                   _rules("पर एक test बनाते हैं", kit_said=True), _rules("ऐसे ही charges मत लगाया करो", kit_said=True),
                   _rules("हाँ ठीक है", kit_said=True, last="अगर आप चाहें तो sample kit order कर सकते हैं।")):
        assert not_needed(offer, ["जी।"], needed) is None, needed.text
    # what our team will send is no second offer (calls 63 and 90)
    for sends in ("हमारी team आपको sample kit की details WhatsApp पर भेज देगी।",
                  "हमारी team आपको sample kit की details भेज देगी, इससे आपको मदद मिलेगी।"):
        assert not_needed(sends, ["जी।"], _rules("ठीक है", kit_said=True)) is None, sends


def test_a_thank_you_at_the_end_is_no_goodbye():
    open_call = _rules("अरे sorry, सौ नहीं, अस्सी gram सही रहेगा.")
    assert not_needed("धन्यवाद!", ["हमारी team size confirm करेगी।"], open_call) == "repeated"
    assert not_needed("Thank you so much.", ["Right."], open_call) == "repeated"
    assert not_needed("धन्यवाद!", [], open_call) is None                                             # it opens the reply
    assert not_needed("धन्यवाद जी, design ready है तो बढ़िया।", ["जी।"], open_call) is None
    assert not_needed("धन्यवाद!", ["जी, ठीक है।"], _rules("bye", ok=True)) is None


def test_the_same_sentence_is_said_once_in_a_reply():
    assert not_needed("क्या आपको pouch का size पता है?", ["जी।", "क्या आपको pouch का size पता है?"], _rules("चार design")) == "repeated"
    assert not_needed("जी, ये हो जाएगा।", ["जी, ये हो जाएगा।"], _rules("चार design")) == "repeated"
    assert not_needed("ठीक है।", ["ठीक है।"], _rules("चार design")) is None  # (a word or two may come again)


def test_on_a_call_the_next_step_is_not_said_again(monkeypatch):
    s, said = _talk(monkeypatch, "+919480909005",
                    [f"जी, समझ गई। {NEXT_STEP}", f"जी, print साफ़ रहेगी। {NEXT_STEP}"],
                    ["डेढ़ लाख pieces चाहिए", "print रगड़ने से मिटना नहीं चाहिए"], qualification_questions=[])
    assert said[0].endswith(NEXT_STEP) and said[1] == "जी, print साफ़ रहेगी।"
    assert [e["kind"] for e in s.guard_events] == ["repeated"]


def test_on_a_call_an_answer_to_their_question_stays(monkeypatch):
    answer = "Payment के बारे में हमारी team आपको call करके बताएगी।"
    s, said = _talk(monkeypatch, "+919480909010", [f"जी, समझ गई। {NEXT_STEP}", f"जी। {answer}"],
                    ["डेढ़ लाख pieces चाहिए", "payment कैसे करना होगा?"], qualification_questions=[])
    assert said[1] == f"जी। {answer}" and not s.guard_events


def test_on_a_call_the_kit_comes_up_once(monkeypatch):
    s, said = _talk(monkeypatch, "+919480909011",
                    ["जी, अगर आप चाहें तो sample kit order कर सकते हैं।", "जी, ठीक है।",
                     "जी, समझ गई। Sample kit से आपको quality समझने में मदद मिलेगी।"],
                    ["मखाना के लिए pouch चाहिए", "standup ही ठीक है", "एक plain और एक onion वाला"], qualification_questions=[])
    assert said[-1] == "जी, समझ गई।" and [e["kind"] for e in s.guard_events] == ["repeated"]


# ---------------------------------------------------------------- a quantity under our minimum: no call, no quote
def test_on_a_call_a_small_quantity_gets_no_call_and_no_quote(monkeypatch):
    s, said = _talk(monkeypatch, "+919480909012", ["जी, इतनी quantity भी हो जाएगी।", f"जी, समझ गई। {NEXT_STEP}"],
                    ["एक design के छह सौ pieces चाहिए", "आधा kilo वाली चाहिए"], qualification_questions=[],
                    kb_moq_orders=MOQ_TEXT)
    assert said[-1] == "जी, समझ गई।" and [e["kind"] for e in s.guard_events] == ["small_order"]


def test_a_small_quantity_gets_no_call_and_no_quote_for_the_whole_call():
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS) | {"kb_moq_orders": MOQ_TEXT}
    before = [_h("अभी आपको कितने pieces चाहिए?"), _c("दो-तीन सौ थैली लगेगी"), _h("जी, हमारा MOQ एक हज़ार pieces per design है।")]
    order = order_so_far(before, "आधा kilo वाली चाहिए")
    assert under_minimum(order, cfg)
    reminder = "neither that they will come nor that they won't"  # ("makes no call" was read out to the customer)
    assert reminder in order_note(before, "आधा kilo वाली चाहिए", cfg)
    assert reminder not in known_quantity_note(5000, 5000) and reminder in known_quantity_note(700, 800, small=True)
    for pieces, kind in (("पाँच हज़ार चाहिए", ""), ("छह सौ center seal चाहिए", "center seal")):
        assert not under_minimum(order_so_far([_h("अभी आपको कितने pieces चाहिए?")], pieces), cfg), kind
    assert not under_minimum(order_so_far([], "दो designs, 600 pieces चाहिए"), cfg)  # each or in total: not known


def test_a_promise_for_a_small_quantity_is_left_out():
    small = _rules("आधा kilo वाली चाहिए", small=True)
    assert not_needed(NEXT_STEP, ["जी, समझ गई।"], small) == "small_order"
    assert not_needed("दो सौ pieces के लिए हमारी team आपको call या quote नहीं करेगी।", ["जी।"], small) == "small_order"
    assert not_needed(NEXT_STEP, ["जी।"], _rules("कल मुझे call करना", small=True)) is None  # a call they ask for


# ---------------------------------------------------------------- answered, and let them speak
def test_a_question_with_more_after_it_is_a_question():
    for said in ("pouch की lamination में कोई environmental friendly option भी होता है? हमें eco-friendly packaging चाहिए.",
                 "pouch के joints मजबूत होते हैं न? पिछली बार फट गई थीं"):
        assert asks_for_info(said), said
    for said in ("ठीक है ना? Bye.", "Omix Foods? जी वही", "बस इतना ही जानना था", "अच्छा, यही पूछना था।"):
        assert not asks_for_info(said), said


def test_eco_questions_go_to_our_expert():
    for said in ("pouch packaging environment friendly भी होती है?", "कोई environmental friendly option भी होता है?",
                 "sustainable packaging मिलेगी?"):
        assert needs_expert(said), said


def test_an_address_on_the_design_is_not_ours():
    for said in ("pouch के design में नाम और address भी छपवाना होता है, क्या इसमें मदद मिलेगी?", "मेरे address पर कब तक आएगा?",
                 "अपने address पर मँगवा सकते हैं क्या?", "design में हमारा नाम, address, FSSAI number कौन डालेगा?"):
        assert not asks_our_location(said), said
    for said in ("आपका address क्या है?", "location बता दो", "address दीजिए"):
        assert asks_our_location(said), said


def test_they_want_to_say_something():
    for said in ("रुको, मेरी बात बाकी है", "मेरी बात सुनो", "रुको बेटी, मुझे कुछ पूछना है", "let me finish", "I’m not done yet"):
        assert wants_to_speak(said), said
    for said in ("अभी रुकिए। कौन call करेगा मुझे?", "मुझे pouch चाहिए", "मेरी बात समझ गई ना आप?",
                 "मेरी बात हो गई थी आपकी team से कल शाम को पाँच बजे",
                 "रुको मेरी बात बाकी है, मुझे standup pouch के तीन हज़ार pieces चाहिए"):  # they are saying it already
        assert not wants_to_speak(said), said
    assert "जी, बोलिए।" in LET_THEM_TALK_NOTE and "NOT contain a question mark" in LET_THEM_TALK_NOTE


def test_let_them_talk_is_the_last_note(monkeypatch):
    async def scenario():
        llm = ScriptedLLM(["जी, बोलिए।"])
        s, _ = await _session("+919480909006", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].say("रुको, मेरी बात बाकी है")
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")
        run.cancel()
        return llm

    assert asyncio.run(scenario()).calls[0][-1]["content"] == LET_THEM_TALK_NOTE


# ---------------------------------------------------------------- their price and their name
def test_a_pack_named_by_its_price_is_no_quote():
    def guard(sentence: str, theirs: str) -> str | None:
        return guard_sentence(sentence, kit_amount=199, theirs=theirs)[1]

    assert guard("आपकी एक रुपये वाली छोटी pouch के लिए बात समझ गई।", "एक रुपये वाली छोटी पुड़िया, एक बार खाई और फेंक दी।") is None
    assert guard("पाँच रुपये के packets के लिए 3-side seal अच्छा रहेगा।", "हम 5 rupees के packets बेचते हैं") is None
    # nobody named that pack, another amount, or a rate
    assert guard("आपकी एक रुपये वाली छोटी pouch समझ गई।", "मुझे पुड़िया चाहिए") == "money"
    assert guard("pouch दो रुपये वाला मिलेगा।", "एक रुपये वाली पुड़िया") == "money"
    assert guard_sentence("एक रुपये per piece पड़ेगा।", kit_amount=199, theirs="एक रुपये वाली पुड़िया")[0] == SAFE_LINES["money"][0]


@pytest.mark.parametrize("sentence, spoken", [
    ("अच्छा जी, Snuffle Jar के लिए bone shape pouch चाहिए।", "अच्छा जी, bone shape pouch चाहिए।"),
    ("Snuffle Jar का logo आप दे दीजिए।", "आपके brand का logo आप दे दीजिए।"),
    ("pouch पे brand name Snuffle Jar भी clearly print होगा।", "pouch पे brand name भी clearly print होगा।"),
    ("Snuffle Jar जी, बताइए।", "जी, बताइए।"), ("जी, Snuffle Jar.", "जी।"), ("Snuffle Jar, सही है?", ""),
    ("For Snuffle Jar, a quad seal pouch works well.", "For your brand, a quad seal pouch works well."),
    ("We can print Snuffle Jar's logo.", "We can print your brand's logo."),
    ("आप dog treats के लिए pouch देख रहे हैं।", "आप dog treats के लिए pouch देख रहे हैं।")])
def test_their_brand_name_is_never_said(sentence, spoken):
    assert without_name(sentence, {"Snuffle Jar"}) == spoken


def test_on_a_call_their_brand_name_is_left_out(monkeypatch):
    from app.services.call_memory import Memory

    async def scenario():
        llm = ScriptedLLM(["जी, Snuffle Jar के लिए special shape pouch अच्छा रहेगा।"])
        s, t = await _session("+919480909007", llm, monkeypatch, qualification_questions=[])
        s.notes = Memory({}, 0, names=frozenset({"Snuffle Jar"}))
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].say("मुझे bone के shape वाली pouch चाहिए")
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")
        run.cancel()
        return s

    s = asyncio.run(scenario())
    assert [m["content"] for m in s.history if m["role"] == "assistant"][-1] == "जी, special shape pouch अच्छा रहेगा।"
    assert [e["kind"] for e in s.guard_events] == ["company_name"]
