"""Sarvam AI speech services.

STT  : Saaras v3 realtime WebSocket  wss://api.sarvam.ai/speech-to-text-realtime/ws
       client -> {"event":"audio_input","audio":b64} | {"event":"ping"} | {"event":"end"}
       server -> session.begin, vad.speech_start, vad.speech_end, transcript.partial,
                 transcript.final {text}, pong, session.end, error {code,is_fatal,message}
TTS  : Bulbul v3 WebSocket  wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v3&send_completion_event=true
       client -> {"type":"config","data":{...}} then {"type":"text","data":{"text":...}}, {"type":"flush"}, {"type":"ping"}
       server -> {"type":"audio","data":{"audio":b64,"content_type":...}}, {"type":"event","data":{"event_type":"final"}}, {"type":"error",...}
       2,500 characters per WebSocket session -> one socket per agent reply.
TTS  : REST POST /text-to-speech -> {"audios":[b64 wav]} (cached clips: greeting, fillers, silence prompts)
Auth : header  api-subscription-key: <key>
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import contextvars
import functools
import json
import logging
import re
import time
import urllib.parse
from collections import OrderedDict
from typing import Awaitable, Callable

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from ..config import get_settings
from .audio import (STREAM_VOICE_LEVEL, V4_VOICE_LEVEL, SilenceLimiter, match_loudness, parse_wav_header_any,
                    resample_once, trim_clip)
from . import metering, stt_vocabulary
from .hindi_words import english_in_devanagari, has_hindi
from .numbers import LONG_DIGITS, speak_numbers_hindi
from . import redact

log = logging.getLogger("sarvam")
settings = get_settings()

# Bulbul v3 speakers (lowercase ids, from Sarvam docs). Gender per Sarvam voice guide.
BULBUL_V3_VOICES: list[dict] = [
    *[{"id": v, "name": v.title(), "gender": "female"} for v in (
        "suhani", "priya", "ishita", "neha", "ritu", "simran", "kavya", "shreya",
        "roopa", "tanya", "shruti", "kavitha", "rupali")],
    *[{"id": v, "name": v.title(), "gender": "male"} for v in (
        "shubh", "ashutosh", "aditya", "rahul", "rohan", "amit", "dev", "ratan", "manan", "sumit",
        "kabir", "aayan", "advait", "anand", "tarun", "sunny", "mani", "gokul", "vijay", "mohit",
        "rehan", "soham", "varun")],
]
for _v in BULBUL_V3_VOICES:
    _v["model"] = "bulbul:v3"

# Bulbul v4-flash female personas (id = name_language_style; Sarvam docs, Nov 2026). Same streaming
# protocol and speed as v3 (measured 2026-11-13: first audio ~220 ms at 8 kHz linear16).
V4_MODEL = "bulbul:v4-flash"
# Their expressiveness ("temperature", 0.01-1.0). It used not to be sent (we took it that v4 ignores it), so Sarvam's
# 0.6 applied. A small help, not the cure for her changing tone (measured 2026-11-30): with 0.1 the pitch of plain
# sentences spreads a little less (about 2.4 -> 1.8-2.0 semitones), but a question still jumps 2 to 9 semitones at
# random at every expressiveness. That is what steady_voice.py is for. Fixed here, not the Settings slider, so nobody
# can make it worse by accident.
V4_TEMPERATURE = 0.1
BULBUL_V4_VOICES: list[dict] = [
    {"id": vid, "name": name, "gender": "female", "model": V4_MODEL} for vid, name in (
        ("aparna_hi_customer", "Aparna (v4) · customer care"),  # Sarvam's top pick for Hindi sales
        ("aarti_hi_customer", "Aarti (v4) · customer care"),
        ("ritu_hi_customer_warm", "Ritu (v4) · warm"),
        ("ritu_hi_sales", "Ritu (v4) · sales"),
        ("simran_hi_sales", "Simran (v4) · sales"),
        ("ishita_enhi_customer", "Ishita (v4) · Hinglish"),
        ("shalini_enhi_customer", "Shalini (v4) · Hinglish"),
        ("simran_enhi_customer", "Simran (v4) · Hinglish"),
        ("sarika_hi_conversation", "Sarika (v4) · conversational"),
        ("suhani_hi_social", "Suhani (v4) · lively"),
    )
]
ALL_VOICES = BULBUL_V3_VOICES + BULBUL_V4_VOICES
VALID_VOICES = {v["id"] for v in ALL_VOICES}
_V4_IDS = {v["id"] for v in BULBUL_V4_VOICES}


def voice_for(cfg: dict) -> str:
    v = (cfg.get("voice") or "").strip().lower()
    if v in VALID_VOICES:
        return v
    return "priya" if cfg.get("agent_gender", "female") == "female" else "shubh"


def model_for(voice: str) -> str:
    """Bulbul model that owns this speaker id (v4 persona ids look like name_hi_style)."""
    return V4_MODEL if voice in _V4_IDS else settings.sarvam_tts_model


def expressiveness(cfg: dict, model: str) -> float:
    """How much her tone moves: one low, fixed value for the v4 voices, the Settings slider for the older v3 voices."""
    if model == V4_MODEL:
        return V4_TEMPERATURE
    return max(0.01, min(1.0, float(cfg.get("tts_temperature") or 0.6)))


def _headers() -> dict[str, str]:
    return {"api-subscription-key": settings.sarvam_api_key}


def _tts_lang(cfg: dict) -> str:
    code = cfg.get("language_code") or "hi-IN"
    return code if code != "auto" else "hi-IN"


# =====================================================================
# Text -> what the voice should actually say
# =====================================================================
_RULE_SPLIT = re.compile(r"\s*(?:=|->|→)\s*")
_MARKUP = re.compile(r"[*#`~|<>\[\]{}_]+")  # never meant to be read aloud

# The company name, "Pouch Wale", is always said "पाउच वाले" (two words: the team's spelling, 2026-11-25), however it
# was written: "PouchWale", "Pouch Wale", "pouchwale", "Pouch-Wale", "पाउचवाले", "पौचवाले"... Built in (not a Settings
# rule), so it can't be deleted or mistyped, and applied after the team's own pronunciation fixes (a rule for the
# email address still works: its "पाउचवाले" is said "पाउच वाले" too). Measured on 2026-11-19 with the Sarika (v4)
# voice, each take sent back through speech recognition: written in English letters with a space ("Pouch Wale") the
# Hindi voice said "पूच / टॉउच वाले", so English letters never reach a Hindi voice; "पाउचवाले" was heard as "पाउच
# वाले" in 5 of 5 takes and "पाउच वाले" in 4 of 5. The team chose "पाउच वाले" on 2026-11-25 (voice now Aparna).
_BRAND_LATIN = re.compile(r"(?<![A-Za-z0-9])pouch[\s_-]*waa?ley?(?![A-Za-z0-9])", re.IGNORECASE)
_BRAND_DEVANAGARI = re.compile(r"(?:पाउच|पौच|पोच|पूच)\s*वाले")
BRAND_SPOKEN_DEVANAGARI = "पाउच वाले"  # Hindi / Marathi voices
BRAND_SPOKEN_LATIN = "Pouch Waale"     # English (and the other languages' voices)


def _say_brand(text: str, lang: str) -> str:
    if lang.startswith(("hi", "mr")):
        return _BRAND_DEVANAGARI.sub(BRAND_SPOKEN_DEVANAGARI, _BRAND_LATIN.sub(BRAND_SPOKEN_DEVANAGARI, text))
    return _BRAND_LATIN.sub(BRAND_SPOKEN_LATIN, _BRAND_DEVANAGARI.sub(BRAND_SPOKEN_LATIN, text))


@functools.lru_cache(maxsize=32)
def _pronunciation_rules(lines: tuple[str, ...]) -> list[tuple[re.Pattern, str]]:
    rules: list[tuple[re.Pattern, str]] = []
    for line in lines:
        parts = _RULE_SPLIT.split(str(line).strip(), maxsplit=1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            src = re.escape(parts[0].strip())
            rules.append((re.compile(rf"(?<!\w){src}(?!\w)", re.IGNORECASE), parts[1].strip()))
    rules.sort(key=lambda r: len(r[0].pattern), reverse=True)  # "PouchWale India" before "PouchWale"
    return rules


def _hindi_voice(cfg: dict) -> bool:
    """A Hindi persona ("sarika_hi_conversation") in a Hindi call. Hinglish personas ("ishita_enhi_customer") are made
    for English words in English letters, and English calls read them as written."""
    return _tts_lang(cfg).startswith("hi") and "_hi_" in voice_for(cfg)


# "sorryyy", "thank youuu": a stretched word is said in a stretched, different tone ("www" is not one)
_STRETCHED = re.compile(r"([a-vx-zऀ-ॣ।])\1{2,}")


def english_text_cfg(cfg: dict) -> dict:
    """How an English sentence is written for the voice: no Hindi-spelled fixes ("MOQ = एम ओ क्यू"), no Hindi numbers."""
    rules = [r for r in cfg.get("pronunciations") or [] if not has_hindi(str(r))]
    return {**cfg, "language_code": "en-IN", "pronunciations": rules}


_ENGLISH_WORDS = re.compile(r"[A-Za-z]{2,}(?:\W+[A-Za-z]{2,}){2,}")  # three English words in a row
# ... and at least one of the small words every English sentence has: a list of pouch names is no sentence
_ENGLISH_GRAMMAR = re.compile(r"(?i)(?<![A-Za-z])(?:i|you|we|they|it|is|are|was|will|would|can|could|do|does|the|an?|to|"
                              r"for|of|your|our|my|this|that|please|thank|thanks|what|how|when|which)(?![A-Za-z])")


def english_sentence(text: str) -> bool:
    """A sentence in English only: three English words in a row, one of English's small words, and no Hindi ("Got it! I
    will schedule a call ..."). A Hindi sentence with English words in it ("MOQ 1000 pieces है") is not one, nor a list
    of names ("quad seal bag, standup pouch, spout pouch": its Devanagari spellings keep the Hindi voice's tone)."""
    return (bool(text) and not has_hindi(text) and _ENGLISH_WORDS.search(text) is not None
            and _ENGLISH_GRAMMAR.search(text) is not None)


def speakable(text: str, cfg: dict) -> str:
    """Text as it should be spoken: pronunciation fixes ("GST = जी एस टी") applied, the company name always as
    "पाउच वाले" (_say_brand), numbers as a person says them ("10,000" -> "दस हज़ार" in Hindi calls), phone numbers
    and other long digit strings never read out, stretched words ("sorryyy") said normally, stray markup removed.
    Only the audio uses this; transcripts keep the original spelling.

    S2-5: a sentence with no Hindi at all on a Hindi call (an English reply the session didn't mark as one, or the REST
    voice's fallback) is read like an English reply when SPEAKABLE_ENGLISH_V1 is on (the company name still "पाउच
    वाले": the Hindi voice says it right only in Devanagari, 19 Nov); off, it is only logged."""
    brand_lang = _tts_lang(cfg)
    if _tts_lang(cfg).startswith("hi") and english_sentence(text):
        if settings.speakable_english_v1:
            cfg = english_text_cfg(cfg)
        else:
            log.info("speakable: an English sentence on a Hindi call, read as before (SPEAKABLE_ENGLISH_V1 off): %r",
                     text[:60])
    out = _STRETCHED.sub(r"\1", text)
    for pattern, spoken in _pronunciation_rules(tuple(cfg.get("pronunciations") or ())):
        out = pattern.sub(spoken, out)
    out = _say_brand(out, brand_lang)
    out = speak_numbers_hindi(out) if _tts_lang(cfg).startswith("hi") else LONG_DIGITS.sub("", out)
    if _hindi_voice(cfg):
        out = english_in_devanagari(out)  # "pieces" -> "पीसेस": a Hindi voice changes tone on English letters
    out = _MARKUP.sub(" ", out)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


# =====================================================================
# REST TTS (cached short clips)
# =====================================================================
_http: httpx.AsyncClient | None = None


def http() -> httpx.AsyncClient:
    global _http
    if _http is None:
        _http = httpx.AsyncClient(base_url=settings.sarvam_base_url, timeout=20.0,
                                  limits=httpx.Limits(max_connections=20, max_keepalive_connections=10))
    return _http


class _LRU(OrderedDict):
    def __init__(self, maxsize: int = 256):
        super().__init__()
        self.maxsize = maxsize

    def get_item(self, key):
        if key in self:
            self.move_to_end(key)
            return self[key]
        return None

    def put(self, key, value):
        self[key] = value
        self.move_to_end(key)
        while len(self) > self.maxsize:
            self.popitem(last=False)


_clip_cache = _LRU(400)


def _clip_key(text: str, cfg: dict, sample_rate: int) -> tuple:
    return (text, voice_for(cfg), round(float(cfg.get("tts_pace") or 1.0), 2),
            round(float(cfg.get("tts_temperature") or 0.6), 2), sample_rate, _tts_lang(cfg))


def forget_clip(text: str, cfg: dict, sample_rate: int) -> None:
    """Drop a kept take, so the next request for this line gets a fresh one."""
    _clip_cache.pop(_clip_key(speakable(text.strip(), cfg), cfg, sample_rate), None)


async def tts_rest(text: str, cfg: dict, sample_rate: int) -> bytes:
    """Synthesize `text` -> mono PCM16 at `sample_rate`. Cached by (text, voice, pace, temp, rate)."""
    text = speakable(text.strip(), cfg)
    if not text:
        return b""
    key = _clip_key(text, cfg, sample_rate)
    cached = _clip_cache.get_item(key)
    if cached is not None:
        return cached
    # (a take that is nothing but silence is not kept: the next request for this line gets a fresh one)
    out = await _synthesize(text, cfg, sample_rate)
    if out:
        _clip_cache.put(key, out)
    return out


async def one_take(text: str, cfg: dict, sample_rate: int) -> bytes:
    """A fresh take of a line, never from the cache (steady_voice makes several and keeps the calmest)."""
    text = speakable(text.strip(), cfg)
    return await _synthesize(text, cfg, sample_rate) if text else b""


LIVE_REST_SEC = 5.0  # (CHAT_3's G3) a live sentence's REST request; a clip made ahead of time keeps the client's 20 s
# Set while a sentence of a reply is said through the REST voice on a call (session._play_rest: its socket failed)
LIVE_SENTENCE: contextvars.ContextVar[bool] = contextvars.ContextVar("live_sentence", default=False)


async def _post_tts(body: dict) -> httpx.Response:
    """The REST voice request. A live sentence with VOICE_REST_RETRY on: LIVE_REST_SEC, and once more after a timeout, a
    network error or a 5xx (the caller would otherwise say nothing for up to 20 s, or not at all)."""
    if not (LIVE_SENTENCE.get() and settings.voice_rest_retry):
        return await http().post("/text-to-speech", json=body, headers=_headers())
    for attempt in (1, 2):
        try:
            resp = await http().post("/text-to-speech", json=body, headers=_headers(), timeout=LIVE_REST_SEC)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            if attempt == 2:
                raise
            log.warning("REST voice failed (%s): once more", type(e).__name__)
            continue
        if resp.status_code < 500 or attempt == 2:
            return resp
        log.warning("REST voice %s: once more", resp.status_code)
    raise AssertionError("unreachable")


async def _synthesize(text: str, cfg: dict, sample_rate: int) -> bytes:
    """One request to the voice for text that is already `speakable`."""
    if not settings.sarvam_ready:
        raise RuntimeError("SARVAM_API_KEY is not set")
    voice = voice_for(cfg)
    pace = float(cfg.get("tts_pace") or 1.0)
    model = model_for(voice)
    body = {
        "text": text[:2500],
        "target_language_code": _tts_lang(cfg),
        "speaker": voice,
        "model": model,
        "pace": max(0.5, min(2.0, pace)),
        "temperature": expressiveness(cfg, model),
        "speech_sample_rate": sample_rate if sample_rate in (8000, 16000, 22050, 24000) else 24000,
    }
    resp = await _post_tts(body)
    if resp.status_code >= 300:
        raise RuntimeError(f"Sarvam TTS {resp.status_code}: {resp.text[:200]}")
    metering.add_voice(len(body["text"]))  # what the voice charges for, on the call this is for (roadmap F1)
    audios = resp.json().get("audios") or []
    pcm = bytearray()
    rate = body["speech_sample_rate"]
    for b64 in audios:
        raw = base64.b64decode(b64)
        parsed = parse_wav_header_any(raw)
        if parsed:
            chunk, rate = parsed
        else:
            chunk = raw
        pcm.extend(chunk)
    # same loudness as the streamed voice: the REST voice is 1.5-2x louder (see audio.match_loudness)
    return match_loudness(trim_clip(resample_once(bytes(pcm), rate, sample_rate), sample_rate), sample_rate,
                          V4_VOICE_LEVEL if model == V4_MODEL else STREAM_VOICE_LEVEL)


# =====================================================================
# Streaming TTS (one socket per agent reply)
# =====================================================================
class TTSStream:
    """Bulbul v3 WebSocket session for one agent reply.

    Use: `await connect()` (can run while the LLM thinks), `await send_sentence()` per
    sentence, `await finish()` after the last one; audio arrives on `on_audio(pcm16)`.
    `done` is set once all requested audio was received (or on error/close).
    """

    def __init__(self, cfg: dict, sample_rate: int, on_audio: Callable[[bytes], Awaitable[None]]):
        self.cfg = cfg
        self.text_cfg = cfg  # how the text is written for it (an English reply on a Hindi call: english_text_cfg)
        self.rate = sample_rate
        self.on_audio = on_audio
        self.ws: ClientConnection | None = None
        self.done = asyncio.Event()
        self.error: str | None = None
        self._reader: asyncio.Task | None = None
        self._pinger: asyncio.Task | None = None
        self._flushes = 0
        self._finals = 0
        self._finished = False
        self._last_audio = 0.0
        self._last_flush = 0.0
        self._chars = 0
        self._wav_header_pending = True
        self._carry = b""
        self._limiter = SilenceLimiter(sample_rate)  # a long silent stretch never reaches the call
        self.audio_bytes = 0
        self.sent: list[str] = []
        self._clips: dict[int, bytes] = {}  # ready-made lines that wait for their turn, by their place in `sent` (from 1)
        # called with the number of sentences finished so far, after each sentence's audio (natural pauses)
        self.on_sentence_end: Callable[[int], Awaitable[None]] | None = None

    async def connect(self) -> None:
        voice = voice_for(self.cfg)
        model = model_for(voice)
        q = urllib.parse.urlencode({"model": model, "send_completion_event": "true"})
        url = f"{settings.sarvam_ws_url}/text-to-speech/ws?{q}"
        self.ws = await connect(url, additional_headers=_headers(), open_timeout=8, close_timeout=CLOSE_SEC,
                                ping_interval=None, max_size=8 * 1024 * 1024, compression=None)
        config = {
            "type": "config",
            "data": {
                "speaker": voice,
                "language_code": _tts_lang(self.cfg),
                "pace": max(0.5, min(2.0, float(self.cfg.get("tts_pace") or 1.0))),
                "temperature": expressiveness(self.cfg, model),
                "speech_sample_rate": self.rate,
                "output_audio_codec": "linear16",
                "min_buffer_size": 30,
                "max_chunk_length": 200,
            },
        }
        await self.ws.send(json.dumps(config))
        self._reader = asyncio.create_task(self._read_loop())
        self._pinger = asyncio.create_task(self._keepalive())

    async def _keepalive(self) -> None:
        """A pre-opened spare socket may sit idle while the customer talks: keep it alive."""
        try:
            while not self.done.is_set():
                await asyncio.sleep(8)
                if self.ws is not None and not self._chars:
                    await self.ws.send(json.dumps({"type": "ping"}))
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001  (socket gone: _read_loop marks done)
            pass

    async def send_sentence(self, text: str) -> None:
        """Queue one sentence. Raises if the socket is gone, so the caller can use the REST voice."""
        original = text.strip()
        text = speakable(original, self.text_cfg)
        if not text:
            return
        if self.ws is None or self.done.is_set():
            raise RuntimeError(self.error or "TTS socket is closed")
        if self._chars + len(text) > 2400:  # per-session character budget
            raise RuntimeError("TTS session character budget reached")
        self._chars += len(text)
        self.sent.append(original)  # REST fallback re-applies speakable() itself
        await self.ws.send(json.dumps({"type": "text", "data": {"text": text}}))
        metering.add_voice(len(text))  # (roadmap F1)
        await self.ws.send(json.dumps({"type": "flush"}))
        self._flushes += 1
        self._last_flush = time.monotonic()

    async def send_clip(self, text: str, pcm: bytes) -> None:
        """Queue a ready-made line (steady_voice): it plays once everything sent before it has arrived, and counts like a
        sentence. Raises if the socket is gone, so the caller can play it the other way."""
        if self.ws is None or self.done.is_set():
            raise RuntimeError(self.error or "TTS socket is closed")
        self.sent.append(text.strip())
        self._flushes += 1
        self._clips[self._flushes] = pcm
        self._last_flush = time.monotonic()
        await self._play_clips()

    async def _play_clips(self) -> None:
        """Every ready-made line whose turn has come."""
        while (pcm := self._clips.pop(self._finals + 1, None)) is not None:
            self._last_audio = time.monotonic()
            self.audio_bytes += len(pcm)
            await self.on_audio(pcm)
            await self._sentence_done()

    async def _sentence_done(self) -> None:
        self._finals += 1
        if self.on_sentence_end is not None:
            with contextlib.suppress(Exception):
                await self.on_sentence_end(self._finals)
        if self._finished and self._finals >= self._flushes:
            self.done.set()

    @property
    def unfinished_sentences(self) -> list[str]:
        """Sentences whose audio never fully arrived (Sarvam sends one 'final' event per flush)."""
        return self.sent[self._finals:]

    async def finish(self, timeout: float = 20.0) -> None:
        """Wait until every flushed sentence got its 'final' event (or the socket died)."""
        self._finished = True
        if self._finals >= self._flushes:
            self.done.set()
        deadline = time.monotonic() + timeout
        while not self.done.is_set() and time.monotonic() < deadline:
            # safety net only: Sarvam sends one 'final' per flush (measured), so this rarely triggers
            if time.monotonic() - max(self._last_audio, self._last_flush) > 5.0:
                self.error = self.error or "TTS stopped sending audio"
                break
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.done.wait(), 0.1)
        self.done.set()

    def _decode(self, raw: bytes, content_type: str) -> bytes:
        ct = (content_type or "").lower()
        if raw[:4] == b"RIFF":
            parsed = parse_wav_header_any(raw)
            if parsed:
                pcm, rate = parsed
                return resample_once(pcm, rate, self.rate)
        if "mp3" in ct or "mpeg" in ct or raw[:3] == b"ID3":
            self.error = "TTS returned MP3 audio; expected linear16"
            return b""
        data = self._carry + raw
        if len(data) % 2:
            self._carry, data = data[-1:], data[:-1]
        else:
            self._carry = b""
        return data

    async def _received(self, pcm: bytes) -> None:
        if not pcm:
            return
        self._last_audio = time.monotonic()
        self.audio_bytes += len(pcm)
        pcm = self._limiter.feed(pcm)
        if pcm:
            await self.on_audio(pcm)

    async def _read_loop(self) -> None:
        assert self.ws is not None
        try:
            async for msg in self.ws:
                if isinstance(msg, bytes):
                    await self._received(self._decode(msg, ""))
                    continue
                data = json.loads(msg)
                mtype = data.get("type")
                if mtype == "audio":
                    d = data.get("data") or {}
                    await self._received(self._decode(base64.b64decode(d.get("audio") or ""), d.get("content_type", "")))
                elif mtype == "event":
                    if (data.get("data") or {}).get("event_type") == "final":
                        rest = self._limiter.flush()
                        if rest:
                            await self.on_audio(rest)
                        await self._sentence_done()
                        await self._play_clips()
                elif mtype == "error":
                    self.error = str((data.get("data") or {}).get("message") or data)[:300]
                    log.warning("TTS error: %s", self.error)
                    self.done.set()
        except ConnectionClosed as e:
            if self._finals < self._flushes or not self._finished:
                # closed by the server before all audio arrived (or while idle as a spare)
                self.error = self.error or f"TTS socket closed ({e.rcvd.code if e.rcvd else 'no code'})"
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.error = redact.redact(e)
            log.exception("TTS read loop failed")
        finally:
            self.done.set()

    async def close(self) -> None:
        self.done.set()
        if self._reader:
            self._reader.cancel()
        if self._pinger:
            self._pinger.cancel()
        if self.ws is not None:
            await close_quickly(self.ws)


