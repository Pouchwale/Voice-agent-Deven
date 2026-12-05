"""S2-1 (SUPER CHAT_2): the audio chain of a phone call, hop by hop, proven on real frames.

The frames are 2 s of Heer's own voice cut from a stored call recording (tests/data/heer_voice_8k.wav: the agent track only,
at a moment the customer track was all zeros, so no customer audio is in the repo). Map: audit-2026-12-02/super/s2/audio-chain.md.

Phone call:  Plivo / Vobiz  --mu-law 8 kHz, 20 ms frames-->  telephony.media_stream  --the same mu-law bytes-->
             RealtimeSTT (encoding=mulaw, sample_rate=8000, batched to about 60 ms)  --> Sarvam realtime STT
             and  ulaw -> PCM16 8 kHz  --> VAD / levels / noise tracker / recorder (8 kHz: no resample)
Her voice:   Sarvam Bulbul stream (linear16, speech_sample_rate=8000)  --> TTSStream._decode (raw PCM, odd byte carried)
             --> SilenceLimiter (pauses over 700 ms cut)  --> session._agent_audio  --> PhoneStreamTransport.send_audio
             --> PCM16 -> mu-law, 480-byte (60 ms) playAudio messages "audio/x-mulaw", sampleRate 8000  --> the phone
"""
from __future__ import annotations

import asyncio
import audioop
import base64
import json
import urllib.parse
import wave
from pathlib import Path

import pytest
from websockets.asyncio.server import serve

from app.routers.telephony import PhoneStreamTransport
from app.services import sarvam
from app.services.audio import Resampler, pcm16_to_ulaw, ulaw_to_pcm16, wav_bytes
from app.services.session import Transport
from app.services.vobiz import build_answer_xml

FIXTURE = Path(__file__).parent / "data" / "heer_voice_8k.wav"


def _real_voice() -> bytes:
    with wave.open(str(FIXTURE)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (8000, 1, 2)
        return w.readframes(w.getnframes())


def _phone_frames(pcm: bytes) -> list[bytes]:
    """As Plivo sends the customer's side: mu-law, 160 bytes = 20 ms per media message."""
    mu = pcm16_to_ulaw(pcm)
    return [mu[i:i + 160] for i in range(0, len(mu), 160)]


async def _wait(cond, timeout: float = 5.0) -> None:
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.01)


# ---------------------------------------------------------------- 1. what we ask the phone provider for
def test_the_stream_is_asked_for_as_mulaw_8khz_both_ways():
    urls = {"record_action": "https://x/a", "record_callback": "https://x/b", "stream_status": "https://x/c",
            "stream_ws": "wss://x/stream"}
    xml = build_answer_xml(urls, 300, False)
    assert 'contentType="audio/x-mulaw;rate=8000"' in xml and 'bidirectional="true"' in xml
    assert 'audioTrack="inbound"' in xml  # only the customer's side comes to us: no echo of her own voice
    assert (PhoneStreamTransport.in_rate, PhoneStreamTransport.out_rate, PhoneStreamTransport.stt_encoding) == \
        (8000, 8000, "mulaw")


# ---------------------------------------------------------------- 2. phone -> our PCM (VAD, levels, recorder)
def test_decoding_the_phone_frames_is_exact_and_the_recorder_keeps_them_as_they_came():
    """A stored call's customer track is mu-law-decoded sound, sample for sample (78 of 78 phone recordings: every sample
    is a mu-law level). Decoding is exact, and at 8 kHz the recorder's resampler passes it through untouched."""
    heard = ulaw_to_pcm16(pcm16_to_ulaw(_real_voice()))  # her voice as it arrives over a phone line
    frames = _phone_frames(heard)
    t = PhoneStreamTransport.__new__(PhoneStreamTransport)
    decoded = b"".join(t.user_pcm16(f) for f in frames)
    assert decoded == heard
    to_rec = Resampler(PhoneStreamTransport.in_rate, 8000)
    assert b"".join(to_rec(t.user_pcm16(f)) for f in frames) == heard


# ---------------------------------------------------------------- 3. phone -> Sarvam realtime STT
class _SttServer:
    def __init__(self):
        self.path = ""
        self.msgs: list[dict] = []

    async def __call__(self, ws):
        self.path = ws.request.path
        async for raw in ws:
            self.msgs.append(json.loads(raw))


def test_speech_recognition_gets_the_phone_bytes_unchanged_with_the_right_format(monkeypatch):
    frames = _phone_frames(_real_voice())
    server = _SttServer()

    async def scenario():
        async with serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(sarvam.settings, "sarvam_ws_url", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            monkeypatch.setattr(sarvam.settings, "sarvam_stt_keyterms", "")
            stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN",
                                     on_event=lambda k, d: asyncio.sleep(0))
            for f in frames[:50]:  # sound that came while the socket was still opening: a backlog
                stt.send_audio(f)
            await stt.start()
            await asyncio.wait_for(stt.connected.wait(), 5)
            for f in frames[50:]:  # then in real time order, a little faster
                stt.send_audio(f)
                await asyncio.sleep(0.002)
            want = sum(len(f) for f in frames)
            await _wait(lambda: sum(len(base64.b64decode(m["audio"])) for m in server.msgs
                                    if m.get("event") == "audio_input") == want)
            await stt.close()
            return stt

    stt = asyncio.run(scenario())
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(server.path).query))
    assert server.path.startswith("/speech-to-text-realtime/ws")
    assert (q["encoding"], q["sample_rate"], q["endpointing"]) == ("mulaw", "8000", "vad")
    assert q["silence_duration_ms"] == str(sarvam.settings.sarvam_stt_silence_ms)
    assert "keyterms" not in q  # off since 30 Nov
    sent = [base64.b64decode(m["audio"]) for m in server.msgs if m.get("event") == "audio_input"]
    assert b"".join(sent) == b"".join(frames)  # not decoded, not resampled, nothing lost or reordered
    assert max(len(s) for s in sent) <= 480 + 160  # batched to about 60 ms, never a big lump, even from a backlog
    assert len(sent) < len(frames)  # (the backlog was batched)
    assert stt.audio_sec == pytest.approx(len(b"".join(frames)) / 8000)  # 1 byte = 1 sample of mu-law


