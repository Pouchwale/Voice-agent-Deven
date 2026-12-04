"""The gate a final transcript passes before it is answered (moved out of session.py for roadmap B6, unchanged).

A transcript is dropped as near-silent (background: a TV far away, a whisper across the room) or as noise (loud, but no
voice in it), or it is answered. The live call (CallSession's final-transcript branch) and the offline bench
(tools/replay_bench.py) both call `decide`, so the bench replays exactly the rules a call runs.

`session` is a CallSession, or an object that borrows its measuring methods (the bench's replay of a recording,
which has the attributes they read):
_frame_levels, _recent_pcm, noise_tracker, vad, _segment_from, _last_final_at, _last_level, _last_level_v2,
_turn_first_audio, _voice_levels_v2, t (in_rate, channel) and cfg.
"""
from __future__ import annotations

import statistics
import time
from collections import deque
from typing import Any, NamedTuple


class Gate(NamedTuple):
    background: bool   # near-silent: never answered
    noise: bool        # no voice in it: never answered
    level: int         # the older loudness measure
    level2: int        # the one the decision used (the higher of both, with noise_gate_v2)
    share: float       # how voice-like the audio behind it is (0..1)
    v2: bool           # noise_gate_v2 decided
    own: bool | None = None  # roadmap B4 (voice_gate_v1): a near-silent line kept because it is this customer's voice
    pitch: float | None = None  # B4: the line's usual pitch, measured here, while its window is known


def decide(session: Any, now: float, text: str) -> Gate:
    from . import session as s  # (session imports this module)

    words = len(s._norm_words(text))
    level = session._voice_level(now)
    v2 = session._filter_on() and session._noise_gate_v2()
    if v2:  # S-2: against the noise as it is now; a clear sentence as loud as this customer is kept
        # never below the older measure: in noise that rises and falls (traffic) its floor follows the noise's average,
        # while the quiet tenth counts the noise's peaks as voice (WS5 matrix: a soft "हाँ जी" in traffic measured 850
        # the new way, over 900 the old way; on steady noise the old way gave 0)
        level2 = max(level, session._voice_level_v2(now))
        share, active = session._voice_behind(now)
        background = s.background_v2(level2, words, share, session._voice_ref_v2(),
                                     s.settings.min_voice_level)
        noise = not background and active >= s.NO_VOICE_MIN_FRAMES and share <= s.NO_VOICE_SHARE
    else:
        level2 = level
        background = session._is_background(level)
        noise, share = (False, 0.0) if background else session._no_voice(now)
    own = pitch = None
    if s.settings.voice_gate_v1:
        pitch = pitch_of(session, now)
    if background and s.settings.voice_gate_v1 and words >= OWN_MIN_WORDS:
        # B4: quiet, but this customer's own voice (their pitch, a voice-like sound, more than a word): answered
        own = own_voice(session, pitch)
        if not v2 or share == 0.0:
            share, _ = session._voice_behind(now)
        if own and share >= s.KEEP_VOICE_SHARE:
            background = False
    return Gate(background, noise and words <= s.NOISE_MAX_WORDS, level, level2, share, v2, own, pitch)


# ---------------------------------------------------------------- roadmap B4: the customer's own voice (voice_gate_v1)
# Pitch alone does not tell a customer from a background voice (provisional WS5 labels: 2 of 4 background voices were
# within 15% of the customer's pitch), so it only rescues a line that is also voice-like and of more than one word.
# The numbers below wait for the D7 listening labels (tools/replay_bench.py --voice-gate measures them).
OWN_PITCH_NEAR = 0.05     # within this share of the customer's usual pitch: their voice (bench, provisional labels:
                          # 15% lets 3 of the 5 background voices through, 8% and 5% let 2, against 1 with the switch
                          # off; 5% answers 2 more of the 115 customer lines)
OWN_MIN_PITCHES = 3       # answers measured before the usual pitch is trusted
OWN_MIN_WORDS = 2
SAY_AGAIN_EVERY_SEC = 30.0
SAY_AGAIN_LINE = {"hindi": "माफ़ कीजिए, आवाज़ साफ़ नहीं आई, एक बार फिर बताएँगे?",
                  "english": "Sorry, I didn't catch that. Could you say it again?"}


def _pitches(session: Any) -> deque:
    # (kept on the session object without touching its constructor: lane 2 owns this file, not __init__)
    return session.__dict__.setdefault("_voice_pitches", deque(maxlen=12))


def pitch_of(session: Any, now: float) -> float | None:
    """The usual pitch (Hz) of the audio behind the transcript arriving now (the stretch _voice_level reads)."""
    from .audio import voice_pitch

    since = session._words_since(now)
    pcm = b"".join(p for t, p in session._recent_pcm if since <= t <= now)
    found = voice_pitch(pcm, session.t.in_rate) if pcm else None
    return found[0] if found else None


def learn_pitch(session: Any, gate: Gate) -> None:
    """An answered line: its pitch (measured by decide, only with voice_gate_v1) joins this customer's own."""
    if gate.pitch:
        _pitches(session).append(gate.pitch)


def own_voice(session: Any, pitch: float | None) -> bool | None:
    """True: the line's pitch is this customer's; False: another voice; None: not enough to tell."""
    known = _pitches(session)
    if len(known) < OWN_MIN_PITCHES or not pitch:
        return None
    return abs(pitch / statistics.median(known) - 1) <= OWN_PITCH_NEAR


def say_again(session: Any, words: int, now: float | None = None) -> str | None:
    """B4: a dropped line of more than one word gets a short "say that again", at most one every SAY_AGAIN_EVERY_SEC,
    and never over her own reply or a line already waiting for one."""
    from . import session as s

    now = time.monotonic() if now is None else now
    if (not s.settings.voice_gate_v1 or words < OWN_MIN_WORDS or session.ending or session.pending_user
            or session.responding() or session.agent_audible()
            or now - session.__dict__.get("_said_again_at", -1e9) < SAY_AGAIN_EVERY_SEC):
        return None
    session.__dict__["_said_again_at"] = now
    return SAY_AGAIN_LINE["english" if session.english else "hindi"]
