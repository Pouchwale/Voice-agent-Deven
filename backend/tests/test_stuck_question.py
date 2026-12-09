"""Call 111 (7 Dec 2026, a test call by the team): Tara asked "when will your design be ready" 7 times, and the review
reported it once, as a wrong next step. The user: "make sure this mistake will not occur", and the review must say the
agent got stuck on one question.

Root causes, each fixed for the whole class (not for one wording):
1. Her asks were counted by their wording (call_memory.topics_asked); none of her English paraphrases ("By when do you
   think / expect your design to be ready?") was known, so the 2-ask limit never applied and the last check never
   replaced the question. Now a question no phrasing knows is recognised by its subject words.
2. A safety net that knows no topic or language: a question nearly the same as two she already asked in this call is not
   said a third time (session_rules.not_needed; the review's own 60% word measure), unless they couldn't hear her.
3. "Okay, now you can cut the call" was not a customer ending the call ("you can" was taken as "not"): she answered "I
   can't cut the call" and our check stopped her goodbye three times.
4. The review: code measures "stuck on one question" (3+ times) and the finding is always in the call's report and in
   a team note, whatever the reviewer wrote.
"""
from __future__ import annotations

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import call_memory, endings
from app.services.review import agent as review
from app.services.review import evidence as ev
from app.services.session_rules import asked_often

# her questions on call 111, as she said them
ASKED_111 = ["By when do you think your design will be ready?", "By when do you expect your design to be ready?",
             "By when do you think your design will be ready?", "When do you think your design will be ready?"]


@pytest.mark.parametrize("sentence,topic", [
    *((q, "design_when") for q in ASKED_111),
    ("Right, our team can explain the details. By when do you think your design will be ready?", "design_when"),
    ("आपका design कितने दिन में तैयार होगा?", "design_when"),
    ("Do you already have a design for it?", "design"),
    ("Roughly what quantity are you looking at?", "pieces"),
    ("What size of pouch were you thinking of?", "size"),
    ("And which supplier are you buying from right now?", "supplier"),
    ("What is the name of your brand?", "company"),
    ("By when do you need the pouches delivered?", "date"),
])
def test_a_new_wording_of_a_known_question_is_recognised(sentence, topic):
    assert call_memory.topics_asked(sentence) == {topic}


@pytest.mark.parametrize("sentence", [
    "Could you say it again?", "Could you repeat what you said?", "Is there anything else you'd like to know?",
    "“Dustbin नहीं चाहिए” से आपका मतलब क्या है, माफ़ कीजिए?", "कहिए, क्या पूछना था?",
    "दिवाली तक standup pouch सौ ग्राम में?",  # she says back what she understood: no new question
    "किसी और product के लिए pouches चाहिए हों, तो बताइए।",  # after a refused product: the product's own phrasings decide
    "Our design library has many options.",  # not a question
])
def test_no_topic_is_made_up_for_other_questions(sentence):
    assert call_memory.topics_asked(sentence) == frozenset()


def test_her_english_asks_count_so_the_topic_closes_after_two():
    hello = {"role": "assistant", "content": "नमस्ते, आप किस product के लिए packaging ढूंढ रहे हैं?"}
    history = [hello, {"role": "user", "content": "chips के लिए pouch चाहिए"},
               {"role": "assistant", "content": "क्या आपका design ready है?"},
               {"role": "user", "content": "नहीं, अभी ready नहीं है"},
               {"role": "assistant", "content": ASKED_111[0]}, {"role": "user", "content": "Tomorrow, maybe, I don't know."},
               {"role": "assistant", "content": ASKED_111[1]}]
    plan = call_memory.plan(DEFAULT_AGENT_SETTINGS, history, "I will talk to your team about it.", call_memory.EMPTY,
                            kind=lambda t: "full")
    assert plan.next != "design_when" and "design_when" not in plan.later
    third = call_memory.one_question(ASKED_111[2], plan, DEFAULT_AGENT_SETTINGS, english=True, may_ask=True,
                                     spoken=[])
    assert "design" not in third[0].lower() and third[1] == {"design_when"}  # replaced by the next open question


