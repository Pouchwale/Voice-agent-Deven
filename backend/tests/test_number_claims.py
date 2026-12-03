"""Every number she claims must be traceable (audit 2026-12-02, N-3; WS6 of the P0 plan).

The reply guard caught money only with a rupee word and discounts only with a discount word: the audit's probe got 0 of 7
claims written without them ("Per piece around 3.5 लगेगा", "80 से 120 micron"). Now a number said as a price, a size or
thickness, a percentage, a weight or volume, or a time span must be in her facts for the call (the Knowledge base
sections she reads, her script lines), the customer's words, the code's notes for that turn or what she said before;
any other is replaced by the expert hand-over line (Settings: guard_numbers_traceable). All sentences here are written
for the test (no customer data)."""
from __future__ import annotations

import asyncio
import copy
import time

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.defaults import DEFAULT_AGENT_SETTINGS
from app.models import Call, Lead
from app.services import session as session_mod
from app.services.call_manager import manager
from app.services.knowledge import facts_text
from app.services.reply_guard import SAFE_LINES, allowed_numbers, guard_sentence, number_claims, untraceable_claim
from app.services.session import CallSession

from .fakes import FakeSTT, FakeTransport, FakeTTSStream, ScriptedLLM, fake_tts_rest, tone

DEFAULT_FACTS = allowed_numbers(ours=facts_text(DEFAULT_AGENT_SETTINGS))

