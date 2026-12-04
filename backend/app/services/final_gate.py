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

from typing import Any, NamedTuple


class Gate(NamedTuple):
    background: bool   # near-silent: never answered
    noise: bool        # no voice in it: never answered
    level: int         # the older loudness measure
    level2: int        # the one the decision used (the higher of both, with noise_gate_v2)
    share: float       # how voice-like the audio behind it is (0..1)
    v2: bool           # noise_gate_v2 decided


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
    return Gate(background, noise and words <= s.NOISE_MAX_WORDS, level, level2, share, v2)
