"""The lines she says on every call, in one calm take.

Why this exists (the user, 2026-11-30: "in each line she changes her tone"): Sarvam's voice says the same words differently
every time, and questions most of all. Measured that day: a question came out 2 to 9 semitones above the sentence before
it, at every expressiveness (0.01 to 0.6), with a fixed seed, with or without its "?", and in every v4 voice. She asks a
question at the end of nearly every reply, so her tone seemed to change on every line: typically 3.2 semitones, 50% of them
3 or more (real people on our calls: 1.5, 30%).

The team's questions are the same on every call. So each one, and the short fixed lines (fillers, "और कुछ जानना है आपको?",
...), is made TAKES times and the take closest to her normal pitch is kept on disk: a typical step of 0.8 semitones, 7% of
3 or more. On a call it plays at once and costs nothing (session._her_questions, TTSStream.send_clip).

The greeting belongs here too (the same text came out at 178 to 324 Hz over nine calls, 2026-11-24): the inbound one is in
the set, and an outbound one, made while the phone rings with the customer's name, is made once more when its first take
is far from her normal pitch (calm_take).

Clips are keyed by what is said and how (spoken text, voice, speed, expressiveness, language): a changed question, voice or
speed makes new ones, about Rs 6 for the whole set, a few minutes after startup or the save. Everything else is streamed
as before, and so is a line whose clip isn't ready.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import math
import os
import re
import time
from pathlib import Path
from typing import Any

from ..config import get_settings
from . import preflight
from .audio import voice_pitch, wav_bytes, wav_to_pcm16
from .call_memory import questions_for, spoken_question
from .pressing import QUESTION as CLOSING_QUESTION
from .prompts import CHECK_IN_LINES, HEAR_YOU_REPLY, HELLO_REPLY, LINE_BACK, LISTENING_SOUNDS, OPENING_REPLY
from .sarvam import expressiveness, model_for, one_take, speakable, voice_for

log = logging.getLogger("steady_voice")
settings = get_settings()

RATE = 8000              # phone audio; the browser test call streams every line
TAKES = 4                # per line, the calmest is kept (with 3, each of the team's 11 questions had one within 1.2 semitones)
MAX_LETTERS = 6000       # per run (about Rs 12): a safety stop, a whole set is about 2,800
PAUSE_SEC = 0.3          # between two takes: this is never in a hurry
STARTUP_DELAY_SEC = 60   # so a change made right after a start doesn't pay for the old voice or speed first
SAVE_DELAY_SEC = 20      # several settings saved in a row make one set
RETRY_SEC = 900          # after a failure (no credit, no internet)
MAX_TAKE_CHANGE = 0.35   # a take this much longer or shorter than the others has extra, missing or drawn-out words
TOP_FREE, TOP_WEIGHT = 4.0, 0.25  # a short shrill peak counts a little too (semitones above her normal pitch)
GREETING_TAKES = 2       # per outbound greeting, at most
GOOD_ENOUGH = 2.0        # semitones from her normal pitch: such a greeting needs no second take
# plain statements: their pitch is her normal one
REFERENCE = ("जी, हम आपके brand के लिए custom printed pouch बनाते हैं।", "ठीक है जी, मैंने आपकी details note कर ली हैं।",
             "हमारी team आज आपको call करेगी।")

_BAD_LINE = re.compile(r"Sarvam TTS (?:400|422)\b")  # this text can't be said; anything else (no credit, no internet) stops it

_loop: asyncio.AbstractEventLoop | None = None  # the app's loop (settings saves arrive on worker threads)
_task: asyncio.Task | None = None


# ---------------------------------------------------------------- which lines
def filler_lines(cfg: dict[str, Any]) -> dict[str, str]:
    """Her fillers, as written and as the voice gets them."""
    out: dict[str, str] = {}
    if cfg.get("fillers_enabled", True):
        for w in cfg.get("filler_words") or []:
            word = w.strip().rstrip(".…")
            # a filler plays before the reply exists: one that claims understanding ("समझ गई") is skipped
            if word and "समझ" not in word:
                # said plainly: with "..." the voice drew the word out and pitched it up to 7 semitones above her
                # own voice ("अच्छा..." at 320 Hz against her 200-220 Hz, 2026-11-24)
                out[word] = word + "।"
    return out


def lines(cfg: dict[str, Any]) -> list[str]:
    """Every line that gets a calm take: the inbound greeting, the team's questions, then the short fixed lines. Hindi
    calls only."""
    from .inbound_audio import greeting_text  # (late import: inbound_audio uses this module)

    if not str(cfg.get("language_code") or "hi-IN").startswith("hi"):
        return []
    out = [greeting_text(cfg)]
    out += [spoken_question(key, cfg, False) for _, keys in questions_for(cfg) for key in keys]
    out += [*CHECK_IN_LINES["hindi"], HELLO_REPLY["hindi"], HEAR_YOU_REPLY["hindi"], *OPENING_REPLY.values(), CLOSING_QUESTION,
            LINE_BACK]
    out += filler_lines(cfg).values()
    if cfg.get("listening_sounds", True):
        out += LISTENING_SOUNDS["hindi"]
    return list(dict.fromkeys(t for t in out if t))


# ---------------------------------------------------------------- where they are kept
def _folder() -> Path:
    return settings.recordings_dir.parent / "voice_clips"


def _key(text: str, cfg: dict[str, Any]) -> str:
    voice = voice_for(cfg)
    parts = ("1", speakable(text, cfg), voice, f"{float(cfg.get('tts_pace') or 1.0):.2f}",
             f"{expressiveness(cfg, model_for(voice)):.2f}", str(cfg.get("language_code") or "hi-IN"), str(RATE))
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def _path(text: str, cfg: dict[str, Any], ending: str = "wav") -> Path:
    return _folder() / f"{_key(text, cfg)}.{ending}"


def _write(path: Path, data: bytes) -> None:
    """All of it or nothing: a call never reads half a clip."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def load(text: str, cfg: dict[str, Any]) -> bytes | None:
    """The clip of one line, when it is ready for these settings. Reads a file: call it in a thread."""
    try:
        pcm, got = wav_to_pcm16(_path(text, cfg).read_bytes())
    except OSError:
        return None
    except Exception:  # noqa: BLE001  (a damaged file: the line is made as before)
        log.warning("a voice clip can't be read: %r", text[:40])
        return None
    return pcm if got == RATE and pcm else None