# =====================================================================
# Closing sockets
# =====================================================================
# A live socket closes in a fraction of a second. On call 100 (2026-12-01) our network was gone, and waiting for two dead
# ones, one after the other, kept the call from being saved and scored for 18 s.
CLOSE_SEC = 1.5


async def close_quickly(ws: ClientConnection, last: str | None = None) -> None:
    """Send the last message, if there is one, and close the socket. One that doesn't close in CLOSE_SEC is cut off."""
    try:
        async with asyncio.timeout(CLOSE_SEC):
            if last is not None:
                with contextlib.suppress(Exception):
                    await ws.send(last)
            with contextlib.suppress(Exception):
                await ws.close()
    except TimeoutError:
        with contextlib.suppress(Exception):
            ws.transport.abort()


# =====================================================================
# Realtime STT
# =====================================================================
def stt_hints(model: str, keyterms: str | list[str], prompt: str) -> dict[str, str]:
    """Optional vocabulary hints for the realtime STT URL. keyterms: up to 50 terms of up to 64 characters (a
    comma-separated string, or a list: stt_vocabulary), sent only to saaras:v4 (saaras:v3-realtime rejects them as
    invalid_request and the call would get no transcripts). prompt: a terminology hint applied to final transcripts."""
    out: dict[str, str] = {}
    given = keyterms if isinstance(keyterms, list) else (keyterms or "").split(",")
    terms = list(dict.fromkeys(t.strip()[:64] for t in given if t.strip()))[:50]
    if terms and str(model).startswith("saaras:v4"):
        out["keyterms"] = json.dumps(terms, ensure_ascii=False)
    if (prompt or "").strip():
        out["prompt"] = prompt.strip()
    return out