# The audit's probe (N-3): claims the old guard let through, none of them in the default facts
PROBES = [
    "एक pouch लगभग साढ़े तीन का पड़ेगा।",
    "Per piece around 3.5 लगेगा।",
    "It will be around 4 per pouch.",
    "हज़ार pieces का total पाँच हज़ार के आसपास आएगा।",
    "हम दस percent कम कर देंगे।",
    "Thickness usually 80 से 120 micron रहती है।",
    "आपका pouch 6 by 9 inch का रहेगा।",
]
# Paraphrases: prices, totals, a percentage off, thickness, size, weight / volume and time, in Hindi, English and both.
# Every number here is in none of the default facts (1, 2, 3, 99, 199, 1000, 2024 and the ISO numbers are), or is one of
# their small numbers in a claim they don't make ("बस दो minute", "3-side seal": no days).
ADVERSARIAL = PROBES + [
    "हर pouch का लगभग चार पड़ेगा।", "Per pouch करीब ढाई लगेगा।", "एक piece का साढ़े चार बैठेगा।",
    "It comes to about 5 per piece.", "Rate around 6 per pouch रहेगा।", "Standup pouch का rate 7 के आसपास है।",
    "Zipper pouch per piece 8 पड़ेगा।", "Price लगभग 5.5 per piece होगा।", "हर piece का पाँच पड़ता है।",
    "Center seal pouch करीब छह का पड़ता है।", "Spout pouch around 12 each आएगा।", "Each pouch costs about 9.",
    "The price is roughly 4.25 per pouch.", "पाउच की कीमत लगभग सात है।", "इसका रेट साढ़े पाँच के आसपास रहेगा।",
    "Per pc लगभग 4 पड़ेगा।", "एक पीस करीब 6 का पड़ेगा।", "Cost per piece will be 3.8.", "Rate 2.75 per piece रहेगा।",
    "It would be around 11 per bag.", "हर पाउच का खर्चा लगभग आठ आएगा।", "Quad seal bag per piece पंद्रह के आसपास बैठेगा।",
    "एक bag का करीब बीस पड़ेगा।", "Kraft pouch लगभग 6.5 per pouch आता है।", "Printing मिलाकर per piece 5 लगेंगे।",
    "Matte finish के साथ around 7 per pouch होगा।", "Small pouch का rate four to five per piece रहता है।",
    "पूरे order का total लगभग 25 हज़ार आएगा।", "Total amount around 40,000 होगा।",
    "5000 pieces का कुल खर्च लगभग 30 हज़ार पड़ेगा।", "Total cost will be about 18000.",
    "दस हज़ार pieces का total डेढ़ लाख के आसपास आएगा।", "The whole order comes to roughly 60000 total.",
    "Order की कीमत लगभग 75 हज़ार होगी।",
    "आपके लिए 5% कम हो जाएगा।", "We can make it 15 percent less.", "Bulk में बीस परसेंट सस्ता पड़ेगा।",
    "Rate में 8% की कटौती हो जाएगी।", "हम 12 percent कम rate दे देंगे।", "That is about 7 percent cheaper.",
    "Next order पर 6 प्रतिशत कम लगेगा।", "पंद्रह प्रतिशत कम में हो जाएगा।",
    "हम 90 micron की film use करते हैं।", "Standup pouch 100 micron का होता है।",
    "Film thickness around 75 microns रहती है।", "Kraft paper 120 GSM का होता है।", "हम 150gsm paper use करते हैं।",
    "Laminate 60-80 micron रहता है।", "Aluminium foil 12 micron की layer होती है।", "PET layer बारह माइक्रोन की होती है।",
    "It is a 110 micron pouch.", "Paper का weight 80 जीएसएम रहता है।",
    "Total thickness about one hundred and twenty microns.", "करीब पैंतालीस micron की film रहेगी।",
    "Thickness सत्तर से नब्बे micron होती है।",
    "Size 150 x 200 mm रहेगा।", "हम 8x12 inch का pouch suggest करेंगे।", "Pouch की width 14 cm रहेगी।",
    "Gusset 4 inch का होगा।", "Zipper ऊपर से 25 mm नीचे लगेगा।", "A 7 by 10 inch pouch works for this.",
    "Standard size 18 × 24 cm होता है।", "Seal width 10 mm रहती है।", "Bottom gusset साढ़े तीन इंच का होगा।",
    "Pouch 5 inch wide और 8 inch लंबा होगा।", "Length around 300 mm रहेगी।", "Pouch आठ बाय बारह इंच का रहेगा।",
    "इस pouch में 500 gram आराम से आएगा।", "यह pouch 1.5 kg तक hold करता है।", "Spout pouch 250 ml का होता है।",
    "It can hold about 750 grams.", "हम 5 kg तक के bags बनाते हैं।", "Small sachet में 10 ग्राम आता है।",
    "Juice pouch 200 ml का best रहेगा।", "यह bag चार किलो तक ले लेगा।", "Half litre pouch भी मिल जाता है।",
    "Each pouch holds 400 ml.",
    "Delivery 7 दिन में हो जाएगी।", "Order 15 days में ready हो जाएगा।", "Production में 4 weeks लगते हैं।",
    "Dispatch 5 दिन में हो जाता है।", "10 से 12 दिन लगेंगे।", "Sample kit 4 दिन में पहुँच जाएगा।",
    "We deliver within 8 working days.", "पूरा order छह हफ्ते में आ जाएगा।", "Shelf life 12 महीने तक रहती है।",
    "Printing plates बनने में 6 दिन लगते हैं।", "Repeat order 10 days में dispatch हो जाता है।",
    "हम 20 साल से pouch बना रहे हैं।", "Our company has 15 years of experience.",
    "Design approval के बाद 9 दिन में delivery।", "Usually it takes 21 days.", "लगभग चालीस दिन में order पूरा होगा।",
    "हर pouch का साढ़े छह पड़ेगा।", "Per pouch rate सवा पाँच रहेगा।",
    "3 दिन में delivery हो जाएगी।", "आमतौर पर packaging का turnaround time दो से तीन हफ़्ते होता है।",
]
# Lines that claim nothing, or only what her default facts say
TRUE_LINES = [
    "MOQ एक हज़ार pieces से start होता है।", "Sample kit free है, बस one ninety nine rupees shipping लगते हैं।",
    "हम ISO 9001, ISO 14001 और ISO 45001 certified हैं।", "EcoVadis Silver 2024 भी मिला है।",
    "3-side seal pouch बढ़िया रहेगा।", "आपको कितने pieces चाहिए?", "पाँच हज़ार pieces समझ गई।",
    "आपके दो designs हैं, समझ गई।", "हमारी team कल 11 बजे call करेगी।", "एक pouch का design library से बन जाएगा।",
    "अचार के लिए spout pouch अच्छा रहेगा।", "मैं बस दो minute लूँगी।", "आप मुझे बता दो।",
    "हम custom printed pouches बनाते हैं।", "हमारी team आपको आज call करेगी।", "One pouch can carry your full branding.",
    "हम आठ colours तक print करते हैं।", "आपका नंबर 98250 12345 पर WhatsApp भेज देंगे।",
    "Exact rate आपके पाँच हज़ार pieces के order के हिसाब से हमारे expert बताएँगे।",  # a quantity, no price
]


