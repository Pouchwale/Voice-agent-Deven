"""The head's answers to "Data We Need (Round 2)" (2026-11-30) and what makes Tara and the review agent follow them.

What must hold:
- Questions the Knowledge base now answers (where we are, delivery days, export, colours, the whole sample kit) are no
  longer sent to "our expert"; price, GST, clients, machines, years and other missing facts still are.
- The exact address whenever a caller asks where we are (the user, 2026-12-02; it was the second ask before).
- "When will your team call / send the quote?" has one answer per call, worked out by code: today inside the team's
  working days and hours, else the next working day by name.
- "Delete my recording" is passed to the team (never "deleted"), flagged on the call; "never call me again" (judged
  over the whole call) makes the lead Do-Not-Call, and the activity log says why.
- The reply guard: no rupee amount but the kit's charge, no discount, no order claimed as confirmed.
- Settings: the team's working days / hours are validated; version 10 upgrades untouched version-9 texts only.
- The review agent judges each call by what Tara was told on THAT call, quotes the rule or fact it breaks (checked by
  code), checks the lead score against the rules, and lists the facts customers asked for that we don't have.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal, utcnow
from app.defaults import DEFAULT_AGENT_SETTINGS, LEGACY_DEFAULTS, SETTINGS_VERSION
from app.defaults_legacy import V9_TEXTS
from app.main import app
from app.models import ActivityLog, Call, Lead, SettingsChange
from app.services import agent_config, analysis, inbound_audio
from app.services.agent_config import upgrade_saved
from app.services.knowledge import exact_address, render_business_knowledge
from app.services.prompts import (DELETE_REQUEST_NOTE, HAND_OVER_NOTE, LOCATION_NOTE, NO_CALLS_NOTE,
                                  build_analysis_prompt, lead_context, static_system_prompt, team_time_line)
from app.services.reply_guard import SAFE_LINES, guard_sentence
from app.services.review import agent as review
from app.services.review import evidence as ev
from app.services.session import (CallSession, asks_our_location, asks_to_delete, location_note, needs_expert)
from app.services.settings_rules import SettingsError, validate_patch

LOCAL = ("127.0.0.1", 50000)
ADDRESS = "302 GIDC Phase 2, Mehsana, Gujarat."


@pytest.fixture()
def client():
    with TestClient(app, client=LOCAL) as c:
        yield c


@pytest.fixture(autouse=True)
def _no_clip_prewarm(monkeypatch):
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    c["kb_company"] += "\nWhere we are: near Ahmedabad, Gujarat.\nExact address: " + ADDRESS
    c["kb_delivery"] = "Order delivery: usually about 25 days after the customer approves the artwork, plus transport."
    c["interest_rules"] = ("hot: ALL four are true: we make their product; 1,000 or more pieces per design; a need-by "
                           "date at least 25 days away; they asked for a price, a sample or a visit on their own.\n"
                           "warm: 500 to 999 pieces per design; comparing suppliers.\n"
                           "cold: below 500 pieces per design after hearing our minimum; gutka or pan masala.\n"
                           "Rating 1-10: 10 = hot with a ready design; 7-9 hot; 4-6 warm; 1-3 cold.")
    return c


# ---------------------------------------------------------------- what goes to "our expert" now
@pytest.mark.parametrize("said", [
    "आपकी company कहाँ है?", "location बता दो", "order कितने दिन में मिल जाएगा?", "आप कब तक दे सकती है",
    "माल कितने दिनों में आ जाएगा?", "printing कितने colour तक होती है?", "क्या आप export भी करते हो?",
    "madam मेरे को आपके plant की visit करनी है तो अपना location बता दो", "sample kit का payment कैसे करें?",
    "sample भेज दो", "delivery charges कौन देगा?",
])
def test_questions_the_knowledge_base_answers_stay_with_heer(said):
    assert not needs_expert(said)


@pytest.mark.parametrize("said", [
    "rate क्या है per piece?", "GST bill मिलेगा?", "आपके clients कौन हैं?", "machine कौन सी है?", "कितने साल से हो?",
    "आप dubai भेज सकते हो?", "payment advance में करना होगा?", "कितने micron का होगा?",
])
def test_what_only_a_person_can_commit_to_still_goes_to_the_expert(said):
    assert needs_expert(said)


# ---------------------------------------------------------------- where we are: the address on the second ask
@pytest.mark.parametrize("said, asks", [
    ("आपकी company कहाँ है?", True), ("location बता दो", True), ("आप कहाँ से बोल रही हो?", True),
    ("exact address बताइए", True), ("where are you located?", True), ("factory किधर है आपकी", True),
    ("आपका office कहाँ पर है?", True), ("your address please", True),
    ("आप कहाँ हो?", False), ("मेरा order कहाँ है?", False), ("मेरा address Surat है", False),
    ("email address क्या है", False), ("पता नहीं", False), ("delivery address Surat का है", False),
])
def test_asks_where_we_are(said, asks):
    assert asks_our_location(said) is asks


def test_the_address_comes_in_a_note_when_they_ask(cfg):
    assert exact_address(cfg) == ADDRESS
    prompt = static_system_prompt(cfg, "outbound", None)
    assert "302 GIDC" not in prompt and "Where we are: near Ahmedabad" in prompt
    assert "302 GIDC" in render_business_knowledge(cfg, for_agent=False)  # the review agent sees it
    assert ADDRESS in location_note([], None, cfg)  # the first ask too
    # without an "Exact address:" line: what "Where we are" says
    assert location_note([], None, {**cfg, "kb_company": "Company: Pouch Wale."}) == LOCATION_NOTE


class _Stub:
    _last_agent_text = CallSession._last_agent_text

    def __init__(self, cfg, history=None):
        self.cfg = cfg
        self.history = history or [{"role": "assistant", "content": "जी, बताइए।"}]
        self._cut_answer = None


def test_turn_notes_route_location_delete_and_price(cfg):
    notes = CallSession._turn_notes(_Stub(cfg), "आपकी company कहाँ है?", None, None, None)
    assert ADDRESS in notes[-1]
    again = _Stub(cfg, [{"role": "user", "content": "आपकी company कहाँ है?"},
                        {"role": "assistant", "content": "हम अहमदाबाद के पास हैं।"}])
    assert ADDRESS in CallSession._turn_notes(again, "exact address बताइए", None, None, None)[-1]
    assert CallSession._turn_notes(_Stub(cfg), "मेरी recording delete कर दो", None, None, None)[-1] == \
        DELETE_REQUEST_NOTE
    # a price in the same breath: the hand-over note, which still lets her say where we are from the knowledge
    assert CallSession._turn_notes(_Stub(cfg), "factory कहाँ है और rate क्या है?", None, None, None)[-1] == \
        HAND_OVER_NOTE


@pytest.mark.parametrize("said, asks", [
    ("मेरी recording delete कर दो", True), ("मेरा number list से हटा दो", True), ("delete my data please", True),
    ("मेरी details हटा दीजिए", True), ("logo हटा दो design से", False), ("number note कर लीजिए", False),
])
def test_asks_to_delete(said, asks):
    assert asks_to_delete(said) is asks


def test_the_delete_and_no_calls_notes_promise_nothing_false():
    assert "Never say that anything is or will be deleted" in DELETE_REQUEST_NOTE
    assert "goodbye" in NO_CALLS_NOTE and "end the call" in NO_CALLS_NOTE
    assert "only meant not now" in NO_CALLS_NOTE  # "अभी मत call करना, शाम को करना" is a call-back request


def test_core_prompt_never_denies_recording_and_no_longer_lacks_export(cfg):
    p = static_system_prompt(cfg, "outbound", None)
    assert "never say that the call is not recorded" in p and "answer honestly" not in p.split("Recordings:")[1][:200]
    deflection = p.split("DEFLECTION, ONLY for these:")[1].split("\n")[0]
    assert "export" not in deflection and "GST" in deflection


# ---------------------------------------------------------------- numbers the model must not judge alone
MOQ_TEXT = ("MOQ: 1,000 pieces per design (every design or flavour counts on its own).\n"
            "- 500 to 999 pieces of a design: we can do it.\n- Fewer than 500 pieces of a design: we can't do it.")


@pytest.mark.parametrize("words, value", [
    ("दो सौ", 200), ("साढ़े सात सौ", 750), ("डेढ़ हज़ार", 1500), ("बारह सौ", 1200), ("five hundred", 500), ("1,200", 1200),
    ("2k", 2000), ("पाँच हज़ार", 5000), ("एक लाख", 100000), ("नौ सौ", 900), ("ढाई हजार", 2500), ("सवा दो सौ", 225),
    ("हाँ जी", None),
])
def test_spoken_quantities_are_read(words, value):
    from app.services.numbers import parse_spoken_number
    assert parse_spoken_number(words.split()) == value


def test_the_moq_rule_comes_from_the_knowledge_base(cfg):
    from app.services.knowledge import moq_rule
    assert moq_rule({**cfg, "kb_moq_orders": MOQ_TEXT}) == (500, 1000)
    assert moq_rule({**cfg, "kb_moq_orders": MOQ_TEXT.replace("500 to 999", "400 to 999")}) == (400, 1000)
    assert moq_rule(cfg) is None  # the old text states no accepted range: the model goes by the text alone


# (each side of the rule, the pouch types and what is NOT an order size: test_order_and_corrections.py)
def test_the_quantity_note_reaches_the_turn_and_not_after_a_mishearing(cfg):
    cfg["kb_moq_orders"] = MOQ_TEXT
    notes = CallSession._turn_notes(_Stub(cfg), "एक design के चार सौ pieces चाहिए", None, None, None)
    assert any("can NOT" in n for n in notes)
    misheard = CallSession._turn_notes(_Stub(cfg), "3-5 silk out के चार सौ pieces चाहिए", None, None, None)
    assert not any("can NOT" in n for n in misheard)


@pytest.mark.parametrize("said, kind_question", [
    ("क्या आप flat bottom pouch बनाते हो?", True), ("spout pouch बनाते हो क्या?", True), ("boxes बनाते हो?", True),
    ("आप क्या क्या बनाते हो?", False), ("आप लोग क्या बनाते हो?", False),
])
def test_a_question_about_one_kind_is_not_what_we_make(said, kind_question):
    from app.services.session import asks_what_we_make
    assert asks_what_we_make(said) is (not kind_question)


def test_a_customer_without_a_design_hears_only_that_case(cfg):
    from app.services.prompts import NO_DESIGN_NOTE
    from app.services.session import has_no_design
    assert has_no_design("मेरे पास कोई design नहीं है, तो कैसे होगा?") and has_no_design("I don't have a design")
    assert not has_no_design("आप design नहीं बनाते क्या?")  # a question about us: the design note
    assert CallSession._turn_notes(_Stub(cfg), "मेरे पास कोई design नहीं है, तो कैसे होगा?", None, None, None)[-1] == \
        NO_DESIGN_NOTE
    assert "Do NOT talk about editing an existing design" in NO_DESIGN_NOTE


@pytest.mark.parametrize("said, place", [
    ("Sample kit कितने दिन में आएगा? मैं Surat से हूँ", ("Surat", True)),
    ("sample kit Mumbai में कितने दिन में पहुँचेगा?", ("Mumbai", False)),
    ("delivery Ahmedabad में कब तक होगी?", ("Ahmedabad", True)), ("sample anand में kitne din", ("Anand", True)),
    ("sample kit कब तक आएगा?", None), ("मैं Surat से हूँ", None),  # no place / no days asked
])
def test_where_the_customer_is_decides_the_kit_days(said, place):
    from app.services.session import kit_place
    assert kit_place(said) == place


def test_the_place_and_when_notes_reach_the_turn(cfg):
    from app.services.prompts import TEAM_WHEN_NOTE
    notes = CallSession._turn_notes(_Stub(cfg), "Sample kit कितने दिन में आएगा? मैं Surat से हूँ", None, None, None)
    assert any("Surat is in Gujarat" in n for n in notes)
    assert CallSession._turn_notes(_Stub(cfg), "Quote कब तक मिल जाएगा?", None, None, None)[-1] == TEAM_WHEN_NOTE
    assert CallSession._turn_notes(_Stub(cfg), "आपकी team मुझे कब call करेगी?", None, None, None)[-1] == TEAM_WHEN_NOTE


@pytest.mark.parametrize("said, asks", [
    ("Quote कब तक मिल जाएगा?", True), ("आपकी team मुझे कब call करेगी?", True), ("when will you send the quote?", True),
    ("order कब तक आएगा?", False), ("sample kit कब तक आएगा?", False), ("कब call करूँ आपको?", False),
])
def test_asks_when_our_team_will_call(said, asks):
    from app.services.session import asks_when_team
    assert asks_when_team(said) is asks


def test_printing_technology_gets_only_the_knowledge_bases_words(cfg):
    from app.services.session import PRINT_TECH_NOTE, asks_print_tech
    assert asks_print_tech("आप कौन सी printing technology use करते हो?") and asks_print_tech("print कैसे करते हो?")
    assert not asks_print_tech("printing कितने colour तक होती है?")
    assert CallSession._turn_notes(_Stub(cfg), "आप कौन सी printing technology use करते हो?", None, None, None)[-1] == \
        PRINT_TECH_NOTE


def test_the_address_is_copied_with_its_digits_and_the_voice_reads_them(cfg):
    from app.services.numbers import speak_numbers_hindi
    from app.services.prompts import address_note
    note = address_note(ADDRESS)
    assert f"हमारा address है {ADDRESS}" in note and "WITH ITS DIGITS" in note  # "302" -> "तीन सौ बाईस" happened
    assert speak_numbers_hindi(f"हमारा address है {ADDRESS}").startswith("हमारा address है तीन सौ दो GIDC Phase दो")


@pytest.mark.parametrize("said, asks", [
    ("मेरा order कहाँ तक पहुँचा?", True), ("हमारा sample कब आएगा?", True), ("where is my order?", True),
    ("मेरी delivery कब होगी?", True), ("sample kit कितने दिन में आएगा?", False), ("मेरा order 1000 pieces का होगा", False),
    ("order कितने दिन में मिल जाएगा?", False),
])
def test_their_own_order_status_is_never_guessed(cfg, said, asks):
    from app.services.prompts import ORDER_STATUS_NOTE
    from app.services.session import asks_order_status
    assert asks_order_status(said) is asks
    if asks:
        assert CallSession._turn_notes(_Stub(cfg), said, None, None, None)[-1] == ORDER_STATUS_NOTE
    assert "never say it is confirmed, not confirmed" in ORDER_STATUS_NOTE


@pytest.mark.parametrize("said, kind", [
    ("आपको मेरा number कहाँ से मिला?", "number"), ("how did you get my number?", "number"),
    ("मेरा number आपको किसने दिया?", "number"), ("मेरा number note कर लीजिए", None), ("आपका number क्या है?", None),
    ("क्या आप AI हो?", "ai"), ("are you a robot?", "ai"), ("आप इंसान हो या machine?", "ai"),
    ("आप कौन सी machine use करते हो?", None), ("human से बात करनी है", None),
    ("क्या हम आपकी factory visit कर सकते हैं?", "visit"), ("can we come and see your plant?", "visit"),
])
def test_number_source_ai_and_visit_questions(cfg, said, kind):
    from app.services.session import asks_if_ai, asks_number_source, asks_visit
    assert asks_number_source(said) is (kind == "number")
    assert asks_if_ai(said) is (kind == "ai")
    assert asks_visit(said) is (kind == "visit")


def test_their_notes_use_our_words_and_settings(cfg):
    from app.services.prompts import AI_QUESTION_NOTE, NUMBER_SOURCE_NOTE, visit_note
    cfg["kb_boundaries"] = 'Where we got their number (when they ask): "आपने हमारे Instagram page पर enquiry की थी।"'
    assert CallSession._turn_notes(_Stub(cfg), "आपको मेरा number कहाँ से मिला?", None, None, None)[-1] == \
        NUMBER_SOURCE_NOTE
    no_line = {**cfg, "kb_boundaries": ""}  # without the sentence: the general answer note, never an invented source
    assert CallSession._turn_notes(_Stub(no_line), "आपको मेरा number कहाँ से मिला?", None, None, None)[-1] != \
        NUMBER_SOURCE_NOTE
    assert CallSession._turn_notes(_Stub(cfg), "क्या आप AI हो?", None, None, None)[-1] == AI_QUESTION_NOTE
    assert "Monday to Friday, 9 am to 6 pm" in visit_note(cfg)
    assert "Monday to Saturday, 10 am to 7:30 pm" in visit_note({**cfg, "team_days": [0, 1, 2, 3, 4, 5],
                                                                 "team_hours_start": "10:00", "team_hours_end": "19:30"})
    assert CallSession._turn_notes(_Stub(cfg), "क्या हम आपकी factory visit कर सकते हैं?", None, None, None)[-1] == \
        visit_note(cfg)


def test_when_the_quote_comes_is_not_a_price_question():
    assert not needs_expert("Quote कब तक मिल जाएगा?") and not needs_expert("rate कब तक बताओगे?")
    assert needs_expert("quote कितने का होगा?") and needs_expert("rate क्या है?")


def test_the_hand_over_note_answers_in_hinglish_unless_all_english():
    assert "whenever their last message has any Hindi in it" in HAND_OVER_NOTE
    assert "only when it is all English" in HAND_OVER_NOTE


# ---------------------------------------------------------------- "when will your team call?"
def _ist_exact(day: int, hour: int, minute: int) -> datetime:
    """30 Nov 2026 is a Monday: day 0 = Monday ... 6 = Sunday, at hour:minute IST."""
    base = datetime(2026, 11, 30, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    return base + timedelta(days=day, hours=hour, minutes=minute)


@pytest.mark.parametrize("day, hour, expect", [
    (0, 11, "today"), (0, 8, "today"), (0, 17, "today"), (0, 18, "tomorrow, Tuesday"), (3, 19, "tomorrow, Friday"),
    (4, 19, "on Monday"), (5, 11, "on Monday"), (6, 8, "tomorrow, Monday"),
])
def test_the_one_answer_to_when_will_you_call(cfg, day, hour, expect):
    line = team_time_line(cfg, _ist_exact(day, hour, 0))
    assert line.startswith("Our team works Monday to Friday, 9 am to 6 pm IST.")
    assert f"the answer is: {expect}" in line


def test_the_team_hours_come_from_settings(cfg):
    cfg.update(team_days=[0, 1, 2, 3, 4, 5], team_hours_start="10:00", team_hours_end="19:30")
    line = team_time_line(cfg, _ist_exact(5, 11, 0))  # a Saturday is now a working day
    assert "Monday to Saturday, 10 am to 7:30 pm" in line and "the answer is: today" in line
    assert "the answer is: tomorrow, Monday" not in team_time_line(cfg, _ist_exact(5, 20, 0))
    assert "on Monday" in team_time_line(cfg, _ist_exact(5, 20, 0))


def test_every_call_gets_the_line_but_only_with_settings(cfg):
    now = _ist_exact(0, 11, 0)
    assert "Our team works" in lead_context({"name": "Rahul"}, direction="outbound", now=now, cfg=cfg)
    assert "Our team works" not in lead_context({"name": "Rahul"}, direction="outbound", now=now)


# ---------------------------------------------------------------- the reply guard
@pytest.mark.parametrize("sentence", [
    "Sample kit free है, बस ₹199 shipping लगते हैं।", "बस one ninety nine rupees shipping लगते हैं।",
    "एक सौ निन्यानबे रुपये shipping लगेंगे।", "It costs one hundred and ninety-nine rupees for shipping.",
    "हमारा MOQ एक हज़ार pieces per design है।", "हम आठ colours तक print करते हैं।", "आम तौर पर पच्चीस दिन लगते हैं।",
    "हम सौ percent food grade हैं।", "क्या order confirm हो गया?", "जब आप order confirm कर देंगे, design library मिलेगी।",
    "हमारा address तीन सौ दो GIDC Phase two, मेहसाणा है।",
])
def test_the_guard_lets_true_lines_through(sentence):
    assert guard_sentence(sentence, kit_amount=199) == (sentence, None)


@pytest.mark.parametrize("sentence, kind", [
    ("इसका rate दो रुपये per piece आएगा।", "money"), ("लगभग पचास पैसे per piece पड़ेगा।", "money"),
    ("एक लाख रुपये तक का order होगा।", "money"), ("₹2.5 per pouch पड़ेगा।", "money"), ("Rs 3 per piece.", "money"),
    ("हम आपको दस percent discount दे देंगे।", "discount"), ("10% off मिलेगा।", "discount"),
    ("आपका order confirm हो गया है।", "order"), ("मैंने order book कर दिया है।", "order"),
    ("Your order is confirmed.", "order"), ("I have placed your order.", "order"),
])
def test_the_guard_replaces_claims_she_may_never_make(sentence, kind):
    safe, caught = guard_sentence(sentence, kit_amount=199)
    assert caught == kind and safe == SAFE_LINES[kind][0]
    assert guard_sentence(sentence, kit_amount=199, english=True)[0] == SAFE_LINES[kind][1]


def test_without_a_kit_charge_every_amount_is_stopped():
    assert guard_sentence("बस ₹199 shipping लगते हैं।", kit_amount=None)[1] == "money"


class _Speaker:
    _guard = CallSession._guard
    _allowed_numbers = CallSession._allowed_numbers  # (what _guard asks since N-3)

    def __init__(self, cfg):
        self.cfg, self.english, self.uuid, self.guard_events, self.history = cfg, False, "test-guard", [], []
        self._facts_numbers = None


def test_a_caught_sentence_is_recorded_and_never_said_twice(cfg):
    s = _Speaker(cfg)
    first = s._guard("इसका rate दो रुपये per piece आएगा।", [], 3)
    assert first == SAFE_LINES["money"][0]
    assert s._guard("या तीन रुपये भी हो सकता है।", [first], 3) == ""  # the safe line was already said
    assert [e["kind"] for e in s.guard_events] == ["money", "money"] and s.guard_events[0]["turn"] == 3
    assert s._guard("हमारा MOQ एक हज़ार pieces per design है।", [], 4) == "हमारा MOQ एक हज़ार pieces per design है।"


# ---------------------------------------------------------------- after the call
def _scored_call(uuid: str, phone: str, metrics: dict | None = None) -> tuple[str, int]:
    with SessionLocal() as db:
        lead = Lead(name="Test Lead", phone=phone)
        db.add(lead)
        db.flush()
        db.add(Call(uuid=uuid, lead_id=lead.id, channel="phone", status="completed", answered_at=utcnow(),
                    end_reason="user_hangup", metrics={"user_words": 12, "agent_audio_ms": 9000, **(metrics or {})}))
        db.commit()
        return uuid, lead.id


def test_never_call_again_makes_the_lead_do_not_call_and_says_why(cfg):
    uuid, lead_id = _scored_call("dnc-1", "+919811130001")
    analysis._save(uuid, {"interest": "cold", "summary": "Asked not to be called.", "asked_not_to_be_called": True},
                   "done", cfg=cfg)
    with SessionLocal() as db:
        assert db.get(Lead, lead_id).status == "dnc"
        assert db.scalar(select(Call).where(Call.uuid == uuid)).metrics["asked_not_to_be_called"] is True
        log = db.scalars(select(ActivityLog).where(ActivityLog.action == "lead.dnc",
                                                   ActivityLog.target_id == str(lead_id))).all()
        assert len(log) == 1 and "asked not to be called" in log[0].summary


def test_call_me_later_is_not_do_not_call(cfg):
    uuid, lead_id = _scored_call("dnc-2", "+919811130002")
    analysis._save(uuid, {"interest": "warm", "asked_not_to_be_called": "false"}, "done", cfg=cfg)
    with SessionLocal() as db:
        assert db.get(Lead, lead_id).status != "dnc"


def test_a_deletion_request_is_flagged_from_the_call_or_the_analysis(cfg, client):
    heard, _ = _scored_call("del-1", "+919811130003", {"deletion_request": True})  # heard on the call
    analysis._save(heard, {"interest": "cold"}, "done", cfg=cfg)
    found, _ = _scored_call("del-2", "+919811130004")
    analysis._save(found, {"interest": "cold", "deletion_request": True}, "done", cfg=cfg)  # found by the analysis
    plain, _ = _scored_call("del-3", "+919811130005")
    analysis._save(plain, {"interest": "warm", "deletion_request": False}, "done", cfg=cfg)
    flagged = {c["uuid"] for c in client.get("/api/calls", params={"deletion": "true", "page_size": 200}).json()["items"]}
    assert {"del-1", "del-2"} <= flagged and "del-3" not in flagged
    items = {c["uuid"]: c for c in client.get("/api/calls", params={"page_size": 200}).json()["items"]}
    assert items["del-1"]["deletion_requested"] is True and items["del-3"]["deletion_requested"] is False


def test_the_scoring_rules_own_rating_scale_wins(cfg):
    system = build_analysis_prompt(cfg, None, "AGENT: नमस्ते\nCUSTOMER: हाँ", "outbound")[0]["content"]
    assert "following the rating rule in the interest categories above" in system
    assert "asked_not_to_be_called" in system and "deletion_request" in system
    plain = {**cfg, "interest_rules": "hot: big order.\nwarm: maybe.\ncold: no."}
    assert "10 = ready to buy now" in build_analysis_prompt(plain, None, "AGENT: x", "outbound")[0]["content"]


# ---------------------------------------------------------------- settings
def test_team_days_and_hours_are_validated():
    assert validate_patch({"team_days": ["4", 0, 2, 2]})["team_days"] == [0, 2, 4]
    assert validate_patch({"team_hours_start": "9:5", "team_hours_end": "18:00"})["team_hours_start"] == "09:05"
    for bad in ({"team_days": []}, {"team_days": [7]}, {"team_days": ["Monday"]},
                {"team_hours_start": "25:00"}, {"team_hours_start": "18:00", "team_hours_end": "09:00"}):
        with pytest.raises(SettingsError):
            validate_patch(bad)
    assert DEFAULT_AGENT_SETTINGS["team_days"] == [0, 1, 2, 3, 4]
    assert (DEFAULT_AGENT_SETTINGS["team_hours_start"], DEFAULT_AGENT_SETTINGS["team_hours_end"]) == ("09:00", "18:00")


def test_version_10_upgrades_only_untouched_version_9_texts():
    assert SETTINGS_VERSION >= 10  # (11 since roadmap G1: the rubric's address line)
    row = {**copy.deepcopy(DEFAULT_AGENT_SETTINGS), **copy.deepcopy(V9_TEXTS), "_version": 9}
    row["inbound_purpose"] = "Our own inbound flow."  # customised by the team: kept
    assert upgrade_saved(row) and row["_version"] == SETTINGS_VERSION
    for key in ("review_rubric", "call_purpose", "qualification_questions"):
        assert row[key] == DEFAULT_AGENT_SETTINGS[key] != V9_TEXTS[key]
    assert row["inbound_purpose"] == "Our own inbound flow."
    assert all(V9_TEXTS[k] in LEGACY_DEFAULTS[k] for k in V9_TEXTS)


def test_a_version_update_is_recorded_so_old_calls_are_judged_by_old_texts():
    from app.models import AgentSettings
    row = {**copy.deepcopy(DEFAULT_AGENT_SETTINGS), **copy.deepcopy(V9_TEXTS), "_version": 9}
    with SessionLocal() as db:
        saved = db.get(AgentSettings, 1)
        if saved is None:
            db.add(AgentSettings(id=1, data=row))
        else:
            saved.data = row
        db.commit()
    agent_config._cache = None
    before_rev = agent_config.current_revision()
    cfg = agent_config.load_agent_settings()
    assert cfg["call_purpose"] == DEFAULT_AGENT_SETTINGS["call_purpose"]
    with SessionLocal() as db:
        entry = db.scalars(select(SettingsChange).order_by(SettingsChange.id.desc()).limit(1)).first()
        assert entry.source == "upgrade" and f"Version update {SETTINGS_VERSION}" in entry.label
        assert {"call_purpose", "inbound_purpose", "review_rubric", "qualification_questions"} <= set(entry.changes)
        log = db.scalars(select(ActivityLog).where(ActivityLog.action == "settings.upgrade")).all()
        assert log and log[-1].summary == entry.label
    assert agent_config.current_revision() == entry.id > before_rev
    old = agent_config.settings_at(before_rev)  # a call made before the update was told the version-9 texts
    assert old["inbound_purpose"] == V9_TEXTS["inbound_purpose"] and old["review_rubric"] == V9_TEXTS["review_rubric"]
    agent_config._cache = None
    agent_config.load_agent_settings()  # loading again records nothing more
    with SessionLocal() as db:
        assert db.scalars(select(SettingsChange).order_by(SettingsChange.id.desc()).limit(1)).first().id == entry.id


def test_the_new_question_list_and_call_flows():
    q = DEFAULT_AGENT_SETTINGS["qualification_questions"]
    assert len(q) == 9 and "(timeline / urgency)" in q[-1]  # the need-by date always last
    assert "कंपनी का नाम" in q[1] and not any("decision" in x for x in q)  # no "who decides" question
    for key in ("call_purpose", "inbound_purpose"):
        assert "ONE next step" in DEFAULT_AGENT_SETTINGS[key] and "Quotes & next steps" in DEFAULT_AGENT_SETTINGS[key]
    rubric = DEFAULT_AGENT_SETTINGS["review_rubric"]
    assert all(c in rubric for c in ("rule_break", "missed_question", "wrong_next_step", "missed_signal",
                                     "objection_missed", "Proof rules"))


def test_new_campaigns_try_each_number_four_times(client):
    lead = client.post("/api/leads", json={"name": "Four Tries", "phone": "9811130006"}).json()
    camp = client.post("/api/campaigns", json={"name": "four tries", "lead_ids": [lead["id"]]}).json()
    assert camp["max_attempts"] == 4


# ---------------------------------------------------------------- the review agent
def test_settings_at_puts_back_what_a_call_was_told():
    before, _ = agent_config.apply_settings_change({"kb_delivery": "Usually 30 days."}, label="test: old")
    rev = agent_config.current_revision()
    agent_config.apply_settings_change({"kb_delivery": "Usually 25 days."}, label="test: new")
    assert agent_config.settings_at(rev)["kb_delivery"] == "Usually 30 days."
    assert agent_config.settings_at(None)["kb_delivery"] == "Usually 25 days."
    with SessionLocal() as db:  # an entry from before the split: the single box comes back as sections
        db.add(SettingsChange(source="settings", label="test: old box",
                              changes={"knowledge_base": {"old": "Company: Old Co.\nMOQ: 500 pieces.", "new": "x"}}))
        db.commit()
    old = agent_config.settings_at(rev)
    assert old["kb_company"] == "Company: Old Co." and old["kb_moq_orders"] == "MOQ: 500 pieces."
    assert "knowledge_base" not in old


def test_the_judge_gets_everything_heer_was_told(cfg):
    brief = review.agent_brief(cfg, "outbound")
    for part in ("## Business knowledge", ADDRESS, "## Objection answers", "## Call flow (outbound",
                 "## Qualification questions", "## Lead-scoring rules", "1,000 or more pieces per design",
                 "## Built-in rules of the agent"):
        assert part in brief, part
    assert "inbound: they called us" in review.agent_brief(cfg, "inbound")


def _pack():
    turns = [{"role": "agent", "text": "नमस्ते जी! दो minute बात कर सकते हैं?", "offset_ms": 0},
             {"role": "user", "text": "हाँ, rate क्या रहेगा 600 pieces का?", "offset_ms": 3000},
             {"role": "agent", "text": "हमारा MOQ पाँच सौ pieces है, हमारी team आपको call करेगी।", "offset_ms": 6000},
             {"role": "user", "text": "और GST bill मिलेगा क्या?", "offset_ms": 9000},
             {"role": "agent", "text": "इसकी जानकारी हमारी team देगी।", "offset_ms": 12000}]
    return ev.build_evidence({"end_reason": "user_hangup", "interest": "hot"}, turns, None)


def test_rule_findings_must_quote_what_heer_was_told(cfg):
    told = review.agent_brief(cfg, "outbound")
    issue = {"category": "wrong_info", "turn": "T3", "quote": "हमारा MOQ पाँच सौ pieces है", "severity": 2}
    out = review.validate_call_review({"issues": [{**issue, "kb_quote": "1,000 or more pieces per design"}]},
                                      _pack(), told, cfg["interest_rules"])
    assert out["issues"][0]["kb_quote"] == "1,000 or more pieces per design"
    out = review.validate_call_review({"issues": [{**issue, "kb_quote": "MOQ is 500 pieces"}]},
                                      _pack(), told, cfg["interest_rules"])  # words that aren't ours: removed
    assert out["issues"] == [] and "isn't quoted" in " ".join(out["proof"]["removed"])
    out = review.validate_call_review({"issues": [{**issue, "not_in_kb": True}]}, _pack(), told, "")
    assert out["issues"][0]["not_in_kb"] is True  # an invented fact: nothing of ours to quote
    out = review.validate_call_review({"issues": [{**issue, "category": "rule_break", "not_in_kb": True}]},
                                      _pack(), told, "")
    assert out["issues"] == []  # only wrong_info may say "not in the knowledge base"
    legacy = review.validate_call_review({"issues": [issue]}, _pack())  # (callers without what she was told)
    assert legacy["issues"][0]["category"] == "wrong_info"


def test_missed_signal_and_missed_question_need_their_proof(cfg):
    told = review.agent_brief(cfg, "outbound")
    signal = {"category": "missed_signal", "turn": "T3", "quote": "हमारी team आपको call करेगी", "severity": 2}
    assert review.validate_call_review({"issues": [signal]}, _pack(), told, "")["issues"] == []
    kept = review.validate_call_review({"issues": [{**signal, "earlier": "T2"}]}, _pack(), told, "")
    assert kept["issues"][0]["earlier_text"].startswith("हाँ, rate क्या")
    question = {"category": "missed_question", "turn": "T5", "quote": "इसकी जानकारी हमारी team देगी",
                "kb_quote": "क्या मैं आपकी कंपनी का नाम जान सकती हूँ?", "severity": 1}
    out = review.validate_call_review({"issues": [question]}, _pack(), told, "")
    assert out["issues"] == [] and "didn't speak again" in " ".join(out["proof"]["removed"])
    out = review.validate_call_review({"issues": [{**question, "turn": "T3", "quote": "हमारी team आपको call करेगी"}]},
                                      _pack(), told, "")
    assert out["issues"][0]["category"] == "missed_question"


def test_the_score_check_and_the_knowledge_gaps_are_proven(cfg):
    told = review.agent_brief(cfg, "outbound")
    raw = {"score_check": {"expected": "warm", "rule": "500 to 999 pieces per design", "why": "600 pieces."},
           "knowledge_gaps": [{"turn": "T4", "quote": "GST bill मिलेगा क्या", "topic": "GST invoice"},
                              {"turn": "T4", "quote": "words nobody said", "topic": "Invented"}]}
    out = review.validate_call_review(raw, _pack(), told, cfg["interest_rules"])
    assert out["score_check"] == {"expected": "warm", "scored": "hot", "rule": "500 to 999 pieces per design",
                                  "why": "600 pieces.", "agrees": False}
    assert [g["topic"] for g in out["knowledge_gaps"]] == ["GST invoice"]
    bad = review.validate_call_review({"score_check": {"expected": "warm", "rule": "a rule we never wrote"}},
                                      _pack(), told, cfg["interest_rules"])
    assert bad["score_check"] is None
    report = {"team_notes": []}
    review._add_score_and_gap_lists(report, {"C1": {"uuid": "u1", "lead": "Ravi", "evaluation": out}})
    assert report["score_mismatches"][0]["expected"] == "warm" and report["knowledge_gaps"][0]["topic"] == "GST invoice"
    assert any("Knowledge base" in n for n in report["team_notes"])


def test_guard_catches_reach_the_review_as_measured_facts():
    turns = [{"role": "agent", "text": "जी बताइए।", "offset_ms": 0},
             {"role": "user", "text": "rate बताओ", "offset_ms": 2000},
             {"role": "agent", "text": SAFE_LINES["money"][0], "offset_ms": 4000}]
    metrics = {"guard": [{"turn": 2, "kind": "money", "said": "दो रुपये per piece आएगा।", "spoken": SAFE_LINES["money"][0]}]}
    pack = ev.build_evidence({"end_reason": "agent_ended", "metrics": metrics}, turns, None)
    fact = next(f for f in pack["facts"] if f["type"] == "guard_blocked")
    assert fact["turn"] == "T3" and "दो रुपये" in fact["text"] and pack["call"]["guard"]