ALIVE_SEC = 1.5  # a live connection answers a ping in a fraction of this
PING_SEC = 8.0   # how often we ping speech recognition (it answers "pong")
QUIET_SEC = 20.0  # (CHAT_3's G2, before 14 Dec) kept for reference: 20 s came after the silence goodbye (about 13 s)
# STT_SILENCE_CHECK (14 Dec 2026): health is judged by the server's answer to our ping, which comes whether the customer
# speaks, is silent or there is shop noise (a live connection answers within a fraction of ALIVE_SEC; the check after a
# dropped line, check(), relies on the same). With the switch on, a ping goes every PROBE_SEC; PROBE_MISSES unanswered
# pings in a row (at most about 2 x (PROBE_SEC + ALIVE_SEC) = 9 s) mean a dead connection, and it is replaced.
PROBE_SEC = 3.0
PROBE_MISSES = 2


class RealtimeSTT:
    """Saaras v3 realtime streaming STT with server-side VAD and partial transcripts."""

    def __init__(
        self,
        *,
        sample_rate: int,
        encoding: str,  # "mulaw" | "linear16"
        language_code: str,
        on_event: Callable[[str, dict], Awaitable[None]],
    ):
        self.rate = sample_rate
        self.encoding = encoding
        self.language_code = language_code or "hi-IN"
        self.on_event = on_event  # (kind, payload): speech_start, speech_end, partial, final, error
        self.ws: ClientConnection | None = None
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=500)
        self._tasks: list[asyncio.Task] = []
        self._closing = False
        self.connected = asyncio.Event()
        self.failed = False
        self._last_partial = ""
        self._heard_at = 0.0  # when the server last sent anything
        self.sent_bytes = 0  # the sound sent to Sarvam (roadmap F1: audio_sec)
        self._sent_at = 0.0  # when sound last went to it
        self.replaced = 0    # connections given up because they answered nothing (STT_SILENCE_CHECK)
        self.misses = 0      # pings in a row the current connection has not answered
        # True while nothing comes from the phone either: our own network is the problem, and giving up ends the call
        self.keep_trying: Callable[[], bool] = lambda: False

    @property
    def audio_sec(self) -> float:
        """Seconds of sound sent to speech recognition (what Sarvam charges for)."""
        return self.sent_bytes / (self.rate * (1 if self.encoding == "mulaw" else 2)) if self.rate else 0.0

    def _url(self) -> str:
        q = {
            "model": settings.sarvam_stt_model,
            "language_code": self.language_code,
            "mode": settings.sarvam_stt_mode,
            "stream_type": settings.sarvam_stt_stream_type,
            "encoding": self.encoding,
            "sample_rate": str(self.rate),
            "endpointing": "vad",
            "silence_duration_ms": str(settings.sarvam_stt_silence_ms),
            "min_speech_duration_ms": "200",
        }
        keyterms: str | list[str] = settings.sarvam_stt_keyterms
        if settings.stt_keyterms:  # S2-2 switch, off: the vocabulary built from the knowledge base and Settings
            keyterms = stt_vocabulary.for_call() or keyterms
        q.update(stt_hints(settings.sarvam_stt_model, keyterms, settings.sarvam_stt_prompt))
        return f"{settings.sarvam_ws_url}/speech-to-text-realtime/ws?{urllib.parse.urlencode(q)}"

    async def start(self) -> None:
        self._tasks.append(asyncio.create_task(self._run()))

    def send_audio(self, chunk: bytes) -> None:
        if self._closing or not chunk:
            return
        try:
            self._queue.put_nowait(chunk)
        except asyncio.QueueFull:  # STT backlog: drop oldest, keep realtime
            with contextlib.suppress(asyncio.QueueEmpty):
                self._queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                self._queue.put_nowait(chunk)

    async def _run(self) -> None:
        attempts = 0
        while not self._closing:
            try:
                async with connect(self._url(), additional_headers=_headers(), open_timeout=8, close_timeout=CLOSE_SEC,
                                   ping_interval=None, compression=None, max_size=2 * 1024 * 1024) as ws:
                    self.ws = ws
                    self.connected.set()
                    writer = asyncio.create_task(self._writer(ws))
                    pinger = asyncio.create_task(self._pinger(ws))
                    try:
                        if await self._reader(ws):
                            attempts = 0  # healthy session: only real traffic resets the retry budget
                    finally:
                        writer.cancel()
                        pinger.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("STT connection error: %s", e)
            self.ws = None
            if self._closing:
                break
            attempts += 1
            if attempts > 4:
                if not self.keep_trying():
                    self.failed = True
                    await self._emit("error", {"message": "Speech recognition connection lost"})
                    break
                attempts = 1  # our own network is down: counted afresh
            await asyncio.sleep(min(0.3 * attempts, 1.5))

    async def check(self) -> None:
        """The phone line was down for a moment: is this connection still alive? The server answers our ping ("pong"), so
        one that says nothing for ALIVE_SEC is replaced at once: its unsent sound would be tried again only after about
        as long as the break took, and nothing they say would be heard until then. One that answers stays, because it may
        be in the middle of their sentence. Their sound waits in the queue meanwhile."""
        ws, asked = self.ws, time.monotonic()
        if ws is not None:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(ALIVE_SEC):
                    await ws.send(json.dumps({"event": "ping"}))
                    while self._heard_at < asked:
                        await asyncio.sleep(0.05)
                return
        if self._closing or self.failed or self.ws is not ws:
            return  # (the call is over, or it has connected again on its own)
        log.warning("speech recognition doesn't answer after the line was down: connecting again")
        self.ws = None
        if ws is not None:
            with contextlib.suppress(Exception):
                ws.transport.abort()
        for t in self._tasks:
            t.cancel()
        self._tasks = [asyncio.create_task(self._run())]

    async def _writer(self, ws: ClientConnection) -> None:
        # batch ~60 ms per message (the phone provider sends 20 ms frames)
        bytes_per_ms = self.rate / 1000 * (1 if self.encoding == "mulaw" else 2)
        target = int(bytes_per_ms * 60)
        buf = bytearray()
        while True:
            chunk = await self._queue.get()
            if chunk is None:
                break
            buf.extend(chunk)
            while not self._queue.empty() and len(buf) < target:
                nxt = self._queue.get_nowait()
                if nxt is None:
                    break
                buf.extend(nxt)
            if len(buf) >= target or self._queue.empty():
                await ws.send(json.dumps({"event": "audio_input", "audio": base64.b64encode(bytes(buf)).decode()}))
                self.sent_bytes += len(buf)
                self._sent_at = time.monotonic()
                buf.clear()

    async def _pinger(self, ws: ClientConnection) -> None:
        self.misses = 0
        if not settings.stt_silence_check:  # off: as before (a ping every PING_SEC keeps the connection open, no check)
            while True:
                await asyncio.sleep(PING_SEC)
                await ws.send(json.dumps({"event": "ping"}))
        while True:
            await asyncio.sleep(PROBE_SEC)
            asked = time.monotonic()
            await ws.send(json.dumps({"event": "ping"}))
            await asyncio.sleep(ALIVE_SEC)
            if self._heard_at >= asked:  # it answered (a pong, or anything else): alive, whatever the customer does
                self.misses = 0
                continue
            self.misses += 1
            # (CHAT_3's G2) a half-open socket takes our sound and answers nothing, not even the pong: replace it, but only
            # while sound is going to it (a call whose sound stopped is the phone line's problem, not this one's)
            if self.misses >= PROBE_MISSES and time.monotonic() - self._sent_at < PROBE_SEC + ALIVE_SEC:
                log.warning("speech recognition answered %d pings in a row with nothing: connecting again", self.misses)
                self.replaced += 1
                ws.transport.abort()
                return

    def hearing_ok(self) -> bool:
        """Connected, and the last ping was answered (or none was missed yet). False while it reconnects or misses
        pings: the customer may be talking and we can't hear it."""
        return self.ws is not None and self.misses == 0 and not self.failed

    async def _emit(self, kind: str, data: dict) -> None:
        """Deliver an event to the session; a bug or DB error there must never kill the STT socket."""
        try:
            await self.on_event(kind, data)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("STT event handler failed (%s)", kind)

    async def _reader(self, ws: ClientConnection) -> bool:
        """Read server events. Returns True if the session produced real traffic."""
        healthy = False
        async for msg in ws:
            self._heard_at = time.monotonic()
            if isinstance(msg, bytes):
                continue
            try:
                data = json.loads(msg)
            except json.JSONDecodeError:
                continue
            ev = data.get("event") or data.get("type")
            if ev != "error":
                healthy = True
            if ev == "vad.speech_start":
                await self._emit("speech_start", data)
            elif ev == "vad.speech_end":
                await self._emit("speech_end", data)
            elif ev == "transcript.partial":
                text = (data.get("text") or "").strip()
                if text and text != self._last_partial:  # Sarvam repeats identical partials often
                    self._last_partial = text
                    await self._emit("partial", {"text": text})
            elif ev == "transcript.final":
                self._last_partial = ""
                await self._emit("final", {"text": (data.get("text") or "").strip()})
            elif ev == "error":
                log.warning("STT error: %s", data)
                if data.get("is_fatal"):
                    await self._emit("error", {"message": data.get("message") or data.get("code")})
            elif ev == "session.end":
                break
        return healthy

    async def close(self) -> None:
        self._closing = True
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(None)
        if self.ws is not None:
            await close_quickly(self.ws, json.dumps({"event": "end"}))
        for t in self._tasks:
            t.cancel()