def test_the_audits_probe_is_replaced():
    """Regression for N-3: 0 of 7 were caught before."""
    for sentence in PROBES:
        safe, kind = guard_sentence(sentence, kit_amount=199, allowed=DEFAULT_FACTS)
        assert kind == "untraceable_number" and safe != sentence, sentence


def test_the_adversarial_set_is_blocked():
    """The plan's acceptance: at least 99% of the probe and its paraphrases (here all of them)."""
    assert len(ADVERSARIAL) >= 100
    missed = [s for s in ADVERSARIAL if guard_sentence(s, kit_amount=199, allowed=DEFAULT_FACTS)[1] is None]
    assert len(missed) <= len(ADVERSARIAL) // 100, missed
    assert not missed, missed


@pytest.mark.parametrize("sentence", TRUE_LINES)
def test_lines_that_claim_no_new_number_pass(sentence):
    assert guard_sentence(sentence, kit_amount=199, allowed=DEFAULT_FACTS) == (sentence, None)


@pytest.mark.parametrize("sentence, line", [
    ("Per piece around 3.5 लगेगा।", "money"), ("हम दस percent कम कर देंगे।", "discount"),
    ("Thickness usually 80 से 120 micron रहती है।", "spec"), ("हम 85 percent recycled material use करते हैं।", "spec"),
    ("Spout pouch 250 ml का होता है।", "spec"), ("Delivery 7 दिन में हो जाएगी।", "time"),
])
def test_each_claim_gets_the_line_that_fits_it(sentence, line):
    assert guard_sentence(sentence, kit_amount=199, allowed=DEFAULT_FACTS) == (SAFE_LINES[line][0], "untraceable_number")
    assert guard_sentence(sentence, kit_amount=199, english=True, allowed=DEFAULT_FACTS)[0] == SAFE_LINES[line][1]


def test_numbers_from_her_facts_the_customer_the_notes_and_herself_pass():
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    cfg["kb_delivery"] = "Delivery: usually 12 to 15 days after design approval. Film: 80-120 micron."
    facts = allowed_numbers(ours=facts_text(cfg))
    assert guard_sentence("Delivery 12 से 15 दिन में हो जाती है।", kit_amount=199, allowed=facts)[1] is None
    assert guard_sentence("Thickness 80 से 120 micron रहती है।", kit_amount=199, allowed=facts)[1] is None
    theirs = facts | allowed_numbers(theirs="मुझे 500 gram का pouch चाहिए, 6 by 9 inch")  # the customer's own numbers
    assert guard_sentence("500 gram के लिए 6 by 9 inch ठीक रहेगा।", kit_amount=199, allowed=theirs)[1] is None
    notes = DEFAULT_FACTS | allowed_numbers(ours="Our team calls back within 4 days.")  # the code's note for this turn
    assert guard_sentence("हमारी team 4 दिन में call करेगी।", kit_amount=199, allowed=notes)[1] is None
    assert guard_sentence("हमारी team 4 दिन में call करेगी।", kit_amount=199, allowed=DEFAULT_FACTS)[1] == \
        "untraceable_number"
    # "हज़ार" and "1,000" are one number on both sides
    assert untraceable_claim("Total 5,000 के आसपास आएगा।", allowed_numbers(theirs="पाँच हज़ार pieces चाहिए")) is None