def load_all(cfg: dict[str, Any], rate: int) -> dict[str, bytes]:
    """The clips that are ready for these settings, by line. Reads files: call it in a thread."""
    if rate != RATE:
        return {}
    return {text: pcm for text in lines(cfg) if (pcm := load(text, cfg))}


# ---------------------------------------------------------------- making them
def choose(takes: list[bytes], normal: float) -> tuple[bytes, float] | None:
    """(the calmest take, its distance from her normal pitch in semitones). None when no take can be measured. A take
    whose length is far from the others' is left out: words are missing, added or drawn out."""
    takes = [t for t in takes if t]
    if not takes:
        return None
    middle = sorted(len(t) for t in takes)[len(takes) // 2]
    best: tuple[float, bytes, float] | None = None
    for t in takes:
        pitch = voice_pitch(t, RATE)
        if pitch is None or abs(len(t) - middle) > middle * MAX_TAKE_CHANGE:
            continue
        away = 12 * math.log2(pitch[0] / normal)
        score = abs(away) + TOP_WEIGHT * max(0.0, 12 * math.log2(pitch[1] / normal) - TOP_FREE)
        if best is None or score < best[0]:
            best = (score, t, away)
    return (best[1], best[2]) if best else None


async def _takes(text: str, cfg: dict[str, Any]) -> list[bytes]:
    out = []
    for _ in range(TAKES):
        while _on_a_call():
            await asyncio.sleep(5)  # a live call's voice comes first
        out.append(await one_take(text, cfg, RATE))
        await asyncio.sleep(PAUSE_SEC)
    return out


def _on_a_call() -> bool:
    from .call_manager import manager  # (late import: call_manager imports the session, which imports this module)

    return bool(manager.sessions)


def _reference(cfg: dict[str, Any]) -> Path:
    return _path("|".join(REFERENCE), cfg, "json")


def known_pitch(cfg: dict[str, Any]) -> float | None:
    """Her normal pitch with these settings, once it has been measured."""
    try:
        return float(json.loads(_reference(cfg).read_text(encoding="utf-8"))["hz"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


async def _normal_pitch(cfg: dict[str, Any]) -> float | None:
    """Her normal pitch with these settings: the middle of three plain statements, kept next to the clips."""
    hz = known_pitch(cfg)
    if hz is not None:
        return hz
    found = []
    for text in REFERENCE:
        pitch = voice_pitch(await one_take(text, cfg, RATE), RATE)
        if pitch:
            found.append(pitch[0])
        await asyncio.sleep(PAUSE_SEC)
    if not found:
        return None
    hz = sorted(found)[len(found) // 2]
    _write(_reference(cfg), json.dumps({"hz": round(hz, 1), "voice": voice_for(cfg), "pace": cfg.get("tts_pace")}).encode("utf-8"))
    return hz


async def calm_take(text: str, cfg: dict[str, Any], normal: float) -> bytes:
    """A greeting for one call, made while the phone rings: a second take only when the first is far from her normal
    pitch, then the calmer of the two. Raises when not even the first could be made."""
    takes = [await one_take(text, cfg, RATE)]
    best = choose(takes, normal)
    while (best is None or abs(best[1]) > GOOD_ENOUGH) and len(takes) < GREETING_TAKES:
        try:
            takes.append(await one_take(text, cfg, RATE))
        except Exception as e:  # noqa: BLE001  (the first take is there)
            log.warning("no second take of the greeting: %s", e)
            break
        best = choose(takes, normal)
    if best is not None and len(takes) > 1:
        log.info("greeting: the calmer of %d takes, %+.1f semitones from her normal pitch", len(takes), best[1])
    return best[0] if best is not None else takes[0]


def still_missing(cfg: dict[str, Any]) -> list[str]:
    """The lines without a clip for these settings (a line whose takes can't be measured isn't tried again)."""
    return [t for t in lines(cfg) if not _path(t, cfg).exists() and not _path(t, cfg, "none").exists()]


async def prepare(cfg: dict[str, Any]) -> bool:
    """Make the clips that are missing for these settings, one after the other. False when it stopped early and should be
    tried again later; never raises."""
    if not settings.sarvam_ready:
        return True
    missing = still_missing(cfg)
    if not missing:
        return True
    made = spent = 0
    done = False
    try:
        normal = await _normal_pitch(cfg)
        if normal is None:
            return True
        log.info("voice clips: making %d lines in %d takes each (her normal pitch: %.0f Hz)", len(missing), TAKES, normal)
        for text in missing:
            letters = len(speakable(text, cfg)) * TAKES
            if spent + letters > MAX_LETTERS:
                log.warning("voice clips: stopped after %d letters, the rest is made next time", spent)
                break
            try:
                takes = await _takes(text, cfg)
            except Exception as e:  # noqa: BLE001
                if not _BAD_LINE.search(str(e)):
                    raise
                log.warning("voice clips: %r can't be made (%s), it is streamed", text[:60], e)
                takes = []
            best = choose(takes, normal)
            spent += letters
            if best is None:  # too short to measure: streamed as before, and not paid for again
                _write(_path(text, cfg, "none"), text.encode("utf-8"))
                continue
            _write(_path(text, cfg), wav_bytes(best[0], RATE))
            made += 1
            log.info("voice clip ready: %r (%+.1f semitones from her normal pitch)", text[:60], best[1])
        else:
            done = True
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001  (the lines are streamed as before)
        log.warning("voice clips: stopped (%s), tried again in %d min", e, RETRY_SEC // 60)
        preflight.note_voice_error(e)
    if spent:
        log.info("voice clips: %d of %d lines ready, about Rs %.1f of voice credit", made, len(missing), spent * 20 / 10000)
    return done


# ---------------------------------------------------------------- when they are made
async def _later(cfg: dict[str, Any], delay: float) -> None:
    await asyncio.sleep(delay)
    while not await prepare(cfg):
        await asyncio.sleep(RETRY_SEC)


def _start(cfg: dict[str, Any], delay: float) -> None:
    global _task
    if _task is not None and not _task.done():
        _task.cancel()  # older settings: only the newest are made
    _task = asyncio.get_running_loop().create_task(_later(cfg, delay))


def schedule(cfg: dict[str, Any], delay: float = SAVE_DELAY_SEC) -> None:
    """Thread-safe: make the missing clips for these settings in the background, tried again later when it has to stop.
    Called at startup and after a settings save. Nothing without SARVAM_API_KEY; never raises."""
    global _loop
    try:
        if not settings.sarvam_ready:
            return
        cfg = copy.deepcopy(cfg)
        try:
            loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:  # a settings save, running on a worker thread
            loop = None
        if loop is not None:
            _loop = loop
            _start(cfg, delay)
        elif _loop is not None and not _loop.is_closed():
            _loop.call_soon_threadsafe(_start, cfg, delay)
    except Exception:  # noqa: BLE001
        log.exception("voice clips could not be scheduled")
