"""Roadmap E (4 Dec 2026): every customer question is an entry that stays open until it is answered, handed over,
clarified or superseded.

Before: their questions were never recorded and "answered" was assumed; a question asked over her speech or lost to noise
vanished, a correction was linked to nothing, and only the after-call review noticed an ignored question (20 findings in
50 reviewed calls). The ledger is a pure reading of the call's line and reply records, saved with the call's state; with
LEDGER_POLICY on, her reply first answers the oldest question still open. The phone, the AI and the voice are fakes.
"""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Call, CallStateRecord
from app.services import question_ledger as ql
from app.services.prompts import PENDING_QUESTION_NOTE
from app.services.question_ledger import Reply

from .fakes import FakeSTT, FakeTTSStream, ScriptedLLM
from .test_conversation_memory import _session
from .test_line_dispositions import _hang_up, _start, fakes  # noqa: F401  (fakes: an autouse fixture)
from .test_session import _cfg, _wait

settings = get_settings()


def _line(n: int, text: str, what: str = "answered", into: int | None = None) -> dict:
    return {"n": n, "text": text, "what": what, "into": into}


def _by_id(ledger) -> dict[int, ql.Question]:
    return {q.id: q for q in ledger}


# ---------------------------------------------------------------- the entries and their status
def test_each_question_gets_a_kind_and_what_became_of_it():
    lines = [_line(1, "हाँ जी बताइए"), _line(2, "आपका rate क्या है per pouch?"), _line(3, "आप लोग कहाँ से हो?", "near_silent"),
             _line(4, "MOQ कितना है आपका?"), _line(5, "वो क्या है Madam, design library मतलब?"),
             _line(6, "material कौन सा use करते हैं आप in मतलब cord से pouch?")]
    replies = [Reply(1, (1,), False, "जी, आपका product क्या है?"), Reply(2, (2,), False, "Exact rate हमारे expert आपको बता देंगे।"),
               Reply(3, (4,), True, "जी, हमारा MOQ"), Reply(4, (5,), False, "Design library में ready designs होते हैं।"),
               Reply(5, (6,), False, "जी, हम multilayer laminate use करते हैं। आपकी quantity कितनी है?")]
    q = _by_id(ql.build(lines, replies))
    assert 1 not in q  # "go ahead" asks nothing
    assert (q[2].kind, q[2].topic, q[2].status, q[2].judged) == ("expert", "rate", "handed_over", "code: reply heard")
    assert (q[3].kind, q[3].status, q[3].lost) == ("about_us", "pending", "near_silent")  # lost to noise: still open
    assert (q[4].status, q[4].lost) == ("pending", "cut")    # her answer was cut off: still open
    assert (q[5].kind, q[5].status) == ("clarify", "clarified")
    assert (q[6].kind, q[6].status, q[6].her_question) == ("own", "answered", True)  # "मतलब" as a filler: their own question
    assert ql.counts(q.values()) == {"pending": 2, "answered": 1, "handed_over": 1, "clarified": 1, "superseded": 0}


def test_asked_again_corrected_and_still_waiting():
    lines = [_line(1, "rate बताइए ना per piece कितना?"), _line(2, "आप लोग packet बना सकते हो?"),
             _line(3, "rate कितना लगेगा बताओ"),
             _line(4, "नहीं मैं spices के लिए नहीं पूछ रहा, chips के लिए पूछ रहा हूँ"),
             _line(5, "मैंने आपसे 1 सवाल किया, मैं उसके जवाब की प्रतीक्षा कर रहा हूँ")]
    replies = [Reply(1, (1,), False, "Rate हमारे expert बताएंगे।"), Reply(2, (2,), False, "जी, spices के लिए pouch बनते हैं।"),
               Reply(3, (3,), False, "जी, exact rate हमारी team बता देगी।"), Reply(4, (4,), False, "अच्छा, chips के लिए भी बनते हैं।"),
               Reply(5, (5,), False, "माफ़ कीजिए जी।")]
    before = _by_id(ql.build(lines[:3], replies[:3]))
    assert (before[1].asks, before[1].asked_again, before[1].status) == (2, (3,), "handed_over")  # one entry, asked twice
    assert 3 not in before and before[2].status == "answered"
    q = _by_id(ql.build(lines, replies))
    # the correction supersedes the question they asked most recently (the rate, again at line 3) and takes its place
    assert q[1].status == "superseded" and q[4].corrects == 1 and (q[4].kind, q[4].topic) == ("expert", "rate")
    assert q[2].status == "answered"
    # "I asked you something": the newest answered question is open again, one more ask
    assert (q[4].status, q[4].asks, q[4].asked_again) == ("pending", 2, (5,))
    assert 5 not in q  # the complaint is not a question of its own


def test_a_line_joined_into_a_later_one_is_answered_by_its_reply():
    lines = [_line(1, "आपका MOQ कितना है?", "joined", into=2), _line(2, "और delivery में कितने दिन लगते हैं?")]
    # (a reply record that names only the last line, as an old call's transcript gives it: the join leads there)
    q = _by_id(ql.build(lines, [Reply(1, (2,), False, "MOQ 1000 है, और delivery हमारी team confirm करेगी।")]))
    assert q[1].status == "answered" and q[1].answered_by == 1
    assert (q[2].kind, q[2].status) == ("expert", "handed_over")