# ---------------------------------------------------------------- 4. Sarvam voice -> her PCM
class _TtsServer:
    """Answers each flush with the real voice in uneven pieces (some of odd length), then 'final'."""

    def __init__(self, pcm: bytes, pieces: list[int], riff_first: bool = False):
        self.pcm, self.pieces, self.riff_first = pcm, pieces, riff_first
        self.config: dict = {}
        self.path = ""

    async def __call__(self, ws):
        self.path = ws.request.path
        async for raw in ws:
            msg = json.loads(raw)
            if msg["type"] == "config":
                self.config = msg["data"]
            elif msg["type"] == "flush":
                pos, k = 0, 0
                while pos < len(self.pcm):
                    n = self.pieces[k % len(self.pieces)]
                    chunk = self.pcm[pos:pos + n]
                    if self.riff_first and pos == 0:
                        chunk = wav_bytes(chunk, 8000)
                    pos += n
                    k += 1
                    await ws.send(json.dumps({"type": "audio", "data": {"audio": base64.b64encode(chunk).decode(),
                                                                        "content_type": "audio/wav"}}))
                await ws.send(json.dumps({"type": "event", "data": {"event_type": "final"}}))


@pytest.mark.parametrize("pieces,riff_first", [([1600], False), ([333, 1001, 77, 2048], False), ([3200], True)])
def test_her_voice_arrives_sample_for_sample_at_the_phone_rate(monkeypatch, pieces, riff_first):
    voice = _real_voice()
    server = _TtsServer(voice, pieces, riff_first)
    got: list[bytes] = []

    async def on_audio(pcm: bytes) -> None:
        assert len(pcm) % 2 == 0  # never half a sample (an odd piece's last byte waits for the next)
        got.append(pcm)

    async def scenario():
        async with serve(server, "127.0.0.1", 0) as srv:
            monkeypatch.setattr(sarvam.settings, "sarvam_ws_url", f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}")
            tts = sarvam.TTSStream({"voice": "aparna_hi_customer", "language_code": "hi-IN"}, 8000, on_audio)
            await tts.connect()
            await tts.send_sentence("जी, बिल्कुल।")
            await tts.finish(timeout=5)
            await tts.close()
            return tts

    tts = asyncio.run(scenario())
    assert tts.error is None
    assert server.config["speech_sample_rate"] == 8000 and server.config["output_audio_codec"] == "linear16"
    assert "model=bulbul%3Av4-flash" in server.path
    assert b"".join(got) == voice  # (it has no pause over 700 ms, so the silence limiter keeps all of it)


# ---------------------------------------------------------------- 5. her PCM -> the phone
class _FakeWS:
    def __init__(self):
        self.sent: list[dict] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))


def test_the_phone_gets_her_voice_as_mulaw_8khz_in_60_ms_messages():
    voice = _real_voice()
    ws = _FakeWS()
    t = PhoneStreamTransport(ws, "stream-1", None, "call-1")

    async def scenario():
        step = 8000 * 2 // 5  # session._play_pcm hands over 200 ms at a time
        for i in range(0, len(voice), step):
            await t.send_audio(voice[i:i + step])

    asyncio.run(scenario())
    assert {m["event"] for m in ws.sent} == {"playAudio"}
    assert {(m["media"]["contentType"], m["media"]["sampleRate"]) for m in ws.sent} == {("audio/x-mulaw", 8000)}
    sizes = [len(base64.b64decode(m["media"]["payload"])) for m in ws.sent]
    assert max(sizes) == 480 and sum(sizes) == len(voice) // 2  # 1 byte per sample: 8 kHz, nothing resampled
    mu = b"".join(base64.b64decode(m["media"]["payload"]) for m in ws.sent)
    assert mu == pcm16_to_ulaw(voice)
    # what the customer hears is her voice within the codec's own rounding (mu-law: about 3% of the level)
    back = ulaw_to_pcm16(mu)
    assert audioop.rms(audioop.add(back, audioop.mul(voice, 2, -1), 2), 2) < 0.05 * audioop.rms(voice, 2)


# ---------------------------------------------------------------- 6. the browser test call (one resample, kept smooth)
def test_the_browser_path_resamples_once_and_chunking_changes_nothing():
    from app.routers.live import BrowserTransport

    assert (BrowserTransport.in_rate, BrowserTransport.out_rate, BrowserTransport.stt_encoding) == \
        (16000, 24000, "linear16")
    assert Transport.in_rate == 8000
    voice24 = audioop.ratecv(_real_voice(), 2, 1, 8000, 24000, None)[0]
    whole = Resampler(24000, 16000)(voice24)
    r = Resampler(24000, 16000)  # the session keeps one per direction: no click at chunk edges
    step = 2 * 1001  # uneven pieces, as the voice stream sends them
    chunked = b"".join(r(voice24[i:i + step]) for i in range(0, len(voice24), step))
    assert chunked == whole