def test_the_same_question_is_never_said_a_third_time_in_any_words():
    assert asked_often(ASKED_111[2], ASKED_111[:1]) == 1
    assert asked_often(ASKED_111[2], ASKED_111[:2]) == 2  # -> not said (MAX_ASKS)
    assert asked_often("Could you say it again?", ["Could you say it again?"] * 3) == 0  # she couldn't hear them
    assert asked_often("Our design library has many options.", ASKED_111) == 0  # not a question


@pytest.mark.parametrize("text,ends", [
    ("Okay, now you can cut the call.", True), ("you can disconnect now", True), ("please end the call", True),
    ("call काट दो", True),
    ("When you have finished recording you may hang up.", False),  # a recorded message, not the customer
    ("please don't hang up", False), ("why did you cut the call?", False), ("I will call with your team.", False),
])
def test_a_customer_letting_her_go_in_english_ends_the_call(text, ends):
    assert endings.wants_to_end_call(text) is ends


# ---------------------------------------------------------------- the review
def _stuck_pack():
    turns = [{"role": "agent", "text": "नमस्ते जी, आपका design ready है?", "offset_ms": 0}]
    answers = ["नहीं, आप design दे सकते हो?", "Tomorrow, maybe.", "I don't know.", "I will talk to your team."]
    for n, (q, a) in enumerate(zip(ASKED_111, answers), start=1):
        turns += [{"role": "user", "text": a, "offset_ms": n * 20000},
                  {"role": "agent", "text": f"Right. {q}", "offset_ms": n * 20000 + 3000}]
    return ev.build_evidence({"end_reason": "user_hangup"}, turns, None)


def test_the_evidence_measures_being_stuck_on_one_question():
    stuck = [f for f in _stuck_pack()["facts"] if f["type"] == "stuck_on_question"]
    assert len(stuck) == 1 and "4 times" in stuck[0]["text"] and stuck[0]["turn"] == "T9"
    assert "(T3, T5, T7, T9)" in stuck[0]["text"]


def test_the_review_always_reports_it_even_when_the_reviewer_did_not():
    pack = _stuck_pack()
    out = review.validate_call_review({"outcome": "lost", "issues": [
        {"category": "wrong_next_step", "turn": "T9", "quote": "When do you think your design will be ready?",
         "severity": 2}]}, pack)
    first = out["issues"][0]
    assert first["category"] == "repeated_question" and first["by_code"] and first["severity"] == 3
    assert first["turn"] == "T9" and first["earlier"] == "T3" and first["cause"] == "code_rule"
    assert "asked 4 times (T3, T5, T7, T9)" in first["why"]
    assert any(i["category"] == "wrong_next_step" for i in out["issues"])  # the reviewer's finding stays too


def test_no_second_finding_when_the_reviewer_reported_the_loop():
    pack = _stuck_pack()
    out = review.validate_call_review({"outcome": "lost", "issues": [
        {"category": "repeated_question", "turn": "T7", "quote": "By when do you think your design will be ready?",
         "earlier": "T3", "severity": 3}]}, pack)
    assert [i.get("by_code", False) for i in out["issues"] if i["category"] == "repeated_question"] == [False]


def test_the_batch_report_lists_every_stuck_call_for_the_team():
    pack = _stuck_pack()
    evaluation = review.validate_call_review({"outcome": "lost", "issues": []}, pack)
    report: dict = {}
    review._add_score_and_gap_lists(report, {"C4": {"uuid": "u", "lead": "Lead A", "pack": pack,
                                                    "evaluation": evaluation}})
    assert report["team_notes"][0].startswith("Stuck on one question")
    assert "C4 (Lead A) at T9" in report["team_notes"][0]


def test_the_last_check_leaves_out_a_third_ask_unless_they_could_not_hear_her():
    from types import SimpleNamespace

    from app.services.session_rules import not_needed

    rules = SimpleNamespace(text="I will talk to your team.", her_lines=ASKED_111[:2], ending=SimpleNamespace(ok=False))
    assert not_needed(ASKED_111[2], [], rules) == "same_question"
    rules.text = "क्या? सुनाई नहीं दिया"  # they couldn't hear her: she may say it again
    assert not_needed(ASKED_111[2], [], rules) is None
