"""A customer who keeps asking for what only our expert can give: the rate, a delivery date, where to send the design.

In four practice calls a seed dealer was told "our expert will ..." in most of her replies, and the calls dragged on. The
user's rules (2026-12-01): the closing message on the third ask, then one short reply, then a polite goodbye and she ends
the call. Anything new is answered as usual."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import ask_reader, line_reader, order_reader, pressing, steady_voice
from app.services.call_memory import Known, Memory
from app.services.endings import asks_anything_else, is_goodbye, left_open, nothing_more
from app.services.pressing import (CLOSING, CLOSING_NO_CALL, DATE, GOODBYE, GOODBYE_NO_CALL, OTHER_WORDS, QUESTION, RATE, SEND,
                                   SHORT, SHORT_NO_CALL, Pressing, asked_for, asks_what_we_need, hands_over, look, may_ask,
                                   other_words, rest_of, said_before, says_more, step, tired_of_questions, to_read)
from app.services.prompts import HAND_OVER_NOTE, TOLD_YOU_NOTE, pressed_note
from app.services.refused import another_product
from app.services.review.evidence import KEPT_ASKING, STOPPED_LINES
from app.services.session import CallSession, Pressed, _her_sentences, gives_next_step, pressed

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM
from .test_call_memory import CFG
from .test_endings import _c, _h, _notes
from .test_humanize_live import REAL_PREFETCH, _agent_lines, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)
from .test_order_and_corrections import MOQ_TEXT

NUMBER = frozenset({SEND})
EXPERT = "Exact rate हमारे expert आपकी quantity और size देखकर बता देंगे।"
STEP = "हमारी sales team आज ही आपको call करके exact quote बता देगी।"


# ---------------------------------------------------------------- what they ask for
ASKS = {
    "rate": [
        "rate बताओ", "सीधा rate बताओ", "rate क्या है?", "Rate कितना पड़ेगा?", "What is the rate?", "कितने का पड़ेगा एक pouch?",
        "How much will it cost?", "मुझे rate चाहिए", "price बता दीजिए", "चालीस हज़ार pouch का rate बोलो", "give me the quotation",
        "आपका pricing किस range में होता है?", "Pricing और वो सब क्या रहेगी, मैम?", "Like क्या costing आती है और आपकी company",
        "ठीक है done रखे तो अब quotation का क्या हिसाब है", "Uh okay. And can you let me know for the 1000 pieces what will be the price?",
        "तो क्या rate में पड़ेगा वैसे?", "पहले आप मुझे cost के बारे में थोड़ा कुछ बता सकते हैं?", "प्राइसिंग कितनी देती है आपकी कंपनी?",
        "Rate?", "seedha rate batao", "ठीक है, ये तो अच्छा है, अब बता कितना लगेगा चालीस हज़ार pouch का, जल्दी बताओ।",
        "मैंने कहा rate बताइए, फिर callback की क्या ज़रूरत?", "design Saturday tak ho jayega. rate kitna hai 5000 pieces ka?",
        "rate बताओगे कब?", "first I would like to understand a little bit about pricing.", "Aapne कितना rate बताया था? Wo rate confirm करो ना."],
    "date": [
        "दस January तक Hisar पहुँच जाएगा?", "delivery date confirm करो", "delivery कब तक होगी Hisar?", "pouch कब तक मिलेंगे?",
        "क्या तुम time पर delivery कर पाओगी?", "Can you guarantee delivery by 10th January?", "When will the pouches be delivered?",
        "और मैं अभी आपको order दूं तो आप कितने दिन में मेरे को deliver करोगे आपका pouch?", "आप कब तक दे सकोगी", "delivery kab tak?",
        "main दस January tak chahta hu delivery Hisar me ho jaye, kya aap guarantee kar sakti ho?",
        "Can you deliver by the 20th of March?", "क्या पच्चीस दिन में मिल जाएगा", "माल कब आएगा"],
    "send": [
        "कौन से number पे design भेजूँ?", "number दो जहाँ design भेजूँ", "WhatsApp number बताओ", "design कहाँ भेजूँ?", "सीधा नंबर दो",
        "Where should I send the design?", "give me your WhatsApp number", "आपका email id क्या है?", "file किस पर भेजूँ?",
        "क्या मुझे आप अपने किसी sales person का number दे सकते हैं?", "artwork भेजने का तरीका बताओ, designer से लेने के बाद कैसे भेजना होगा?",
        "ठीक है, WhatsApp number बताओ तो सही, मैं फटाफट design भेज दूंगा।"],
    "date rate": [
        "rate और delivery confirm करो", "अब rate और delivery date जल्दी बताओ", "ठीक है, अभी rate बताओ, delivery कब तक होगी?",
        "rate दो और delivery का हाल बताओ।", "जल्दी बताओ rate और delivery कब होगी Hisar।", "rate और delivery date का andaza do",
        "Tell me the price and the delivery date."],
    "date send": ["delivery date बताओ, और design किस number पे भेजूँ?"],
    "rate send": ["rate बताओ और WhatsApp number भी दो"],
    "": [
        # the sample kit, GST, a discount, when we call or send the quote, their supplier's rate, what they think of it
        "sample kit का charge कितना है?", "sample kit मिले तो देख लूँ? कीमत क्या होगी?", "कितने दिन में sample मिलेगा?", "GST rate क्या है?",
        "15,000 pieces se better rate milega kya?", "ज्यादा पीसेस पर रेट कम होगा क्या?", "which of these pouches will cost me lower?",
        "quote कब मिलेगा?", "rate मुझे कब मिलेगा?", "sample kit की price क्या है, और pouch कितने type के हैं?",
        "sample kit का rate क्या रहेगा? फिर pouch का सोचेंगे", "And how soon can I get a quote after I send you the barcode?", "I look forward to your team’s call and the quote.",
        "अब rate थोड़ा बढ़ा दिया है, इसलिए दो-तीन जगह से rate पूछ रही हूँ।", "rate ठीक है", "बजट कम है", "लेकिन थोड़ा cost बढ़ेगा क्या?",
        "मुझे 1000 pouch चाहिए उस rate में तो मिल जाएंगे?", "rate बाद में देखेंगे, पहले quality बताओ", "थैली की price कब मिलेगी?",
        # their own date, their design, how long it keeps, a date on the pouch, a call from us
        "10 ग्राम में 50 ग्राम कैसे आएगा?", "दिवाली तक चाहिए", "By the first of March, that’s when a hotel order goes out.", "design दस दिन में ready होगा",
        "design Saturday tak ho jayega, kitne designs milenge?", "pouch में हमारा सत्तू कितने दिन तक fresh रहेगा?",
        "क्या pouch पर expiry date print हो सकती है?", "आपकी team मुझे कब call करेगी?", "तो कब तक connect कर पाएंगी आपकी team?",
        "Standup pouch में glossy finish possible होगा?", "उसमें मुझे foil चाहिए तो foil मिल जाएगा?", "पाउच का fix करो। ठीक है?",
        "order confirm करने से पहले sample देखना है", "delivery कहाँ कहाँ करते हो?", "delivery charge किसका होगा?", "पता नहीं कब तक चाहिए",
        "No fixed supplier, we buy online.", "कल call करके बताओ",
        # their number, not ours; "दो" the number, "number" of pieces
        "मेरा number यही है", "आपको मेरा number कहाँ से मिला?", "I found your number online.", "मेरा नंबर delete कर दो", "इसी number पर call करना",
        "मेरा number note कर लो", "मेरा WhatsApp number चाहिए आपको?", "हमारा email id चाहिए क्या?", "मैं आपको number भेज देता हूँ", "So are calls allowed on this number?", "हम दो design चाहते हैं", "FSSAI number दो design में छपेगा",
        "number of pieces कितने होने चाहिए?", "बस दो बातें बताओ, zip लगेगी? और foil?", "design file PDF में चलेगी?",
        "मुझे खुद design भेजना है या आप बनाओगे?", "", "ठीक है"],
}


@pytest.mark.parametrize("want, said", [(want, said) for want, lines in ASKS.items() for said in lines])
def test_what_a_line_asks_for(want, said):
    assert asked_for(said) == frozenset(want.split())


# 330 lines written by somebody who hadn't seen the patterns: 170 in as many different wordings as possible (set 1), 160
# as ordinary customers speak (set 2, first 30 customers who each ask for one thing three times). Before their wordings were
# added, the first run counted 2 and 1 lines wrongly, and found 41 of 115 and 65 of 90 lines that ask for something.
ASKS_LINES = json.loads((Path(__file__).parent / "asks_lines.json").read_text(encoding="utf-8"))


def test_unseen_lines():
    assert len(ASKS_LINES) == 330
    wrong = [r["text"] for r in ASKS_LINES if asked_for(r["text"]) - set(r["asks"])]
    missed = [r for r in ASKS_LINES if set(r["asks"]) - asked_for(r["text"])]
    unseen = [r["text"] for r in missed if set(r["asks"]) - asked_for(r["text"]) - may_ask(r["text"])]
    assert not wrong
    assert len(missed) <= 14 and len(unseen) <= 5, unseen  # (the AI can read the others, when it matters)


def test_thirty_customers_who_ask_three_times():
    """At their third ask the rules alone know it for 28 of them, and the AI check for one more."""
    lines = [r for r in ASKS_LINES if r["set"] == 2][:90]
    label = {r["text"]: frozenset(r["asks"]) for r in lines}
    alone, read, requests = 0, 0, 0
    for c in range(30):
        three = lines[c * 3:c * 3 + 3]
        main = set(three[0]["asks"]) & set(three[1]["asks"]) & set(three[2]["asks"])
        h, reads = [], {}
        for r in three:
            unsure = to_read(h, r["text"], reads)
            requests += bool(unsure)
            reads |= {said: label[said] for said in unsure}
            last, known = look(h, r["text"]).again, look(h, r["text"], reads).again
            h += [_c(r["text"]), _h("जी।")]
        alone, read = alone + bool(main & last), read + bool(main & known)
    assert alone >= 28 and read >= 29 and requests <= 2


# ---------------------------------------------------------------- other words: the AI reads them, when it matters
def test_which_lines_may_ask_in_other_words():
    assert asked_for("rate बताओ") and not may_ask("rate बताओ")                 # known already
    for said, key in (("एक packet हमको कैसा बैठेगा, कितना?", RATE), ("8 तारीख तक पाउच gate पे खड़े मिलने चाहिए, आपसे हो पाएगा?", DATE),
                      ("design का drive link है, किसके साथ share करूँ", SEND), ("मेरा number तो है आपके पास, अपना भी तो दीजिए", SEND)):
        assert key in may_ask(said) | asked_for(said), said
    for said in ("ये मेरा contact number है", "पिछला rate ज़्यादा था", "माल कल आ गया था", "ठीक है", "हाँ जी", "", "हमें 5000 pouch चाहिए", "नमकीन के लिए चाहिए", "center seal", "thank you so much"):
        assert not may_ask(said), said


def _maybe(key: str) -> str:
    return {RATE: "और charge का क्या रहेगा आपका?", SEND: "ये contact वाली बात कैसे होगी?"}[key]


def test_they_are_only_read_when_it_can_be_the_third_ask():
    maybe = _maybe(RATE)
    assert may_ask(maybe) == {RATE} and not asked_for(maybe)
    one = [_h("नमस्ते!"), _c("rate बताओ"), _h(EXPERT)]
    two = [*one, _c("rate क्या है?"), _h(EXPERT)]
    assert to_read(one, maybe, {}) == []                                       # the second at most
    assert to_read(two, maybe, {}) == [maybe]
    assert to_read(two, "rate बताओ", {}) == [] and to_read(two, "ठीक है", {}) == []  # known; nothing asked
    assert to_read(two, maybe, {maybe: frozenset()}) == []                     # read already
    earlier = [*one, _c(maybe), _h(EXPERT)]
    assert to_read(earlier, "rate बताओ", {}) == [maybe]                        # an earlier line decides
    assert to_read(earlier, "rate बताओ", {maybe: frozenset()}) == to_read(earlier, "rate बताओ", {maybe: frozenset({RATE})}) == []
    assert to_read([*one, _c("rate बताओ")], maybe, {}) == []                   # two lines in a row are one time
    # after three sure ones only this line counts
    three = [*earlier, _c("rate बताओ"), _h(EXPERT), _c("rate बताओ"), _h(CLOSING[0])]
    assert to_read(three, maybe + " जी", {}) == [maybe + " जी"]
    many = [x for n in range(12) for x in (_c(f"{maybe} {n}"), _h("जी।"))]
    assert to_read(many, maybe, {}) == [*(f"{maybe} {n}" for n in range(5, 12)), maybe]
    assert to_read(many, _maybe(SEND), {}) == []                               # another thing


def test_what_the_ai_read_counts():
    maybe = _maybe(RATE)
    h = [_h("नमस्ते!"), _c(maybe), _h(EXPERT), _c("rate क्या है?"), _h(EXPERT)]
    assert look(h, "rate बताओ").again == frozenset() and look(h, "rate बताओ", {maybe: frozenset({RATE})}).again == {RATE}
    assert pressed(h, "rate बताओ").step == "" and pressed(h, "rate बताओ", reads={maybe: frozenset({RATE})}).step == "closing"
    assert pressed([*h[:3], *h[1:3]], maybe, reads={maybe: frozenset({RATE})}).step == "closing"


def _request(h: list[dict], text: str, lines: list[str]) -> dict:
    return ask_reader.build_request(h, text, lines)


def test_the_request_reads_them_all_at_once():
    maybe = _maybe(RATE)
    h = [_h("नमस्ते!"), _c(maybe), _h(EXPERT), _c("और कुछ"), _h("जी।"), _c(maybe), _h("जी।")]
    req = _request(h, "rate का बोलो ना", [maybe, "rate का बोलो ना"])
    schema = req["response_format"]["json_schema"]
    assert schema["strict"] and schema["schema"]["required"] == ["1", "2"] and req["temperature"] == 0
    assert schema["schema"]["properties"]["1"]["items"]["enum"] == [RATE, DATE, SEND]
    system, talk = (m["content"] for m in req["messages"])
    assert talk.split("\n") == ["Tara: नमस्ते!", f"Customer: {maybe}", f"Tara: {EXPERT}", "Customer: और कुछ", "Tara: जी।",
                                f"Customer [1]: {maybe}", "Tara: जी।", "Customer [2]: rate का बोलो ना"]
    assert "When you are not sure, leave it out." in system and req["max_tokens"] <= 60
    long = [x for n in range(60) for x in (_c(str(n)), _h("जी।"))]
    assert len(_request(long, "x", ["x"])["messages"][1]["content"].split("\n")) == ask_reader.MAX_MESSAGES


def test_its_answer():
    rate, send = _maybe(RATE), _maybe(SEND)
    assert ask_reader.parse('{"1": ["rate"], "2": []}', [rate, send]) == {rate: frozenset({RATE}), send: frozenset()}
    # only for what the line is about
    assert ask_reader.parse('{"1": ["rate", "date", 3], "2": ["rate"]}', [rate, send]) == {rate: frozenset({RATE}), send: frozenset()}
    for bad in ("", "no json", "[]", '{"1": "rate"}', '{"2": ["rate"]}', None):
        assert ask_reader.parse(bad, [rate]) is None, bad


def test_its_failures(monkeypatch, real_asks_ask):
    maybe = _maybe(RATE)

    def use(act):
        async def create(**kwargs):
            return await act()
        monkeypatch.setattr("app.services.llm.client",
                            lambda: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
        return asyncio.run(real_asks_ask([], maybe, [maybe]))

    async def good():
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"1": ["rate"]}'))])

    async def odd():
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="sorry"))])

    async def down():
        raise RuntimeError("no internet")

    async def slow():
        await asyncio.sleep(5)

    assert use(good) == {maybe: frozenset({RATE})}
    assert use(odd) is None and use(down) is None
    monkeypatch.setattr(ask_reader, "TIMEOUT_SEC", 0.05)
    started = time.perf_counter()
    assert use(slow) is None and time.perf_counter() - started < 2  # the customer doesn't wait for it


def test_a_kit_they_turn_down_is_no_kit():
    assert asked_for("sample नहीं चाहिए, main pouch की cost जाननी है") == {RATE}
    assert asked_for("samples नहीं चाहिए मुझे, अब rate और delivery बताओ") == {RATE, DATE}
    assert not asked_for("sample kit चाहिए, rate बताओ")


def test_the_kit_s_199_is_a_whole_number():
    assert asked_for("1990 में शुरू हुई company है हमारी, rate बताओ") == {RATE}
    assert not asked_for("199 में क्या rate पड़ेगा?")


def test_long_lines_are_read_quickly():
    """The patterns run several times in every reply."""
    words = "rate delivery pouch कब तक बताओ number design भेजूँ कितने का पड़ेगा confirm करो और जल्दी से मुझे 10 तारीख में मिल जाएगा माल".split()
    for n, text in enumerate((" ".join(words * 12), ", ".join(words * 12), " ".join(reversed(words * 12)), "rate " + "और " * 250 + "?",
                              "pouch " * 250, "10 January तक " + "माल " * 250, "design " + "वाला " * 250 + "कहाँ")):
        started = time.perf_counter()
        for rx in (asked_for, may_ask, hands_over):
            rx.__wrapped__(text)
        assert time.perf_counter() - started < 0.5, n


def test_each_thing_counts_on_its_own_and_once_per_turn():
    h = [_h("नमस्ते!"), _c("rate बताओ"), _c("जल्दी rate बताओ"), _h(EXPERT), _c("delivery कब होगी?"), _h("आम तौर पर पच्चीस दिन।")]
    assert look(h, "rate क्या है?") == Pressing(frozenset({RATE}), frozenset(), False, 0, False)  # the second time
    h += [_c("rate क्या है?"), _h(EXPERT)]
    assert look(h, "rate बता दो").again == {RATE} and look(h, "delivery कब होगी?").again == frozenset()
    both = look(h, "rate और delivery बताओ")
    assert both.asks == {RATE, DATE} and both.again == {RATE}
    # two lines in a row before she answers: one time
    assert look([*h[:4], _c("rate बोलो")], "rate बताओ").again == frozenset()
    assert look(h, "ठीक है") == Pressing(frozenset(), frozenset(), False, 0, False)


def test_a_price_right_after_the_sample_kit_is_the_kits():
    kit = _h("हमारा sample kit free है, बस ₹199 shipping charge लगता है।")
    assert look([kit], "कितने का पड़ेगा?").asks == frozenset() and look([kit], "तो rate बता दो").asks == frozenset()
    assert look([kit], "pouch कितने का पड़ेगा?").asks == {RATE}
    assert look([kit, _c("अच्छा"), _h("जी।")], "rate बता दो").asks == {RATE}


def test_the_steps():
    again = Pressing(frozenset({RATE}), frozenset({RATE}), False, 0, False)
    assert step(again._replace(again=frozenset()), new=False) == ""
    assert step(again, new=False) == step(again, new=True) == "closing"
    closed = again._replace(closed=True)
    assert step(closed, new=False) == "short" and step(closed, new=True) == ""
    assert step(closed._replace(asks=frozenset({RATE, DATE})), new=False) == ""  # (the date for the first time)
    assert step(closed._replace(shorts=1, last_short=True), new=False) == "goodbye"
    assert step(closed._replace(shorts=1), new=False) == "short"                 # they said something else in between
    assert step(closed._replace(shorts=2), new=False) == "goodbye"
    assert step(closed._replace(shorts=1, last_short=True), new=True) == ""


def test_what_she_has_said_is_read_from_the_call():
    h = [x for _ in range(2) for x in (_c("rate बताओ"), _h(EXPERT))] + [_c("rate बताओ"), _h(CLOSING[0])]
    assert look(h, "rate बताओ") == Pressing(frozenset({RATE}), frozenset({RATE}), True, 0, False, True)
    h += [_c("rate बताओ"), _h(SHORT[0])]
    assert look(h, "rate बताओ")[2:] == (True, 1, True, True)
    h += [_c("zip लगेगी?"), _h("जी, zip लग जाएगी।")]
    assert look(h, "rate बताओ")[2:] == (True, 1, False, True)
    # cut off after its first words it counts, before them it doesn't
    assert look([_h("ठीक है जी, मैंने आपकी requirement और urgency note कर दी है…")], "").closed
    assert not look([_h("ठीक है जी, मैंने आपकी…")], "").closed
    assert not look([_h(SHORT[0])], "").shorts  # only after the closing message
    for line in (*CLOSING, *CLOSING_NO_CALL):
        assert look([_h(line)], "").closed and not look([_h(line)], "").last_short
    for line in (*SHORT, *SHORT_NO_CALL):
        assert look([_h(CLOSING[1]), _c("x"), _h(line)], "")[2:] == (True, 1, True, True)


def test_her_questions_come_back_for_another_product_or_when_they_ask_for_them():
    seeds = [_h("नमस्ते!"), _c("मिर्ची के लिए pouch चाहिए"), *_asked(2)[1:], _c("rate बताओ"), _h(CLOSING[0])]
    for same in ("ठीक है", "मिर्ची का rate बताओ", "उसमें zip लगेगी?", "नहीं, कोई और product नहीं है", "rate बताओ"):
        assert look(seeds, same).quiet and pressed(seeds, same).quiet, same
    for more in ("हाँ, हल्दी के लिए भी चाहिए", "हाँ, मेरा एक और product है", "आपको और क्या details चाहिए?"):
        assert not look(seeds, more).quiet and not pressed(seeds, more).quiet, more
        assert not look([*seeds, _c(more), _h("जी।")], "ठीक है").quiet, more  # and it stays that way
        assert look([*seeds, _c(more), _h("जी।")], "ठीक है").closed, more     # the closing message is still said once
    # before the closing message it means nothing
    early = [seeds[0], _c("मेरा एक और product है"), *seeds[1:]]
    assert look(early, "ठीक है").quiet
    assert not look(seeds[:4], "ठीक है").quiet
    notes = "\n".join(_notes(CFG, seeds, "हाँ, हल्दी के लिए भी चाहिए, standup pouch, पाँच हज़ार pieces"))
    assert "Not asked or not answered yet" in notes


def test_another_product():
    earlier = ["मिर्ची के लिए pouch चाहिए", "हल्दी भी है"]
    for said in ("धनिया के लिए भी", "एक और product है मेरा", "we have another product", "दूसरा product tea है"):
        assert another_product(said, earlier), said
    for said in ("मिर्ची का rate", "हल्दी और मिर्ची", "और कोई product नहीं है", "ठीक है", "we don't have any other product"):
        assert not another_product(said, earlier), said


# ---------------------------------------------------------------- her lines
def test_her_lines_are_the_users_words():
    assert CLOSING[0] == ("ठीक है जी, मैंने आपकी requirement और urgency note कर दी है, और मैं जल्द ही हमारे team expert को दे दूँगी। "
                          "इसके आगे बताइए, आपकी कोई और need है?")
    for closing in (*CLOSING, *CLOSING_NO_CALL):
        assert asks_anything_else(closing) and nothing_more("नहीं, बस")  # a no to it lets the call end
    for line in (*SHORT, *SHORT_NO_CALL):
        assert left_open(line) and "?" not in line and not is_goodbye(line)
    for line in (*GOODBYE, *GOODBYE_NO_CALL):
        assert is_goodbye(_her_sentences(line)[-1]) and "?" not in line
    # nothing about our team or expert for a quantity under our minimum, and never a price, a date or a day
    for pair in (CLOSING_NO_CALL, SHORT_NO_CALL, GOODBYE_NO_CALL):
        assert not any(w in " ".join(pair).lower() for w in ("expert", "team", "contact", "call"))
    for what in ("closing", "short", "goodbye"):
        for english in (False, True):
            assert pressing.line_for(what, english, False) != pressing.line_for(what, english, True)
            assert not any(c.isdigit() for c in pressing.line_for(what, english, False))
    assert pressing.line_for("short", True, False) == SHORT[1] and pressing.line_for("closing", False, True) == CLOSING_NO_CALL[0]


def test_the_closing_question_gets_a_calm_take():
    assert _her_sentences(CLOSING[0])[-1] == _her_sentences(CLOSING_NO_CALL[0])[-1] == QUESTION
    assert QUESTION in steady_voice.lines(CFG)


# ---------------------------------------------------------------- what else their line says
@pytest.mark.parametrize("said, again, rest", [
    ("मैंने आपको सब details दे दीं, अब rate जल्दी बताओ। मैं अभी decision लूँगा।", {RATE}, ""),
    ("इतने सवाल क्यों, सीधा rate बताओ", {RATE}, ""),
    ("ये कोई बात हुई? कोई call क्यों नहीं आया? मैं design भेजना चाहता हूँ, नंबर दो।", {SEND}, "कोई call क्यों नहीं आया?"),
    ("rate बताओ, और उसमें zip लगेगी?", {RATE}, "और उसमें zip लगेगी?"),
    ("foil होगा? और rate बताओ", {RATE}, "foil होगा?"),
    ("rate और delivery confirm करो, season आने वाला है", {RATE}, "rate और delivery confirm करो"),  # the date is new
    ("rate और delivery confirm करो, season आने वाला है", {RATE, DATE}, ""),
    ("एक सौ gram का pouch चाहिए. Aapne कितना rate बताया था उस size का? Wo rate confirm करो", {RATE}, "एक सौ gram का pouch चाहिए"),
    ("Tell me the price. Can you print in gold?", {RATE}, "Can you print in gold?"),
    ("1,000 pieces चाहिए, rate बताओ", {RATE}, "1,000 pieces चाहिए")])
def test_the_rest_of_their_line(said, again, rest):
    assert rest_of(said, frozenset(again)) == rest


def test_the_rest_when_only_the_ai_knows_what_they_ask():
    said = f"{_maybe(RATE)} और उसमें zip लगेगी?"
    assert _maybe(RATE).rstrip("?") in rest_of(said, frozenset({RATE}))
    assert rest_of(said, frozenset({RATE}), frozenset({RATE})) == "और उसमें zip लगेगी?"
    assert rest_of("क्या लोगे?", frozenset({RATE}), frozenset({RATE})) == ""


def test_whether_the_line_says_more():
    earlier = ["भिंडी के बीज के लिए ढाई सौ ग्राम के pouch चाहिए", "center seal pouch चाहिए"]
    for same in ("एक बार rate बता दो", "अब rate बताओ, जल्दी करो", "मैंने सब बता दिया, rate और delivery confirm करो", "मुझे देर नहीं करनी, rate दो",
                 "भिंडी के बीज का rate बताओ", "I already told you everything, tell me the price now"):
        assert not says_more(same, earlier), same
    for more in ("kraft paper वाले का rate बताओ", "पचास हज़ार का rate बताओ", "5000 का rate बताओ", "rate बताओ और payment कैसे होगा"):
        assert says_more(more, earlier), more


def test_tired_of_questions_and_what_do_you_need():
    for said in ("इतने सवाल क्यों, सीधा rate बताओ", "सवाल पे सवाल कर रही हो", "itne sawaal mat karo", "why so many questions?"):
        assert tired_of_questions(said), said
    # ("again?" is a complaint about one question: she says sorry and asks the next one)
    for said in ("मेरा एक सवाल है", "कितने designs बना सकते हो?", "rate बताओ", "बार-बार क्यों पूछ रही हो", "आप मुझे फिर से कैसे पूछ सकते हैं"):
        assert not tired_of_questions(said), said
    for said in ("आपको और क्या details चाहिए?", "और क्या जानकारी चाहिए आपको?", "What else do you need from me?", "आपको कुछ और पूछना है क्या?"):
        assert asks_what_we_need(said), said
    for said in ("मुझे और कुछ पूछना है", "मुझे क्या details मिलेंगी?", "आपको मेरा number कहाँ से मिला?", "ठीक है"):
        assert not asks_what_we_need(said), said


# ---------------------------------------------------------------- her sentences
@pytest.mark.parametrize("said, about", [
    (EXPERT, {RATE}), (STEP, {RATE}), ("delivery date और exact rate हमारी team confirm करेगी।", {RATE, DATE}),
    ("turnaround time fast होता है, लेकिन exact delivery date हमारी team आपके order देखकर बताएगी।", {DATE}),
    ("हमारी team आपको WhatsApp पर design भेजने के लिए contact करेगी और number share करेगी।", {SEND}),
    ("The exact rate depends on the size, so our expert will share it.", {RATE}),
    # the kit, another topic, a question, our team without an answer
    ("sample kit की delivery date हमारी team बता देगी।", set()), ("sample kit की details हमारी team आपको WhatsApp पर भेज देगी।", set()),
    ("Exact size हमारे expert बता देंगे।", set()),
    ("क्या हमारी team आपको rate बता दे?", set()), ("हमारी team आपसे contact करेगी।", set()), ("Rate आपकी quantity पर depend करता है।", set())])
def test_what_a_sentence_of_hers_leaves_to_our_expert(said, about):
    assert hands_over(said) == about


def test_it_is_not_added_to_every_reply():
    again = "वैसे, exact rate हमारी team आपको बता देगी।"
    assert said_before(again, [EXPERT], ["जी, zip लग जाएगी।"], "zip लगेगी?")
    assert not said_before(again, [], [], "zip लगेगी?")                           # the first time
    assert not said_before(again, [EXPERT], [], "और rate का क्या?")                # they ask about it
    for touches in ("कुछ discount मिलेगा?", "कितने पैसे लगेंगे", "payment कैसे होगा?", "इससे सस्ता नहीं होगा?", "थोड़ा कम करो"):
        assert not said_before(again, [EXPERT], ["जी।"], touches), touches
    date = "Delivery date हमारी team confirm करेगी।"
    assert said_before(date, [date], ["जी।"], "zip लगेगी?") and not said_before(date, [date], ["जी।"], "मुझे जल्दी चाहिए")
    assert not said_before(date, [EXPERT], ["जी।"], "zip लगेगी?")                  # another thing
    assert not said_before("जी, zip लग जाएगी।", [EXPERT], [], "zip लगेगी?")
    # twice in one reply; and about what they ask for again, once the reply says something else
    assert said_before(again, [], [EXPERT], "rate बताओ")
    assert said_before(again, [EXPERT], ["जी, zip लगेगी।"], "zip लगेगी? और rate बताओ", again=frozenset({RATE}))
    assert not said_before(again, [EXPERT], [], "zip लगेगी? और rate बताओ", again=frozenset({RATE}))


def test_the_second_answer_is_in_other_words():
    first = [EXPERT]
    nearly = "जी, exact rate हमारे expert आपकी quantity देखकर बता देंगे।"
    assert other_words(nearly, first, False) == OTHER_WORDS[frozenset({RATE})][0]
    assert other_words(nearly, [], False) is None
    assert other_words("Rate आपके printing colours पर भी depend करता है, वो हमारी team final करेगी।", first, False) is None  # already others
    assert other_words(nearly, [*first, OTHER_WORDS[frozenset({RATE})][0]], False) is None  # (only once)
    assert other_words("Our expert will share the exact rate.", ["Our expert will share the exact rate soon."], True) \
        == OTHER_WORDS[frozenset({RATE})][1]
    both = "Rate और delivery date हमारी team confirm करेगी।"
    assert other_words(both, [both], False) == OTHER_WORDS[frozenset({RATE, DATE})][0]
    assert other_words("Exact size हमारे expert बता देंगे।", ["Exact size हमारे expert बता देंगे।"], False) is None
    for about, pair in OTHER_WORDS.items():
        for line in pair:
            assert hands_over(line) == about and "?" not in line and not any(c.isdigit() for c in line), line
            assert not gives_next_step(line) or about == {SEND}


# ---------------------------------------------------------------- what their line gets
def _asked(times: int, *more: dict, said: str = "rate बताओ") -> list[dict]:
    return [_h("नमस्ते!"), *(x for _ in range(times) for x in (_c(said), _h(EXPERT))), *more]


def test_the_third_ask_gets_the_closing_message():
    assert pressed(_asked(1), "rate बताओ") == Pressed() == pressed(_asked(5), "ठीक है")
    got = pressed(_asked(2), "इतने सवाल क्यों, सीधा rate बताओ")
    assert got == Pressed("closing", False, "", True, frozenset({RATE})) and got.alone
    asks_more = pressed(_asked(2), "rate बताओ, और उसमें zip लगेगी?")
    assert asks_more == Pressed("closing", True, "और उसमें zip लगेगी?", True, frozenset({RATE})) and not asks_more.alone
    # the date for the first time, a quantity or another type: the AI answers that, the closing message comes after it
    for more in ("rate और delivery confirm करो", "तीन सौ pieces चाहिए, rate बताओ", "spout pouch चाहिए, उसका rate बताओ"):
        assert pressed(_asked(2), more)[:2] == ("closing", True), more
    assert pressed(_asked(2), "मैंने सब बता दिया, rate बताओ").alone


def test_after_the_closing_message():
    h = [*_asked(2), _c("rate बताओ"), _h(CLOSING[0])]
    assert pressed(h, "ठीक है") == Pressed(quiet=True)
    assert pressed(h, "rate बताओ, जल्दी") == Pressed("short", quiet=True, again=frozenset({RATE}))
    new = pressed(h, "zip लगेगी? और rate बताओ")
    assert new == Pressed("", True, "zip लगेगी?", True, frozenset({RATE})) and not new.alone
    for more in ("पचास हज़ार pieces का rate बताओ", "rate बताओ, kraft paper वाले का"):
        assert pressed(h, more)[:2] == ("", True), more
    h += [_c("rate बताओ"), _h(SHORT[0])]
    assert pressed(h, "rate बताओ").step == "goodbye"
    assert pressed(h, "delivery कब होगी?") == Pressed(quiet=True)  # the first time
    h += [_c("zip लगेगी?"), _h("जी, zip लग जाएगी।")]
    assert pressed(h, "rate बताओ").step == "short"
    h += [_c("rate बताओ"), _h(SHORT[0]), _c("foil होगा?"), _h("जी, foil layer हो सकती है।")]
    assert pressed(h, "rate बताओ").step == "goodbye"


@pytest.mark.parametrize("said", [
    "rate बताओ नहीं तो phone रखता हूँ", "rate बताओ नहीं तो call काट दीजिए", "अभी busy हूँ, बाद में rate बताना", "अभी busy हूँ, rate बताओ बाद में call करना", "मुझे call मत करो, rate बताओ",
    "rate बताओ या अपने manager से बात करवाओ", "हमें नहीं चाहिए, rate बताओ तो भी नहीं चाहिए", "मेरा number delete कर दो, और rate बताओ",
    "rate बताओ in english please speak english", "rate बताओ, मुझे call करवा दो",
    "rate बताओ, वैसे मुझे आपसे कुछ भी लेने की ज़रूरत ही नहीं पड़ती"])  # (may be a no: the AI reads that one first)
def test_everybody_else_gets_her_usual_reply(said):
    assert asked_for(said) and pressed(_asked(2), said) == Pressed()


def test_not_after_no_calls_nor_for_a_product_we_refuse():
    assert pressed(_asked(2), "rate बताओ", no_calls=True) == Pressed()
    gutka = [_c("गुटका के लिए pouch चाहिए"), _h("माफ़ कीजिए, गुटका की packaging हम नहीं बनाते।"), *_asked(2)]
    assert pressed(gutka, "rate बताओ") == Pressed()


def test_what_only_the_notes_know_is_new():
    h, said = _asked(2), "वो जो हमारी मौसी वाली चीज़ है ना उसका rate बताओ"
    assert pressed(h, said).alone
    here = Memory({"type": Known("told", "मौसी वाली", 3)}, 3)
    assert pressed(h, said, here)[:2] == ("closing", True)
    assert pressed(h, said, Memory({"type": Known("told", "मौसी वाली", 1)}, 3)).alone  # (known before this line)
    closed = [*h, _c("rate बताओ"), _h(CLOSING[0])]
    assert pressed(closed, "rate बताओ").step == "short"
    assert pressed(closed, "rate बताओ", Memory({"size": Known("told", "x", 4)}, 4)).step == ""


# ---------------------------------------------------------------- her notes
def test_her_notes_when_they_ask_for_something_else_too():
    h = _asked(2)
    notes = _notes(CFG, h, "rate बताओ, और उसमें zip लगेगी?")
    assert notes[-1] == pressed_note({RATE}, "और उसमें zip लगेगी?") and HAND_OVER_NOTE not in notes
    assert "zip लगेगी?" in notes[-1] and "must NOT contain a question mark" in notes[-1] and "the rate" in notes[-1]
    assert HAND_OVER_NOTE in _notes(CFG, _asked(1), "rate बताओ, और उसमें zip लगेगी?")  # the second time: as usual
    closed = [*h, _c("rate बताओ"), _h(CLOSING[0])]
    told = _notes(CFG, closed, "मैंने सब बता दिया, rate बताओ। zip लगेगी?")
    assert told[-1] == pressed_note({RATE}, "zip लगेगी?") and TOLD_YOU_NOTE not in told  # (no sorry and no question)
    assert TOLD_YOU_NOTE in _notes(CFG, closed, "मैंने सब बता दिया पहले ही")
    many = pressed_note({RATE, DATE, SEND}, "")
    assert "the rate and the delivery date and a number or where to send their design" in many and '("' not in many


def test_after_the_closing_message_none_of_her_questions():
    said = "standup pouch चाहिए, पाँच हज़ार pieces"
    closed = [*_asked(2), _c("rate बताओ"), _h(CLOSING[0])]
    open_notes, closed_notes = "\n".join(_notes(CFG, _asked(2), said)), "\n".join(_notes(CFG, closed, said))
    assert "Not asked or not answered yet" in open_notes and "Not asked or not answered yet" not in closed_notes
    assert "Every one of your questions is settled" in closed_notes
    for asks in ("आपको और क्या details चाहिए मुझसे?", "What else do you need from me?"):  # her next question answers it
        assert "Not asked or not answered yet" in "\n".join(_notes(CFG, [*closed, _c(said), _h("जी।")], asks)), asks


def test_no_question_for_somebody_tired_of_them():
    said = "standup pouch चाहिए, पाँच हज़ार pieces"
    assert "Not asked or not answered yet" in "\n".join(_notes(CFG, [_h("नमस्ते!")], said))
    assert "Not asked or not answered yet" not in "\n".join(_notes(CFG, [_h("नमस्ते!")], f"{said}, इतने सवाल मत पूछो"))


# ---------------------------------------------------------------- whole calls
def _call(monkeypatch, phone: str, replies: list[str], lines: list[str], *, wait_end: bool = False, **cfg):
    """(the session, the AI's requests, what she said after the greeting): some lines are answered without the AI."""
    cfg = {"qualification_questions": CFG["qualification_questions"], "kb_moq_orders": MOQ_TEXT, **cfg}

    async def scenario():
        llm = ScriptedLLM(replies)
        s, t = await _session(phone, llm, monkeypatch, **cfg)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        for n, said in enumerate(lines, 2):
            await FakeSTT.instances[-1].say(said)
            await _wait(lambda: s.ending or (len(_agent_lines(t)) >= n and s.state == "listening"))
        if wait_end:
            await _wait(lambda: s.ending)
        await asyncio.sleep(0.1)
        run.cancel()
        return s, llm, t

    s, llm, t = asyncio.run(scenario())
    return s, llm.calls, _agent_lines(t)[1:]


FIRST = "मैं Mahesh, Chaudhary Beej Bhandar, Hisar से। भिंडी के बीज के लिए center seal pouch चाहिए, चालीस हज़ार pieces। rate क्या है?"


def test_the_seed_dealers_call(monkeypatch):
    read = []
    monkeypatch.setattr(order_reader, "ask", lambda *a: read.append(a) or asyncio.sleep(0))
    monkeypatch.setattr(line_reader, "read", lambda *a, **k: read.append(a) or asyncio.sleep(0))
    s, calls, said = _call(monkeypatch, "+919481103001", [
        EXPERT, "जी, exact rate हमारे expert आपकी quantity देखकर बता देंगे।"], [
        FIRST, "इतने सवाल क्यों, सीधा rate बताओ", "मैंने सब बता दिया, अब rate बताओ", "अब rate बताओ, जल्दी करो", "rate बोलो पहले"],
        wait_end=True)
    assert said == [EXPERT, OTHER_WORDS[frozenset({RATE})][0], CLOSING[0], SHORT[0], GOODBYE[0]]
    assert len(calls) == 2 and s.end_reason == "agent_ended"
    assert len(read) <= 3  # only for the first two lines
    assert [(e["kind"], e["said"]) for e in s.guard_events][1:] == [
        ("kept_asking", "closing"), ("kept_asking", "short"), ("kept_asking", "goodbye")]
    assert [m["content"] for m in s.history if m["role"] == "assistant"][1:] == said
    assert FakeTTSStream.sentences[-2:] == _her_sentences(GOODBYE[0])
    assert {"same_answer", "repeated_handover"} <= set(STOPPED_LINES) and {e["said"] for e in s.guard_events[1:]} == set(KEPT_ASKING)


@pytest.mark.parametrize("phone, found, third", [
    ("+919481103021", {RATE}, CLOSING[0]), ("+919481103022", set(), "जी, बताइए।"), ("+919481103023", None, "जी, बताइए।")])
def test_a_third_ask_in_other_words(monkeypatch, phone, found, third):
    """The AI reads the line only now, when it can be the third ask. Without its answer the patterns decide."""
    maybe, read = _maybe(RATE), []

    async def ask(history, text, lines):
        read.append((len([m for m in history if m["role"] == "user"]), text, lines))
        return None if found is None else {said: frozenset(found) for said in lines}

    monkeypatch.setattr(ask_reader, "ask", ask)
    s, calls, said = _call(monkeypatch, phone, [
        EXPERT, OTHER_WORDS[frozenset({RATE})][0], "जी, बताइए।", "जी।"], [FIRST, "सीधा rate बताओ", maybe])
    assert read == [(2, maybe, [maybe])] and said[2] == third
    assert len(calls) == (2 if found else 3)


def test_something_new_is_always_answered(monkeypatch):
    s, calls, said = _call(monkeypatch, "+919481103002", [
        EXPERT, OTHER_WORDS[frozenset({RATE})][0], "जी, zip लग जाएगी। Exact rate हमारे expert बता देंगे।",
        "जी, foil layer हो सकती है। वैसे rate हमारी team बता देगी। आपको कितने designs चाहिए?", "जी बिल्कुल, matte finish हो जाएगी।"], [
        FIRST, "सीधा rate बताओ", "rate बताओ, और उसमें zip लगेगी?", "foil भी होगा क्या? और rate बताओ", "matte finish हो जाएगी?"])
    assert said[2] == f"जी, zip लग जाएगी। {CLOSING[0]}"    # the answer first, nothing about the rate
    assert said[3] == "जी, foil layer हो सकती है।"           # and after it none of her questions
    assert said[4] == "जी बिल्कुल, matte finish हो जाएगी।"
    assert len(calls) == 5 and not s.ending
    assert calls[2][-1]["content"] == pressed_note({RATE}, "और उसमें zip लगेगी?")
    assert calls[3][-1]["content"] == pressed_note({RATE}, "foil भी होगा क्या?")


def test_no_second_question_before_the_closing_message(monkeypatch):
    s, calls, said = _call(monkeypatch, "+919481103003", [
        EXPERT, OTHER_WORDS[frozenset({RATE})][0], "जी, zip लग जाएगी। Zip कैसी चाहिए आपको?", ], [
        FIRST, "सीधा rate बताओ", "rate बताओ, और उसमें zip लगेगी?", "अब rate बताओ"])
    assert said[2:] == ["जी, zip लग जाएगी। Zip कैसी चाहिए आपको?", CLOSING[0]] and len(calls) == 3


def test_a_no_to_the_closing_question_lets_them_go(monkeypatch):
    bye = "ठीक है जी, आपका time देने के लिए thank you!"
    s, calls, said = _call(monkeypatch, "+919481103004", [EXPERT, OTHER_WORDS[frozenset({RATE})][0], f"{bye} [END_CALL]"],
                           [FIRST, "सीधा rate बताओ", "अब rate बताओ", "नहीं, बस"], wait_end=True)
    assert said == [EXPERT, OTHER_WORDS[frozenset({RATE})][0], CLOSING[0], bye] and s.end_reason == "agent_ended"


def test_a_quantity_under_our_minimum_gets_no_promise_of_a_call(monkeypatch):
    few = "नमकीन के लिए standup pouch चाहिए, सिर्फ़ तीन सौ pieces। rate क्या है?"
    s, calls, said = _call(monkeypatch, "+919481103005", ["माफ़ कीजिए, हमारा minimum एक हज़ार pieces per design है।"] * 2, [
        few, "वो ठीक है, rate बताओ", "अब rate बताओ", "rate बताओ ना", "rate बताओ"], wait_end=True)
    assert said[2:] == [CLOSING_NO_CALL[0], SHORT_NO_CALL[0], GOODBYE_NO_CALL[0]] and s.end_reason == "agent_ended"


def test_an_english_caller(monkeypatch):
    s, calls, said = _call(monkeypatch, "+919481103006", [
        "Sure, we can talk in English.", "The exact rate comes from our expert.", "Our expert will share the exact rate with you."], [
        "Can you speak in English please?", "We need coffee pouches, what is the price?", "Please tell me the price",
        "Just tell me the price", "What is the price?"])
    assert said[-2:] == [CLOSING[1], SHORT[1]] and len(calls) == 3


def test_it_is_not_repeated_in_replies_about_something_else(monkeypatch):
    s, calls, said = _call(monkeypatch, "+919481103007", [
        EXPERT, "जी, zip लग जाएगी। Exact rate हमारे expert बता देंगे।", "Exact rate हमारे expert बता देंगे।"],
        [FIRST, "उसमें zip लगेगी?", "हमारा काम Hisar में है"])
    assert said[1] == "जी, zip लग जाएगी।"
    assert "expert" not in said[2] and said[2]      # (a reply is never empty)
    assert [e["kind"] for e in s.guard_events] == ["repeated_handover"] * 2


def test_not_right_before_the_closing_message_either(monkeypatch):
    s, calls, said = _call(monkeypatch, "+919481103012", [
        EXPERT, OTHER_WORDS[frozenset({RATE})][0], "Rate तो हमारे expert ही बता पाएँगे। जी, zip लग जाएगी।"],
        [FIRST, "सीधा rate बताओ", "rate बताओ, और उसमें zip लगेगी?"])
    assert said[2] == f"जी, zip लग जाएगी। {CLOSING[0]}"


def test_a_failure_before_the_reply_still_gets_the_apology(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.services.session.pressed", broken)
    s, calls, said = _call(monkeypatch, "+919481103013", ["जी।"], [FIRST])
    assert len(said) == 1 and said[0] != "जी।" and s.state == "listening"


def test_the_first_sentence_of_an_answer_stays(monkeypatch):
    again = "Exact rate हमारी team आपको बता देगी।"
    s, calls, said = _call(monkeypatch, "+919481103008", [EXPERT, again], [FIRST, "उसमें zip लगेगी?"])
    assert said == [EXPERT, again]  # an odd answer, but never none


def test_no_early_reply_and_no_filler_before_our_own_line(monkeypatch):
    monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)
    fillers = []
    monkeypatch.setattr(CallSession, "_maybe_filler", lambda self, turn, text="": fillers.append(text) or asyncio.sleep(0))
    s, calls, said = _call(monkeypatch, "+919481103009", [EXPERT, OTHER_WORDS[frozenset({RATE})][0], "जी।", "जी।"],
                           [FIRST, "सीधा rate बताओ", "अब rate बताओ", "अब rate बताओ"])
    assert said[-2:] == [CLOSING[0], SHORT[0]] and fillers == [FIRST, "सीधा rate बताओ"]
    assert [c[-1]["role"] for c in calls] == ["system"] * 2  # one request each for the first two lines, early or not


def test_an_early_reply_to_other_words_is_dropped(monkeypatch):
    """The partial said something else ("अब zip"), the final words are the third ask: the early reply isn't used."""
    stopped = []

    class Early:
        key, history_len, notes, error, ahead = "अब zip", 99, (), None, False

        def cancel(self):
            stopped.append(1)

    async def scenario():
        llm = ScriptedLLM(["जी, zip लग जाएगी।"])
        s, t = await _session("+919481103010", llm, monkeypatch)
        s.history += _asked(2)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        s.history[:] = _asked(2)
        s._prefetch = Early()
        await FakeSTT.instances[-1].say("अब rate बताओ", partial_first=False)
        await _wait(lambda: len(_agent_lines(t)) >= 2 and s.state == "listening")
        run.cancel()
        return _agent_lines(t)[-1], llm.calls

    said, calls = asyncio.run(scenario())
    assert said == CLOSING[0] and stopped and not calls