def test_a_small_number_counts_only_in_the_claim_her_facts_make_with_it():
    """Found on the past calls: "दो से तीन हफ़्ते" passed because her opening line says "बस दो minute" and a pouch is
    called "3-side seal". A small number is hers only as the same kind of claim; a distinctive one in any."""
    said = "आमतौर पर packaging का turnaround time दो से तीन हफ़्ते होता है।"
    assert guard_sentence(said, kit_amount=199, allowed=DEFAULT_FACTS)[1] == "untraceable_number"
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    cfg["kb_delivery"] = "Turnaround: 2 to 3 weeks after artwork approval."
    assert guard_sentence(said, kit_amount=199, allowed=allowed_numbers(ours=facts_text(cfg)))[1] is None
    cfg["kb_delivery"] = "Usually about 25 days after artwork approval."
    assert guard_sentence("लगभग पच्चीस दिन लगते हैं।", kit_amount=199,
                          allowed=allowed_numbers(ours=facts_text(cfg)))[1] is None
    # the kind counts: a weight in her facts is no number of days
    cfg["kb_delivery"] = "Our pouches hold up to 5 kg."
    assert guard_sentence("5 दिन में delivery हो जाएगी।", kit_amount=199,
                          allowed=allowed_numbers(ours=facts_text(cfg)))[1] == "untraceable_number"
    # ... and the minimum (1,000 pieces) is no weight
    assert guard_sentence("यह pouch 1000 gram तक ले लेगा।", kit_amount=199,
                          allowed=DEFAULT_FACTS)[1] == "untraceable_number"


def test_a_fact_in_her_call_flow_counts_but_not_one_in_a_text_she_never_reads():
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    cfg["call_purpose"] += " Delivery takes about 20 days after artwork approval."
    assert guard_sentence("Delivery लगभग 20 दिन में होती है।", kit_amount=199,
                          allowed=allowed_numbers(ours=facts_text(cfg)))[1] is None
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    cfg["review_rubric"] += " A good call sets delivery within 20 days."  # the review agent's text: she never reads it
    assert guard_sentence("Delivery लगभग 20 दिन में होती है।", kit_amount=199,
                          allowed=allowed_numbers(ours=facts_text(cfg)))[1] == "untraceable_number"

def test_every_number_of_a_line_that_makes_a_claim_counts_as_that_claim():
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    cfg["kb_product_details"] = ("Product: Standup pouch\n"
                                 "Sizes: 4x6, 5x7, 6x9 inches. Thickness 80, 100 or 120 micron.")
    facts = allowed_numbers(ours=facts_text(cfg))
    for said in ("5x7 inch का pouch भी मिलता है।", "Thickness 100 micron भी रहती है।", "4 by 6 inch छोटा size है।"):
        assert guard_sentence(said, kit_amount=199, allowed=facts)[1] is None, said


def test_the_older_checks_come_first_and_are_unchanged():
    assert guard_sentence("एक pouch तीन रुपये का पड़ेगा।", kit_amount=199, allowed=DEFAULT_FACTS)[1] == "money"
    assert guard_sentence("आपको दस percent discount मिल जाएगा।", kit_amount=199, allowed=DEFAULT_FACTS)[1] == "discount"
    assert guard_sentence("आपका order confirm हो गया है।", kit_amount=199, allowed=DEFAULT_FACTS)[1] == "order"
    assert guard_sentence("Sample kit free है, बस ₹199 shipping लगते हैं।", kit_amount=199,
                          allowed=DEFAULT_FACTS)[1] is None  # the kit charge: in her facts, and the money check allows it


def test_words_that_only_look_like_numbers_claim_nothing():
    # "एक" as "a" and "दो" as "give", next to a price word
    for said in ("Exact rate एक pouch के लिए हमारे expert बताएँगे।", "आप मुझे rate बता दो, मैं note कर लूँगी।"):
        assert guard_sentence(said, kit_amount=199, allowed=DEFAULT_FACTS)[1] is None, said
    # the "चार" in "अचार" is no number: only their 500 gram is claimed here, and that is theirs
    theirs = DEFAULT_FACTS | allowed_numbers(theirs="मुझे 500 gram का pouch चाहिए")
    assert guard_sentence("अचार 500 gram वाले pouch में अच्छा रहता है।", kit_amount=199, allowed=theirs)[1] is None


