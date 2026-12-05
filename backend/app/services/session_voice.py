"""Speech out: her voice, fillers and acknowledgements, playback, system lines.

CallSession's methods, moved unchanged out of session.py (SUPER wave 3, step 2). A name that session.py
defines, or that tests replace on the session module, is read as `_s.NAME` when the line runs, as before.
"""
from __future__ import annotations

import asyncio
import random
import time
import unicodedata
from typing import TYPE_CHECKING

from . import repo

if TYPE_CHECKING:  # used only in annotations, which are never evaluated (`from __future__ import annotations`)
    from typing import Awaitable, Callable
    from .sarvam import TTSStream
    from .session_rules import _ReplyRules


class VoiceMixin:
    # ------------------------------------------------------------------ TTS socket pool
    def _prepare_spare_tts(self) -> None:
        """Keep one Bulbul socket connected and configured, so a reply never waits for a handshake."""
        if self.ending or not _s.settings.sarvam_ready:
            return
        spare = _s.TTSStream(self._voice_cfg(), self.t.out_rate, self._discard_audio)
        self._spare_tts = spare
        self._spare_task = asyncio.get_running_loop().create_task(spare.connect())

    def _refresh_spare_tts(self) -> None:
        """The open spare socket was set up for an older language / speed: replace it."""
        old = self._spare_tts
        self._spare_tts = self._spare_task = None
        if old is not None:
            _s.spawn(old.close())
        self._prepare_spare_tts()

    def _voice_cfg(self) -> dict:
        """The voice for the next reply: the call's language, at one speed and one expressiveness for the whole call.
        A slightly different speed on each reply and for each mood (once meant to sound natural) is heard as a new tone
        on every line (the user, 2026-11-30). Only a customer who asks her to speak slower changes her speed."""
        cfg = dict(self.tts_cfg)
        pace = float(cfg.get("tts_pace") or 1.0) * (_s.SLOW_DOWN_PACE if self._slow_voice else 1.0)
        cfg["tts_pace"] = round(min(2.0, max(0.5, pace)), 3)
        return cfg

    @staticmethod
    async def _discard_audio(pcm: bytes) -> None:
        return None

    def _take_tts(self, on_audio: Callable[[bytes], Awaitable[None]]) -> tuple[TTSStream, asyncio.Task]:
        spare, task = self._spare_tts, self._spare_task
        self._spare_tts = self._spare_task = None
        usable = (spare is not None and task is not None and not spare.done.is_set()
                  and not (task.done() and (task.cancelled() or task.exception() is not None)))
        self._turn_fresh_voice = not usable
        if usable:
            spare.on_audio = on_audio
            tts, connect_task = spare, task
        else:
            if spare is not None:
                _s.spawn(spare.close())
            tts = _s.TTSStream(self._voice_cfg(), self.t.out_rate, on_audio)
            connect_task = asyncio.get_running_loop().create_task(tts.connect())
        self._prepare_spare_tts()  # the next reply gets a fresh, already-open socket
        return tts, connect_task

    async def _send_tts(self, tts: TTSStream, connect_task: asyncio.Task, sentence: str, use_rest: bool,
                        turn: int) -> bool:
        if not use_rest:
            try:
                await connect_task
                clip = self._steady_clip(sentence)
                if clip:
                    await tts.send_clip(sentence, clip)
                    self.steady_used += 1
                else:
                    await tts.send_sentence(sentence)
                if turn == self._active_turn and not self._turn_sent_at:
                    self._turn_sent_at = time.monotonic()
                return False
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                _s.log.warning("TTS websocket unavailable (%s); using REST", e)
        await self._play_rest(sentence, turn)
        return True

    def _steady_clip(self, sentence: str) -> bytes | None:
        """The calm take of this exact line. Not when they asked her to speak slower, nor on an English call."""
        return None if self._slow_voice or self.english else self.steady.get(sentence)

    def _pick_filler(self, user_text: str) -> bytes | None:
        """A filler that fits the moment: "thinking" (हम्म) after a question, an acknowledgement (जी, अच्छा)
        otherwise; never the one used just before (with a single thinking sound, the next question gets an
        acknowledgement rather than "हम्म" again). English calls use the English set ("Hmm", "Right", "Sure")."""
        prefix = "en_filler_" if self.english else "filler_"
        keys = [k for k in self.clips if k.startswith(prefix)]
        if not keys:
            return None
        # "अच्छा" followed by a pause sounds unfinished: that one is joined to her answer (_ack_key)
        keys = [k for k in keys if not self._filler_texts.get(k, "").startswith(_s.ACK_WORDS)] or keys
        thinking = [k for k in keys if any(m in self._filler_texts.get(k, "").lower() for m in _s._THINKING_MARKERS)]
        acks = [k for k in keys if k not in thinking]
        pool = (thinking if _s.is_question(user_text) or self._tells_us_more(user_text) else acks) or keys
        last = self._recent_fillers[-1] if self._recent_fillers else None
        key = random.choice([k for k in pool if k != last] or [k for k in keys if k != last] or pool)
        self._recent_fillers.append(key)
        return self.clips[key]

    def _tells_us_more(self, user_text: str) -> bool:
        """A longer message that tells her something, by its words: no question, worry, problem or "no"."""
        return (not self.english and not self._last_reply_had_ack and len(_s._norm_words(user_text)) >= _s.ACK_MIN_WORDS
                and _s.answer_kind(user_text) == "full" and not _s.is_question(user_text)
                and not _s._NO_ACK.search(unicodedata.normalize("NFC", user_text)) and not _s.wants_to_stop(user_text))

    def _ack_key(self, user_text: str, rules: _ReplyRules) -> str | None:
        """"अच्छा" for the start of her answer, once they have told her something longer and finished. Hindi calls only;
        never twice in a row, and never to a question, a worry, a problem, a "no", somebody upset or a goodbye."""
        if (not self.cfg.get("fillers_enabled", True) or rules.english or rules.asks or rules.told or rules.later
                or rules.ending.ok or rules.drug is not None or rules.press.step or rules.say_name
                or self.mood in ("irritated", "busy") or not self._tells_us_more(user_text)):
            return None
        keys = [k for k in self.clips if k.startswith("filler_") and self._filler_texts.get(k, "").startswith(_s.ACK_WORDS)]
        last = self._recent_fillers[-1] if self._recent_fillers else None
        keys = [k for k in keys if k != last] or keys
        return random.choice(keys) if keys else None

    async def _play_ack(self, key: str, turn: int) -> None:
        """Play it at the moment her first words go to the voice: their sound follows while it is being said. After
        "हम्म" it still fits, but not after another "जी" or "हाँ जी"."""
        if turn != self._active_turn or self.ending or self._turn_first_audio or self._filler_acks:
            return
        self._ack_played = True
        self._recent_fillers.append(key)
        self._note_sound("before her answer", self._filler_texts.get(key, ""))
        await self._agent_audio(self.clips[key], turn, count_first=False)

    async def _maybe_filler(self, turn: int, user_text: str = "") -> None:
        try:
            delay = max(0.2, float(self.cfg.get("filler_delay_ms", 800)) / 1000)
            if self._last_reply_had_filler:
                delay += 0.6  # a filler before every reply is a tic: only for a clearly slow one
            # Counted from when the line went quiet, not from now: the final transcript (which starts this reply)
            # comes ~0.7 s after the caller stops, so a filler timed from here came 1.5-2 s into the silence, when
            # the reply was nearly ready anyway (call 54, 2026-11-19: 2.1 s of silence before every answer).
            # Never sooner than 0.2 s into the reply: one that is already on its way keeps the first word.
            quiet = _s.silence_started(time.monotonic(), self._last_voiced_at, self._turn_user_end, self.play_until)
            await asyncio.sleep(max(0.2, delay - (time.monotonic() - quiet)))
            if turn != self._active_turn or self._turn_first_audio or self.ending:
                return
            if self._turn_sent_at or self._ack_played:
                # the answer's first words are already with the voice engine (sound in ~0.35 s): a filler now would
                # only push them back by its own length (calls 74-76: answers waited behind a late filler)
                return
            if time.monotonic() - self._last_listening_at < 1.5:
                return  # a listening sound just played: a filler on top would be a stutter
            clip = self._pick_filler(user_text)
            if not clip:
                return
            self._filler_played = True
            self._turn_filler_at = max(time.monotonic(), self.play_until)
            word = self._filler_texts.get(self._recent_fillers[-1], "")
            self._filler_acks = not any(m in word.lower() for m in _s._THINKING_MARKERS)
            self._note_sound("while she thinks", word)
            # one atomic send: a chunked filler could interleave with the reply's first audio
            await self._agent_audio(clip, turn, count_first=False)
            self._filler_end = self.play_until
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------------ audio out
    async def _agent_audio(self, pcm: bytes, turn: int, *, count_first: bool = True) -> None:
        if turn != self._active_turn or self.ending or not pcm:
            return
        now = time.monotonic()
        start = max(now, self.play_until)
        if count_first and not self._turn_first_audio:
            self._turn_first_audio = now
            self._turn_heard_from = start  # when the customer starts hearing this reply (after a filler, if any)
            if turn == self._reply_turn and not self._reply_heard:  # (not a system line's audio)
                self._reply_heard = True
                self._settle_lines()  # roadmap B1: the lines it answers were answered
            if self._filler_end and not self._ack_played and start - self._filler_end > 0.05:
                self._note_sound("pause", "", pause_ms=int((start - self._filler_end) * 1000))
        if self.state != "speaking":
            await self._set_state("speaking")
        dur = len(pcm) / 2 / self.t.out_rate
        self.play_until = start + dur
        self.agent_audio_ms += int(dur * 1000)
        self._level_q.append((start, start + dur, _s.rms_level(pcm)))
        rec = self._agent_to_rec(pcm)
        self.recorder.add_agent(rec)
        if _s.bus.has_audio_listeners(self.uuid):
            _s.bus.publish_audio(self.uuid, b"\x01" + rec)
        await self.t.send_audio(pcm)

    async def _play_pcm(self, pcm: bytes, turn: int, *, count_first: bool = True) -> None:
        # chunk so barge-in can stop mid-clip on transports that pace sending
        step = self.t.out_rate * 2 // 5  # 200 ms
        for i in range(0, len(pcm), step):
            if turn != self._active_turn:
                return
            await self._agent_audio(pcm[i:i + step], turn, count_first=count_first)

    async def _play_rest(self, text: str, turn: int) -> None:
        try:
            live = _s.LIVE_SENTENCE.set(True)  # (CHAT_3's G3: VOICE_REST_RETRY) a sentence of her reply, said now
            try:
                pcm = self._steady_clip(text) or await _s.tts_rest(text, self._voice_cfg(), self.t.out_rate)
            finally:
                _s.LIVE_SENTENCE.reset(live)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            raise _s.ProviderFailure(_s.classify(e, "sarvam_tts")) from e  # the voice failed, whatever its words say
        await self._play_pcm(pcm, turn)

    def _note_cut(self, sentences: list[str], ends: list[float], start: float, cut_at: float, question: str) -> str:
        """A reply cut off at `cut_at`: remembers what the customer did not hear (the next reply finishes it unless
        they asked something new) and returns what the conversation keeps as said ("" when they heard nothing)."""
        heard, rest = _s.heard_part(sentences, ends, start, cut_at)
        if len(rest.split()) < _s.MIN_UNHEARD_WORDS:
            self._cut_answer = None
            return " ".join(s.strip() for s in sentences).strip()
        _, missed = _s.heard_part(sentences, ends, start, cut_at, from_sentence_start=True)
        self._cut_answer = {"question": question, "heard": heard, "rest": missed}
        _s.log.info("reply cut off on %s: heard %r, not heard %r", self.uuid, heard[-60:], rest[:60])
        return f"{heard} …" if heard else ""

    def _heard_wait(self, voice_end: float, speech_end: float, _final_at: float = 0.0) -> int | None:
        """How long the customer waited for this reply, in ms: from their voice ending (our own audio; speech
        recognition's end of speech when our audio missed it, as on the timing line) to the moment her answer starts
        playing, after a filler if one played. None when they heard nothing of it.

        This is what the dashboard calls the wait for an answer. The older latency_ms starts at speech recognition's
        end-of-speech event, which comes about 0.65 s after the voice stops, and the call's average left out replies
        that were cut off: it showed a median of 1.93 s where customers waited 2.65 s (audit 2026-12-02, L-2)."""
        base = voice_end or speech_end
        if not base or not self._turn_first_audio or not self._turn_heard_from:
            return None
        return max(0, round((self._turn_heard_from - base) * 1000))

    def _log_turn_timing(self, turn: int, voice_end: float, speech_end: float, final_at: float) -> None:
        """One line per answered turn in the local log: where the silence before the reply went, in ms after the
        customer's voice ended (or after speech recognition's end of speech when our audio missed the voice)."""
        base = voice_end or speech_end
        if not base or not self._turn_first_audio:
            return

        def ms(t: float) -> str:
            return str(int((t - base) * 1000)) if t else "-"
        word_at, source = self._turn_first_word
        _s.log.info("timing on %s, turn %d (ms after %s): speech end %s, final %s, reply start %s, first word %s (%s), "
                 "words to voice %s, first audio %s, heard from %s, filler %s; early reply %s, voice socket %s",
                 self.uuid, turn, "their voice ended" if voice_end else "speech end", ms(speech_end), ms(final_at),
                 ms(self._turn_started_at), ms(word_at), source or "-", ms(self._turn_sent_at),
                 ms(self._turn_first_audio), ms(self._turn_heard_from), ms(self._turn_filler_at),
                 self._turn_early or "-", "new" if self._turn_fresh_voice else "ready")

    async def _wait_playback(self, turn: int) -> None:
        while turn == self._active_turn and not self.ending:
            remaining = self.play_until - time.monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(remaining, 0.1))

    async def _speak_system(self, clip_key: str, text: str, *, end_after: bool = False) -> bool:
        """Play a canned line (silence prompt etc.) and log it to the transcript. False when they cut it off."""
        if not text:
            return True
        self._turn_seq += 1
        turn = self._turn_seq
        self._active_turn = turn
        pcm = self.clips.get(clip_key)
        try:
            if pcm is None:
                pcm = await _s.tts_rest(text, self.tts_cfg, self.t.out_rate)
        except Exception as e:  # noqa: BLE001
            _s.log.warning("system line TTS failed: %s", e)
            pcm = b""
        if not pcm:
            # (CHAT_3's G5, via CHAT_2) nothing could be voiced: she said nothing, so the history and the transcript don't
            # claim she did (the next reply would treat it as heard)
            _s.log.warning("system line not said on %s (no voice): %r", self.uuid, text[:60])
            return True
        self.history.append({"role": "assistant", "content": text})
        self._agent_turn_text = text
        self._agent_turn_db_id = await repo.run_db(repo.add_turn, self.call_id, "agent", text, self.offset_ms())
        await self._emit_transcript("agent", text, True)
        await self._play_pcm(pcm, turn)
        await self._wait_playback(turn)
        heard = turn == self._active_turn
        if heard and not self.ending and not end_after:
            await self._after_agent_turn(end_call=False)
        return heard

    async def _speak_clip_and_end(self, clip_key: str, reason: str) -> bool:
        """Say a last line and hang up. False when the call goes on: someone who speaks during "लगता है line पर आवाज़ नहीं आ
        रही है ..." is there after all (they used to be cut off 0.1 s after they began). The other last lines (time is up,
        a technical fault) are said to the end: on call 97 the customer's voice cut the time-limit line after 0.3 s and
        the call ended in the middle of their sentence."""
        if self.ending:
            return True
        if self.responding():
            await self.interrupt("ending")
        clip_key, text = self._system_line(clip_key)  # in the call's language (English calls: en_* clips)
        if text:
            self._last_line = reason != "silence_timeout"
            began = time.monotonic()
            heard = await self._speak_system(clip_key, text, end_after=True)
            if not self._last_line and not self.ending and (not heard or self._last_words_at > began):
                _s.log.info("session %s: call kept going (they spoke during the goodbye)", self.uuid)
                self.kept_going += 1
                self.silence_stage = 0
                left = " ".join(self.pending_user)
                if heard and left and not (_s.hello_check(left) or _s.is_backchannel(left, greeting=True)):
                    self.respond_after_playback = True
                    await self._after_agent_turn(end_call=False)  # answers what they said under her voice
                elif heard and not (self.user_speaking or self.responding()):  # "hello?": they are there
                    self.pending_user.clear()
                    for n in self._waiting_lines:  # roadmap B1: the ready "hello" clip below answers them
                        self._line_is(self._line_n(n), "quick_reply")
                    self._waiting_lines = []
                    self.respond_after_playback = False
                    await self._speak_system("en_hello_reply" if self.english else "hello_reply",
                                             _s.HELLO_REPLY["english" if self.english else "hindi"])
                return False
            if not self._last_line and not self.ending and self.phone_line and self.phone_line.stopped(time.monotonic()):
                self.silence_stage = 0  # the line went down while she said it: they aren't quiet, we can't hear them
                return False
        await self.end(reason)
        return True


# last, so that importing this module first works too (session.py imports the mixins to build CallSession)
from . import session as _s  # noqa: E402