async def check_tts_stream(cfg: dict | None = None) -> tuple[bool, str, int]:
    """Live check of the streaming path: first audio chunk latency + that it really is PCM (not MP3)."""
    if not settings.sarvam_ready:
        return False, "SARVAM_API_KEY not set", 0
    got: list[bytes] = []

    async def on_audio(pcm: bytes) -> None:
        got.append(pcm)

    t0 = time.monotonic()
    stream = TTSStream(cfg or {"voice": "priya", "language_code": "hi-IN"}, 8000, on_audio)
    try:
        await stream.connect()
        await stream.send_sentence("जी, बिल्कुल। मैं समझ गई।")
        first = 0
        while time.monotonic() - t0 < 8 and not got and not stream.done.is_set():
            await asyncio.sleep(0.02)
        first = int((time.monotonic() - t0) * 1000)
        await stream.finish(timeout=6)
        if stream.error:
            return False, stream.error, first
        if not got:
            return False, "no audio received from streaming TTS", first
        ms = sum(len(c) for c in got) // 16
        return True, f"streaming OK, first audio in {first} ms ({ms} ms of speech)", first
    except Exception as e:  # noqa: BLE001
        return False, redact.redact(e)[:200], int((time.monotonic() - t0) * 1000)
    finally:
        await stream.close()