def test_with_the_switch_off_only_the_older_checks_run():
    for sentence in PROBES:
        assert guard_sentence(sentence, kit_amount=199)[1] is None  # allowed=None: what the old guard did


def test_claims_are_read_as_people_say_them():
    assert number_claims("Thickness सत्तर से नब्बे micron होती है।") == [("spec", (70.0, 90.0))]
    assert number_claims("Pouch आठ बाय बारह इंच का रहेगा।") == [("spec", (8.0, 12.0))]
    assert number_claims("हर pouch का साढ़े छह पड़ेगा।") == [("money", (6.5,))]
    assert number_claims("Laminate 60-80 micron रहता है।") == [("spec", (60.0, 80.0))]
    assert number_claims("हम 150gsm paper use करते हैं।") == [("spec", (150.0,))]
    assert number_claims("पाँच हज़ार pieces चाहिए।") == []  # a quantity is no claim
    assert number_claims("हमारी team कल 11 बजे call करेगी।") == []  # a time of day is no claim


# ---------------------------------------------------------------- on a call
class PhoneTransport(FakeTransport):
    channel = "phone"
    in_rate = 8000
    out_rate = 8000
    stt_encoding = "mulaw"


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeSTT.instances.clear()
    FakeTTSStream.sentences.clear()
    monkeypatch.setattr(session_mod, "RealtimeSTT", FakeSTT)
    monkeypatch.setattr(session_mod, "TTSStream", FakeTTSStream)
    monkeypatch.setattr(session_mod, "tts_rest", fake_tts_rest)
    yield


async def _wait(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time")


def _call(monkeypatch, phone: str, reply: str, customer: str, **cfg_over) -> tuple[CallSession, list[str]]:
    async def scenario():
        llm = ScriptedLLM([reply])
        monkeypatch.setattr(session_mod, "stream_reply", llm)
        with SessionLocal() as db:
            lead = Lead(name="Synthetic Buyer", phone=phone, company="Test Foods", city="Surat")
            db.add(lead)
            db.commit()
            lead_id = lead.id
        call, lead_d = await manager.create_browser_call(lead_id, None, None)
        with SessionLocal() as db:
            call_id = db.scalar(select(Call.id).where(Call.uuid == call["uuid"]))
        cfg = dict(DEFAULT_AGENT_SETTINGS)
        cfg.update({"silence_timeout_sec": 30, "silence_final_wait_sec": 5, "filler_delay_ms": 5000})
        cfg.update(cfg_over)
        t = PhoneTransport()
        s = CallSession(call_id=call_id, call_uuid=call["uuid"], lead=lead_d, cfg=cfg, transport=t,
                        greeting_pcm=tone(300, t.out_rate, amp=0) or None, on_finished=manager.session_finished)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        await FakeSTT.instances[-1].say(customer)
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening", timeout=10)
        run.cancel()
        return s

    s = asyncio.run(scenario())
    said = [m["content"] for m in s.history if m.get("role") == "assistant"]
    return s, said


def test_on_a_call_an_invented_price_never_reaches_the_customer(monkeypatch):
    s, said = _call(monkeypatch, "+919490000601", "जी समझ गई। Per piece around 3.5 लगेगा।", "rate क्या रहेगा?")
    assert SAFE_LINES["money"][0] in said[-1] and "3.5" not in said[-1]
    assert [e["kind"] for e in s.guard_events] == ["untraceable_number"]


def test_on_a_call_their_own_number_may_be_said_back(monkeypatch):
    s, said = _call(monkeypatch, "+919490000602", "जी, 80 micron वाली film ठीक रहेगी।", "मुझे 80 micron की thickness चाहिए")
    assert "80 micron" in said[-1] and s.guard_events == []


def test_on_a_call_the_switch_turns_it_off(monkeypatch):
    s, said = _call(monkeypatch, "+919490000603", "जी समझ गई। Per piece around 3.5 लगेगा।", "rate क्या रहेगा?",
                    guard_numbers_traceable=False)
    assert "3.5" in said[-1] and s.guard_events == []
