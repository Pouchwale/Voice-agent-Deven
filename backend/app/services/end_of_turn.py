"""Roadmap B5: when the customer's turn has ended (setting end_of_turn_v1, off by default).

Today her answer starts when the final transcript arrives, about 0.6-0.7 s after their voice ends (the bench: P50
640 ms), and a line that trails off ("...और") gets a fixed 0.7 s more. With end_of_turn_v1:
- sooner: when they have stopped (speech recognition's end of speech), the newest partial sounds complete, and no final
  has come RELEASE_AFTER_SEC later, the partial is taken as the final (release). The real final, when it comes, is
  dropped if it says the same words (early_reply.same_words); if it says more or other words it is a new line, answered
  as any words after a reply are (about a second slower on those rare lines);
- later: a line that ends on a hesitation ("हम्म", "उम") waits HESITATION_GRACE_SEC, on a connector ("और", "लेकिन")
  CONNECTOR_GRACE_SEC; anything else sounding unfinished keeps today's UNFINISHED_GRACE_SEC.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

log = logging.getLogger("session")

RELEASE_AFTER_SEC = 0.3       # after their end of speech, wait this long for the final before using the partial
STABLE_SEC = 0.25             # ... and only a partial that has not changed for this long (review of d1680e6)
SAME_FINAL_SEC = 2.0          # a final this soon after a release, with the same words, is that release's final (a
                              # final comes ~0.7 s after the voice ends; longer would swallow a real repeat)
CONNECTOR_GRACE_SEC = 1.2
HESITATION_GRACE_SEC = 1.5
_HESITATION_END = {"हम्म", "हम", "अं", "उम", "उह", "अ", "um", "uh", "hmm", "umm", "erm"}


def on() -> bool:
    from .session import settings

    return bool(settings.end_of_turn_v1)


def complete(text: str) -> bool:
    """The words sound like a whole turn: not trailing off, and a question or a sentence of two words or more."""
    from . import session as s

    from .early_reply import _ENGLISH_NUMBERS, _TIMES

    t = text.strip()
    if not t or s.sounds_unfinished(t):
        return False
    words = s._norm_words(t)
    last = words[-1] if words else ""
    if last.isdigit() or last in s._NUMBER_WORDS or last in _ENGLISH_NUMBERS or last in _TIMES:
        return False  # a number may still be growing ("मुझे 500" ... "हज़ार"): never released (review of d1680e6)
    return t.endswith(("?", "？", "।", ".", "!")) or len(words) >= 2


def grace(text: str) -> float:
    """How long to wait for more after a line that sounds unfinished (with end_of_turn_v1)."""
    from . import session as s

    words = s._norm_words(text)
    if words and words[-1] in _HESITATION_END:
        return HESITATION_GRACE_SEC
    if words and words[-1] in s._TRAILING_WORDS:
        return CONNECTOR_GRACE_SEC
    return s.UNFINISHED_GRACE_SEC


def arm(session: Any, now: float) -> None:
    """Their end of speech: in RELEASE_AFTER_SEC, release the newest partial if no final has come."""
    disarm(session)
    session.__dict__["_eot_task"] = asyncio.get_running_loop().create_task(_release_later(session, now))


def disarm(session: Any) -> None:
    task = session.__dict__.pop("_eot_task", None)
    if task is not None and not task.done() and task is not asyncio.current_task():
        task.cancel()


async def _release_later(session: Any, armed_at: float) -> None:
    from . import session as s

    try:
        await asyncio.sleep(RELEASE_AFTER_SEC)
        partial = session._last_partial.strip()
        if (session.ending or session.user_speaking or not partial or not complete(partial)
                or time.monotonic() - session._last_words_at < STABLE_SEC  # (still changing: wait for the final)
                or session._last_final_at > armed_at or not session.greeted or session.greeting_playing
                or session.responding() or session.agent_audible()):
            return
        session.__dict__["_eot_task"] = None
        line = session._open_line
        session.__dict__["_released"] = {"key": s._turn_key(partial), "at": time.monotonic(),
                                         "line": line["n"] if line else None}
        session.__dict__["eot_released"] = session.__dict__.get("eot_released", 0) + 1
        log.info("end of turn on %s: no final %.0f ms after they stopped, the partial is used", session.uuid,
                 RELEASE_AFTER_SEC * 1000)
        await session._on_stt("final", {"text": partial, "released": True})
    except asyncio.CancelledError:
        pass


def repeats_release(session: Any, text: str, now: float) -> bool:
    """A partial after a release that says the released words again (the recogniser re-decoding them): not new speech.
    It must neither open a line, nor stop her answer as a barge-in, nor stay as a partial a later end of speech could
    release (review of d1680e6). Different words are new speech."""
    from . import early_reply
    from . import session as s

    released = session.__dict__.get("_released")
    if released is None or now - released["at"] > SAME_FINAL_SEC or _new_speech(session, released):
        return False
    return s._turn_key(text) == released["key"] or early_reply.same_words(released["key"], text)


def _new_speech(session: Any, released: dict) -> bool:
    """Speech recognition heard speech start after the release: what follows is a new sentence, not its repeat."""
    return getattr(session, "_stt_speech_start_at", 0.0) > released["at"]


def late_final_is_known(session: Any, text: str, now: float) -> bool:
    """The real final after a release: True when it says the words already answered (it is then dropped)."""
    from . import early_reply
    from . import session as s

    released = session.__dict__.pop("_released", None)
    if released is None or now - released["at"] > SAME_FINAL_SEC:
        return False
    final = s._turn_key(text)
    if final == released["key"] or early_reply.same_words(released["key"], text):
        log.info("end of turn on %s: the late final says the same words", session.uuid)
        # nothing of it is left to answer again (review of d1680e6): no partial a later end of speech could release,
        # and the line a repeated partial opened joins the released one (roadmap B1)
        if not _new_speech(session, released):
            # (a new sentence begun since keeps its own line and partial: review of the fix, lane 1)
            session._last_partial = ""
            line, session._open_line = session._open_line, None
            if line is not None and released.get("line") and line["n"] != released["line"]:
                session._line_is(line, "joined", text)
                line["into"] = released["line"]
        session.__dict__["eot_same"] = session.__dict__.get("eot_same", 0) + 1
        return True
    session.__dict__["eot_changed"] = session.__dict__.get("eot_changed", 0) + 1
    log.info("end of turn on %s: the late final says more (%r vs %r): answered as new words", session.uuid,
             released["key"], final)
    return False
