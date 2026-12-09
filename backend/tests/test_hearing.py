"""Pouch names that speech recognition wrote wrong are put right before Tara reads the line (services/hearing.py).

Call 99 (2026-11-30): the customer said "quad seal" seven times and Tara never understood it. Replaying the recording
without key terms gave "cord seal", "code seal", "cord fill", "corduroy pouch", "Godrej pouch", "center filled pouch"."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import TranscriptTurn
from app.services.hearing import put_right
from app.services.order_size import pieces_said, types_mentioned, types_named, types_refused
from app.services.prompts import hello_check, misheard_note, says_already_told
from app.services.session import CallSession

from .fakes import FakeSTT, ScriptedLLM
from .test_humanize_live import REAL_PREFETCH, _session, _wait, fakes  # noqa: F401  (fakes: autouse fixture)

QUAD = frozenset({"quad seal"})


@pytest.mark.parametrize("heard, right", [
    # what the recogniser wrote for call 99, without key terms
    ("अरे मुझे cord fill pouch चाहिए।", "अरे मुझे quad seal pouch चाहिए।"),
    ("मुझे cord seal pouch चाहिए।", "मुझे quad seal pouch चाहिए।"),
    ("अरे मुझे code seal चाहिए, code seal.", "अरे मुझे quad seal चाहिए, quad seal."),
    ("हाँ तो मुझे code seal bag ही चाहिए।", "हाँ तो मुझे quad seal bag ही चाहिए।"),
    ("अरे मुझे कॉर्ड सील चाहिए कॉर्ड सील", "अरे मुझे quad seal चाहिए quad seal"),  # its live (partial) text
    # other calls (21, 37, 77, 82, 99)
    ("Stand up field. Stand up field.", "standup pouch. standup pouch."),
    ("Okay, but हमें 3 side wheel नहीं चाहिए।", "Okay, but हमें 3 side seal नहीं चाहिए।"),
    ("three side silk pouch", "3 side seal pouch"),
    ("मुझे center filled pouch नहीं चाहिए", "मुझे center seal pouch नहीं चाहिए"),
    ("आपका MQ कितना है", "आपका MOQ कितना है"),
    ("ओके आपका क्या MOV रहता है?", "ओके आपका क्या MOQ रहता है?"),
])
def test_clear_sound_alikes_become_the_pouch_type(heard, right):
    assert put_right(heard) == right
    assert put_right(right) == right  # a second pass changes nothing


@pytest.mark.parametrize("said", [
    "quad seal pouch", "Quad Seal bag चाहिए", "quad-seal", "center-seal pouch", "centre seal", "3-side seal pouch", "थ्री साइड सील",
    "center filled chocolate के लिए pouch", "QR code चाहिए pouch पर", "visiting card fill करके दूँगा", "hard card feel चाहिए",
    "pouch पर matte coat feel चाहिए", "quote fill करके भेज दो", "ये form fill करना है क्या?", "good seal होनी चाहिए pouch की",
    "cold seal pouch", "gold foil pouch चाहिए", "heat seal होता है ना", "center में seal चाहिए", "silk saree के लिए pouch",
    "cotton के लिए pouch चाहिए", "मेरी company का नाम Cord Foods है", "कार्ड से payment होगा?", "वो code सही है",
    "3 side में printing होगी?", "charging cord का packet", "MOV file भेजूँ?", "मुझे PC fill pouch नहीं चाहिए", "", "यूज़ करते हैं",
])
def test_other_words_stay_exactly_as_they_were(said):
    assert put_right(said, QUAD) == said and put_right(said) == said


def test_words_that_are_further_off_need_the_type_to_have_come_up():
    for word in ("corduroy", "Godrej", "गोदरेज"):
        assert put_right(f"मुझे {word} pouch चाहिए", QUAD) == "मुझे quad seal pouch चाहिए"
        assert put_right(f"मुझे {word} pouch चाहिए") == f"मुझे {word} pouch चाहिए"
        note = misheard_note(f"मुझे {word} pouch चाहिए")  # never a guess: she asks
        assert note and "quad seal" in note
    assert "ask which one they mean" in misheard_note("मुझे PC fill pouch नहीं चाहिए")
    assert misheard_note("हम Godrej company से लेते हैं") is None and misheard_note("cotton के लिए pouch चाहिए") is None


def test_a_refusal_stays_a_refusal():
    """The key term "quad seal" turned "center seal नहीं चाहिए" into "quad seal नहीं चाहिए" (2026-11-30)."""
    said = put_right("मुझे cord seal pouch चाहिए। मुझे 3 side wheel नहीं चाहिए।", QUAD)
    assert said == "मुझे quad seal pouch चाहिए। मुझे 3 side seal नहीं चाहिए।"
    assert types_named(said) == QUAD
    assert types_named(put_right("मुझे center filled pouch नहीं चाहिए", QUAD)) == frozenset()


def test_types_mentioned_counts_every_mention():
    assert types_mentioned("quad seal pouch क्या होता है?") == QUAD and types_named("quad seal pouch क्या होता है?") == frozenset()
    assert types_mentioned("center seal नहीं चाहिए") == {"center seal"}


# ---------------------------------------------------------------- the types in everyday words
@pytest.mark.parametrize("said, kind", [  # in a practice call she took "टोंटी वाला" (a spout pouch) for 3-side seal
    ("टोंटी वाला", "spout"), ("मुझे ढक्कन वाला pouch चाहिए", "spout"), ("nozzle वाला चाहिए liquid के लिए", "spout"),
    ("pouch with a cap for our juice", "spout"), ("खड़ा रहने वाला pouch", "standup"), ("जो खड़ा हो जाए ऐसा packet", "standup"),
    ("वो pouch जैसा हमारे दुकान में खड़ा रहता है, chain लगा होता है", "standup"), ("stand वाला pouch", "standup"), ("doypack", "standup"),
    ("चेन वाला pouch", "zipper"), ("ज़िप वाला", "zipper"), ("resealable pouch", "zipper"), ("zipper वाला standup pouch", "standup"),
    ("तीन तरफ से सील वाला", "3-side seal"), ("बीच में seal वाला", "center seal"), ("pillow pouch", "center seal"),
    ("back seal pouch चाहिए", "center seal"), ("छोटी पुड़िया चाहिए मुखवास की", "sachet"), ("box pouch चाहिए", "flat bottom"),
    ("चारों तरफ से seal", "other"),  # could be two types: she asks
])
def test_the_way_people_describe_a_pouch_type(said, kind):
    assert types_named(said) == {kind}


@pytest.mark.parametrize("said", [
    "अभी बोतल में बेचते हैं, ढक्कन वाली bottle", "हम दुकान पे खड़े हैं", "चैन से बात करो", "हमारी stores की chain है", "नल का काम करता हूँ",
    "spot UV चाहिए", "पूरी और पकौड़ी के लिए pouch", "आपकी तरफ से कब call आएगा", "cap और t-shirt बनाते हैं हम", "बीच में logo चाहिए",
    "दुकान बंद कर दी", "design पीछे का अभी बाकी है", "zipper क्या होता है?"])
def test_the_same_words_about_something_else(said):
    assert types_named(said) == frozenset()


def test_everyday_types_are_refused_and_counted_like_the_others():
    assert types_refused("टोंटी वाला नहीं चाहिए") == {"spout"} and types_refused("चेन लगा हुआ नहीं चाहिए") == {"zipper"}
    assert types_refused("क्या टोंटी वाला नहीं हो पाएगा?") == frozenset()  # asks for it
    assert pieces_said("मुझे 600 टोंटी वाले pouch चाहिए") == (600, 600)


def test_ready_to_listen_is_no_complaint():
    """"बोलिए, सुन रहा हूँ" got "sorry" and one more question; "आप सुन नहीं रही हो" is the complaint."""
    for said in ("हाँ जी, बोलिये, सुन रहा हूँ.", "जी बोलिए मैं सुन रही हूँ", "हम सुन रहे हैं"):
        assert not says_already_told(said) and hello_check(said) is None, said
    for said in ("आप सुन नहीं रही हो", "सुन भी रही हो क्या?"):
        assert says_already_told(said), said
    assert hello_check("सुन रहे हो?") == hello_check("आप सुन रही हैं क्या?") == "hear_me"  # can she hear them?


def _db_lines(call_id: int) -> list[str]:
    with SessionLocal() as db:
        return list(db.scalars(select(TranscriptTurn.text).where(TranscriptTurn.call_id == call_id,
                                                                 TranscriptTurn.role == "user").order_by(TranscriptTurn.id)))


def test_heer_and_the_saved_transcript_get_the_right_type(monkeypatch):
    async def scenario():
        llm = ScriptedLLM(["जी, coffee beans के लिए quad seal bag best रहेगा।", "जी, quad seal pouch ठीक रहेगा।"])
        s, t = await _session("+919480000201", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.say("coffee beans के लिए चाहिए।")
        await _wait(lambda: len(llm.calls) == 1 and s.state == "listening")
        await stt.say("हमने अभी बात की ना कि मुझे corduroy pouch चाहिए।")  # quad seal has come up: put right
        await _wait(lambda: len(llm.calls) == 2 and s.state == "listening")
        await asyncio.sleep(0.2)
        run.cancel()
        return llm, s, t

    llm, s, t = asyncio.run(scenario())
    right = "हमने अभी बात की ना कि मुझे quad seal pouch चाहिए।"
    assert [m["content"] for m in llm.calls[1] if m["role"] == "user"][-1] == right
    assert _db_lines(s.call_id)[-1] == right
    shown = [e["text"] for e in t.events if e.get("type") == "transcript" and e.get("role") == "user"]
    assert right in shown and not any("corduroy" in x for x in shown)


def test_an_early_reply_still_matches_after_a_repair(monkeypatch):
    """Live text in Hindi letters ("कॉर्ड सील"), final text in English letters ("cord seal"): both become "quad seal", so
    the reply that was started early is used."""
    monkeypatch.setattr(CallSession, "_maybe_prefetch", REAL_PREFETCH)

    async def scenario():
        llm = ScriptedLLM(["जी, quad seal pouch coffee के लिए ठीक रहेगा।"], delay=0.02)
        s, _ = await _session("+919480000202", llm, monkeypatch)
        run = asyncio.create_task(s.run())
        await _wait(lambda: s.greeted and s.state == "listening")
        stt = FakeSTT.instances[-1]
        await stt.on_event("speech_start", {})
        await stt.on_event("partial", {"text": "मुझे कॉर्ड सील चाहिए"})
        await stt.on_event("speech_end", {})
        assert s._prefetch is not None
        await asyncio.sleep(0.2)
        await stt.on_event("final", {"text": "मुझे cord seal चाहिए।"})
        await _wait(lambda: s.turns == 1 and s.state == "listening")
        run.cancel()
        return s, llm

    s, llm = asyncio.run(scenario())
    assert s.prefetch_used == 1 and len(llm.calls) == 1