# ---------------------------------------------------------------- on a call
def test_a_question_asked_over_her_speech_stays_open_and_is_saved(monkeypatch):
    FakeTTSStream.ms_per_sentence = 1500

    async def scenario():
        llm = ScriptedLLM(["हमारे पास stand-up pouch है। Zipper pouch भी है। Spout pouch भी है।", "जी, बताइए।"])
        s, run, stt = await _start("+919826300001", llm, monkeypatch)
        await stt.say("आपका MOQ कितना है?")
        await _wait(lambda: s.agent_audible() and s.play_until - __import__("time").monotonic() > 1.5, timeout=6)
        await stt.on_event("speech_start", {})  # they talk over her answer
        await stt.on_event("partial", {"text": "रुकिए रुकिए एक minute"})
        await stt.on_event("final", {"text": "रुकिए रुकिए एक minute"})
        await _wait(lambda: len(llm.calls) == 2 and s.state == "listening", timeout=8)
        await _hang_up(s, run)
        return s

    try:
        s = asyncio.run(scenario())
    finally:
        FakeTTSStream.ms_per_sentence = 300
    with SessionLocal() as db:
        call = db.scalar(select(Call).where(Call.uuid == s.uuid))
        record = db.scalars(select(CallStateRecord).where(CallStateRecord.call_id == call.id)).first()
        metrics = call.metrics
    first = next(q for q in record.data["ledger"] if q["id"] == 1)
    assert (first["status"], first["lost"]) == ("pending", "cut") and "MOQ" in first["text"]
    assert metrics["questions_open"] >= 1 and metrics["questions"]["pending"] == metrics["questions_open"]
    assert metrics["speech_trace"][-1]["said"] == "जी, बताइए।"  # what she said is kept with each reply (heard part if cut)


def test_a_reply_cut_while_playing_is_marked_in_its_trace(monkeypatch):
    """Her reply was made and sent, then they talked over it while it played: B1's "cut" (while being made) stays false,
    "cut_playing" says it, and its question stays open."""
    async def scenario():
        s, t = await _session("+919826300004", _cfg(), ScriptedLLM([]), monkeypatch)
        turn = s._active_turn
        s.speech_trace = [{"turn": turn, "lines": [1], "cut": False, "said": "जी, हमारा MOQ 1000 pieces है।"}]
        s.lines = [_line(1, "आपका MOQ कितना है?")]
        s._playing = {"turn": turn, "sentences": ["जी, हमारा MOQ 1000 pieces है।"], "ends": [10 ** 9], "user": "आपका MOQ कितना है?",
                      "start": 0.0, "said": "जी, हमारा MOQ 1000 pieces है।"}
        monkeypatch.setattr(s, "agent_audible", lambda: True)
        await s.interrupt("speech")
        return s

    s = asyncio.run(scenario())
    assert s.speech_trace[0]["cut"] is False and s.speech_trace[0]["cut_playing"] is True
    assert _by_id(ql.of_session(s))[1].lost == "cut"


# ---------------------------------------------------------------- the policy (LEDGER_POLICY)
_PHONES = iter(range(10, 99))


def _with_open_question(monkeypatch, *, policy: bool, earlier_lines: int = 0):
    async def make():
        s, _ = await _session(f"+9198263000{next(_PHONES)}", _cfg(), ScriptedLLM([]), monkeypatch)
        return s

    s = asyncio.run(make())
    monkeypatch.setattr(settings, "ledger_policy", policy)
    fill = [_line(3 + i, "ठीक है जी") for i in range(earlier_lines)]
    s.lines = [_line(1, "coffee beans"), _line(2, "आपका MOQ कितना है?"), *fill,
               _line(3 + earlier_lines, "हाँ बताइए", what=None)]
    s.speech_trace = [{"turn": 1, "lines": [1], "cut": False, "said": "जी, बढ़िया।"},
                      {"turn": 2, "lines": [2], "cut": False, "cut_playing": True, "said": "जी, हमारा MOQ"}]
    # (the product is settled, so her notes would offer her next list question when this reply may ask one)
    s.history = [{"role": "assistant", "content": "आपका product क्या है?"}, {"role": "user", "content": "coffee beans"},
                 {"role": "assistant", "content": "जी, बढ़िया।"}, {"role": "user", "content": "आपका MOQ कितना है?"},
                 {"role": "assistant", "content": "जी, हमारा MOQ"}]
    return s, s._turn_notes("हाँ बताइए", None, None, None)


def test_with_the_policy_on_her_reply_answers_the_open_question_first(monkeypatch):
    s, notes = _with_open_question(monkeypatch, policy=True)
    note = PENDING_QUESTION_NOTE.format(question="आपका MOQ कितना है?")
    assert note in notes
    assert not any("Not asked or not answered yet" in n for n in notes)  # none of her own questions while one is open
    _, off = _with_open_question(monkeypatch, policy=False)
    assert note not in off  # the switch is off by default: nothing changes
    assert any("Not asked or not answered yet" in n for n in off)  # (... and there her next question is offered)
    _, stale = _with_open_question(monkeypatch, policy=True, earlier_lines=6)
    assert note not in stale  # an old question is not brought back (no nagging)
    s.lines = [_line(1, "delivery कब तक होगी?", what=None)]  # their newest line: this reply answers it anyway
    s.speech_trace = []
    assert not any("asked something earlier" in n for n in s._turn_notes("delivery कब तक होगी?", None, None, None))