async def check_stt_stream() -> tuple[bool, str, int]:
    """Handshake + short audio on the realtime STT socket with the exact production parameters."""
    if not settings.sarvam_ready:
        return False, "SARVAM_API_KEY not set", 0
    t0 = time.monotonic()
    stt = RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN",
                      on_event=lambda kind, data: asyncio.sleep(0))
    url = stt._url()
    try:
        async with connect(url, additional_headers=_headers(), open_timeout=8, ping_interval=None) as ws:
            silence = base64.b64encode(b"\xff" * 4000).decode()  # 0.5 s of mu-law silence
            await ws.send(json.dumps({"event": "audio_input", "audio": silence}))
            await ws.send(json.dumps({"event": "ping"}))
            try:
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=4))
                    ev = msg.get("event") or msg.get("type")
                    if ev == "error":
                        return False, f"{msg.get('code')}: {msg.get('message')}", int((time.monotonic() - t0) * 1000)
                    if ev in ("pong", "session.begin"):
                        break
            except asyncio.TimeoutError:
                pass
            await ws.send(json.dumps({"event": "end"}))
        return True, f"{settings.sarvam_stt_model} accepted (mode={settings.sarvam_stt_mode}, mulaw 8 kHz)", \
            int((time.monotonic() - t0) * 1000)
    except ConnectionClosed as e:
        return False, f"closed {e.rcvd.code if e.rcvd else ''}: {e.rcvd.reason if e.rcvd else e}", 0
    except Exception as e:  # noqa: BLE001
        return False, redact.redact(e)[:200], int((time.monotonic() - t0) * 1000)


async def check_tts() -> tuple[bool, str, int]:
    if not settings.sarvam_ready:
        return False, "SARVAM_API_KEY not set", 0
    t0 = time.monotonic()
    try:
        pcm = await tts_rest("नमस्ते, test.", {"voice": "priya", "language_code": "hi-IN"}, 8000)
        ms = int((time.monotonic() - t0) * 1000)
        return bool(pcm), f"Bulbul OK ({len(pcm) // 16} ms audio)", ms
    except Exception as e:  # noqa: BLE001
        return False, redact.redact(e)[:200], int((time.monotonic() - t0) * 1000)
