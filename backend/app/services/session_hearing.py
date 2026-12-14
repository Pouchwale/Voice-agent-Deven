"""Speech in: the customer's audio and transcripts, voice levels, lines, barge-in.

CallSession's methods, moved unchanged out of session.py (SUPER wave 3, step 2). A name that session.py
defines, or that tests replace on the session module, is read as `_s.NAME` when the line runs, as before.
"""
from __future__ import annotations

import asyncio
import random
import time
from typing import TYPE_CHECKING

from . import early_reply, end_of_turn, final_gate, metering, repo, resilience

if TYPE_CHECKING:  # used only in annotations, which are never evaluated (`from __future__ import annotations`)
    from typing import Any


class HearingMixin:
    # ------------------------------------------------------------------ background voices
    def _filter_on(self) -> bool:
        return bool(_s.settings.background_voice_filter) and self.t.channel == "phone"

    def _words_since(self, now: float) -> float:
        """When the words speech recognition is reporting now began: at the first sign of them since the last transcript
        (its "speech started" can come again after a short pause), a little earlier because that sign comes late, and
        never inside the previous sentence."""
        start = self._segment_from or self._last_final_at
        return max(start - 0.4, self._last_final_at) if start else now - 4.0

    def _voice_level(self, now: float) -> int:
        """Loudness of the speech STT is reporting now: the 75th-percentile RMS of the VOICED 20 ms frames
        since it began. Only voiced frames count, so a short answer inside a long window of silence is not
        mistaken for a quiet one (that dropped a real "between 9 to 5" on a live call).

        Measured the old way, from the newest "speech started" only, clear answers counted as silence and were thrown
        away: call 98's "नहीं अभी तो मैं business शुरू भी नहीं हुआ है" (880 instead of 1,590) and call 44's "ठीक है ठीक है 1000
        पीसेस" (0 instead of 5,651). So with hardly any voice in their own stretch, the words came before it: then
        everything since the previous transcript is measured (never further back: that voice is the customer's own, and
        would let a whisper nearby pass), and a transcript that follows another one at once, with no word from her in
        between, is as loud as that one."""
        floor = max(_s.VOICED_RMS, int(self.vad.noise_floor * 2))
        for since in (self._words_since(now), max(now - _s.VOICE_BEFORE_SEC, self._last_final_at)):
            voiced = sorted(r for t, r in self._frame_levels if t >= since and r > floor)
            if len(voiced) >= 3:
                return voiced[int(0.75 * (len(voiced) - 1))]
        same_words = now - self._last_final_at < _s.SAME_BREATH_SEC and self._turn_first_audio < self._last_final_at
        return self._last_level if same_words else 0

    def _voice_ref(self) -> int | None:
        """How loud this customer usually is (median of their turns), or None before their first."""
        if not self._voice_levels:
            return None
        levels = sorted(self._voice_levels)
        return levels[len(levels) // 2]

    # ------------------------------------------------------------------ noise gate, version 2 (audit S-2)
    def _noise_gate_v2(self) -> bool:
        """Settings > "Hear voices over noise" (noise_gate_v2, on by default): the measurement below decides what is
        background. Off: the older one decides, as before. Barge-in always uses the older one (_too_far_to_barge)."""
        return bool(self.cfg.get("noise_gate_v2", True))

    def _voice_level_v2(self, now: float) -> int:
        """Like _voice_level (the same stretches of audio, the same "same breath" rule), but measured against the noise
        as it is now (NoiseTracker) and counting the frames 3 dB above it, instead of the frames above twice a floor
        that steady noise only ever raises: on call 44 that made "ठीक है ठीक है 1000 पीसेस" level 0."""
        noise = self.noise_tracker.level(now)
        for since in (self._words_since(now), max(now - _s.VOICE_BEFORE_SEC, self._last_final_at)):
            level = _s.voice_level(self._frame_levels, since, noise, min_rms=_s.VOICED_RMS)
            if level is not None:
                return level
        same_words = now - self._last_final_at < _s.SAME_BREATH_SEC and self._turn_first_audio < self._last_final_at
        return self._last_level_v2 if same_words else 0

    def _voice_ref_v2(self) -> int | None:
        """How loud this customer usually is, measured the v2 way (median of their turns), or None before their first."""
        if not self._voice_levels_v2:
            return None
        levels = sorted(self._voice_levels_v2)
        return levels[len(levels) // 2]

    def _note_discard(self, why: str, text: str, level: int, share: float | None) -> None:
        """A transcript not answered (near-silent, or no voice in it): kept in the call's metrics, so the review agent
        sees words that never reached the transcript (S-2)."""
        if len(self.discards) < _s.MAX_DISCARDS_KEPT:
            entry: dict[str, Any] = {"at_ms": self.offset_ms(), "why": why, "text": text[:200], "level": int(level)}
            if share is not None:
                entry["voice"] = round(float(share), 2)
            self.discards.append(entry)

    # ------------------------------------------------------------------ customer lines (roadmap B1)
    def _ms(self, t: float) -> int | None:
        """A monotonic time as ms into the call (None for "never")."""
        return int((t - self.t0) * 1000) if t else None

    def _line_begins(self, now: float) -> dict[str, Any]:
        """The customer line their speech belongs to: opened by speech recognition's first sign of it."""
        if self._open_line is None:
            self._open_line = {"n": len(self.lines) + 1, "at_ms": self._ms(now), "what": None}
            self.lines.append(self._open_line)
        resilience.on_line(self._open_line["n"])
        return self._open_line

    def _line_is(self, line: dict[str, Any] | None, what: str, text: str = "") -> None:
        """What happened to a line (LINE_DISPOSITIONS). A later outcome replaces an earlier one: a reply cancelled
        before it made a sound gives its lines to the next reply."""
        if line is None:
            return
        line["what"] = what
        if text:
            line["text"], line["words"] = text[:120], len(text.split())

    def _line_n(self, n: int) -> dict[str, Any] | None:
        return self.lines[n - 1] if 0 < n <= len(self.lines) else None

    def _settle_lines(self) -> None:
        """Her reply to the waiting lines began playing: the last line is answered, the ones before it were joined into
        it (one reply to what they said in several breaths)."""
        ids, self._reply_lines = self._reply_lines, []
        for i, n in enumerate(ids):
            line = self._line_n(n)
            if line is None:
                continue
            if i == len(ids) - 1:
                line["what"] = "answered"
                line.pop("into", None)
                self._answered_line = n
            else:
                line["what"], line["into"] = "joined", ids[-1]

    def _voice_behind(self, now: float) -> tuple[float, int]:
        """voiced_share of the audio behind the transcript arriving now (the same stretch _voice_level reads)."""
        since = self._words_since(now)
        pcm = b"".join(p for t, p in self._recent_pcm if since <= t <= now)
        return _s.voiced_share(pcm, self.t.in_rate) if pcm else (0.0, 0)

    def _no_voice(self, now: float) -> tuple[bool, float]:
        """True when the transcript arriving now has no human voice behind it (see NO_VOICE_SHARE)."""
        if not self._filter_on():
            return False, 0.0
        share, active = self._voice_behind(now)
        return active >= _s.NO_VOICE_MIN_FRAMES and share <= _s.NO_VOICE_SHARE, share

    def _is_background(self, level: int) -> bool:
        """Near-silent: a TV far away, a whisper across the room. Only this is never answered.

        Measured on two live calls, customers' real answers and people talking near them overlap in
        loudness (a quiet customer: 1370 median, background talk: 1480), so ordinary loudness can't tell
        them apart. Unclear words are answered with a polite "could you repeat that?" instead (prompt).
        """
        return self._filter_on() and level < _s.settings.min_voice_level

    def _too_far_to_barge(self, now: float) -> bool:
        """Cutting the agent off mid-sentence needs speech about as loud as this customer usually is (before
        we have heard them: clearly loud speech). A quiet voice that can't interrupt loses nothing: its words
        are answered as soon as the agent's sentence ends."""
        if not self._filter_on():
            return False
        ref = self._voice_ref()
        need = ref * _s.settings.near_field_ratio if ref is not None else _s.settings.first_barge_level
        return self._voice_level(now) < max(_s.settings.min_voice_level, need)

    # ------------------------------------------------------------------ audio in
    def on_user_audio(self, raw: bytes) -> None:
        """Every audio frame from the phone. Phase 4 (14 Dec 2026): an error in our own work on a frame (barge-in, the
        early reply, the listening sound) used to reach the media loop and END THE CALL, recorded as the customer
        hanging up. It is logged and that frame's extra work skipped; the audio still goes to speech recognition."""
        if self.ending:
            return
        try:
            self._on_user_audio(raw)
        except Exception:  # noqa: BLE001
            self._audio_errors = getattr(self, "_audio_errors", 0) + 1
            if self._audio_errors <= 3 or self._audio_errors % 500 == 0:
                _s.log.exception("session %s: error in our audio work (frame skipped, call goes on; %d so far)",
                                 self.uuid, self._audio_errors)

    def _on_user_audio(self, raw: bytes) -> None:
        if self.stt:
            self.stt.send_audio(raw)
        pcm = self.t.user_pcm16(raw)
        self._recent_pcm.append((time.monotonic(), pcm))
        level = _s.pcm_rms(pcm)
        self._frame_levels.append((time.monotonic(), level))
        self.noise_tracker.add(self._frame_levels[-1][0], level)
        voiced = level > max(_s.VOICED_RMS, int(self.vad.noise_floor * 2))
        if voiced:
            self._last_voiced_at = time.monotonic()
        if self.phone_line is not None:
            down_for = self.phone_line.packet(time.monotonic(), quiet=not voiced, sound=level > 0)
            if down_for:
                self._line_is_back(down_for)
        rec = self._user_to_rec(pcm)
        self.recorder.add_user(rec)
        if _s.bus.has_audio_listeners(self.uuid):
            _s.bus.publish_audio(self.uuid, b"\x00" + rec)
        self._user_level = max(self._user_level * 0.6, _s.rms_level(pcm))
        # Local energy VAD = backup barge-in when partial transcripts are slow. STT is the ground
        # truth: energy without any STT speech is line noise (street, fan, shop) and must neither
        # interrupt the agent nor hold off the silence timer.
        ev = self.vad.update(pcm)
        now = time.monotonic()
        if ev == "start":
            self._local_speech_since = now
        elif ev == "end":
            self._local_speech_since = None
        if self.vad.speaking and self._local_speech_since:
            if now - self._last_stt_speech < 1.5:
                self.last_user_activity = now
            elif now - self._local_speech_since > 3.0:
                self.vad.recalibrate(pcm)  # steady noise: raise the noise floor to this level
                self._local_speech_since = None
        # Backup barge-in (partials slow or absent): STT's own VAD says the customer started talking
        # AFTER the agent began speaking and is still talking 1 s later. Line noise can't fake that, and
        # people talking near the customer (quieter than the customer) don't count, nor a long reaction
        # ("अच्छा अच्छा, ओह") whose partial transcript is already there.
        if (self.user_speaking and self._stt_speech_start_at > self._speaking_since
                and now - self._stt_speech_start_at > 1.0 and self._can_barge_in()
                and not self.greeting_playing and not self._barge_pending and not self._too_far_to_barge(now)
                and not (self._last_partial and _s.could_be_reaction(self._last_partial, greeting=self.agent_audible()))):
            self._barge_pending = True
            _s.spawn(self.interrupt("speech_overlap"))
        self._maybe_listening_sound(now)
        # The voice stopped: start the reply from the latest partial now. STT's own end of speech comes ~0.5 s
        # later and its final transcript ~0.7 s after the voice ends (measured), which is when we'd start anyway.
        if self.user_speaking and self._last_partial and 0.3 <= now - self._last_voiced_at <= 1.5:
            self._maybe_prefetch()

    # ------------------------------------------------------------------ the phone line itself (phone_line.py)
    def _line_breaking(self) -> bool:
        """Nothing is coming from the phone either: our own connection is the problem, not speech recognition's."""
        return self.phone_line is not None and self.phone_line.breaking(time.monotonic())

    def _line_is_back(self, down_for: float) -> None:
        """Their sound is back. Their silence starts over: we couldn't hear them, or they us. The connections that were
        open during the break may have died with it: speech recognition is checked, the ready voice socket replaced."""
        _s.log.warning("phone line back on %s after %.1f s", self.uuid, down_for)
        now = time.monotonic()
        self.user_speaking = False
        self.last_user_activity = now
        self.silence_stage = 0
        self._await_reaction = False
        if (down_for >= _s.LINE_SORRY_SEC and self._line_sorries < _s.MAX_LINE_SORRIES
                and self.greeted and not self.greeting_playing):
            self._line_back_at = now
        if self.stt:
            _s.spawn(self.stt.check())
        self._refresh_spare_tts()

    def stream_end_reason(self, stopped: bool) -> str:
        """Why the phone's audio stream ended before we ended the call. `stopped`: the provider said that the call is
        over. Otherwise, when their sound had already stopped coming, it was our own connection, not the customer."""
        line = self.phone_line
        return "connection_lost" if not stopped and line is not None and line.stopped(time.monotonic()) else "user_hangup"

    # ------------------------------------------------------------------ listening sounds
    def _maybe_listening_sound(self, now: float) -> None:
        """A soft "हम्म" / "जी" in a short pause of a long customer sentence: they hear someone is listening,
        as on a real call. Never while the agent talks or prepares a reply, at most two per sentence."""
        if (not self.cfg.get("listening_sounds", True) or self.ending or not self.greeted or self.greeting_playing
                or not self.user_speaking or self.agent_audible() or self.responding()
                or self._listening_in_segment >= 2):
            return
        if now - self._stt_speech_start_at < _s.LISTEN_AFTER_SEC or now - self._last_listening_at < _s.LISTEN_GAP_SEC:
            return
        if len(_s._norm_words(self._last_partial)) < 8:  # a real sentence, not a hesitant "हाँ... वो..."
            return
        if not _s.LISTEN_PAUSE[0] <= now - self._last_voiced_at <= _s.LISTEN_PAUSE[1]:
            return
        prefix = "en_listen_" if self.english else "listen_"
        keys = [k for k in self.clips if k.startswith(prefix)]
        if not keys:
            return
        self._last_listening_at = now
        self._listening_in_segment += 1
        key = random.choice(keys)
        words = _s.LISTENING_SOUNDS["english" if self.english else "hindi"]
        n = int(key.rsplit("_", 1)[1])
        self._note_sound("while they talk", words[n] if n < len(words) else key)
        _s.spawn(self._play_listening(self.clips[key]))

    def _note_sound(self, kind: str, word: str, **more: Any) -> None:
        if len(self.sounds) < 80:
            self.sounds.append({"at_ms": self.offset_ms(), "kind": kind, "word": word.strip(" ।."), **more})

    async def _play_listening(self, pcm: bytes) -> None:
        """Not a turn: no state change and no playback clock, so the customer keeps the floor and their
        reply is never held back by it."""
        if self.ending or not pcm:
            return
        rec = self._agent_to_rec(pcm)
        self.recorder.add_agent(rec)
        if _s.bus.has_audio_listeners(self.uuid):
            _s.bus.publish_audio(self.uuid, b"\x01" + rec)
        await self.t.send_audio(pcm)

    def _can_barge_in(self) -> bool:
        return (bool(self.cfg.get("barge_in_enabled", True)) and not self._last_line
                and (self.agent_audible() or self.responding()))

    # ------------------------------------------------------------------ STT events
    def _heard(self, text: str) -> str:
        """Their words with clearly misheard pouch names put right ("cord seal" -> "quad seal", hearing.py). Partial and
        final transcripts alike, so an early reply still matches and everything after this reads the same words."""
        if not text:
            return text
        named: set[str] = set()
        for said in (*(str(m.get("content") or "") for m in self.history), *self.pending_user):
            named |= _s.types_mentioned(said)
        return _s.put_right(text, frozenset(named))

    async def _on_stt(self, kind: str, data: dict) -> None:
        metering.attach(self.meter)  # (the speech socket's task may have been started again by another task)
        if self.ending:
            if kind == "final" and str(data.get("text") or "").strip():  # (roadmap B1: even these are counted)
                line, self._open_line = self._line_begins(time.monotonic()), None
                self._line_is(line, "after_end", str(data["text"]).strip())
            return
        now = time.monotonic()
        if kind in ("speech_start", "partial", "final"):
            self._last_stt_speech = now
        if kind == "speech_start":
            self._line_begins(now)
            self.user_speaking = True
            self._stt_speech_start_at = now
            self._segment_from = self._segment_from or now
            end_of_turn.disarm(self)  # (roadmap B5: they went on, nothing is released)
            self.last_user_activity = now
            self.silence_stage = 0
            self._listening_in_segment = 0
            if self._prefetch is None or not self._prefetch.ahead:  # (a real interruption drops that one too)
                self._drop_prefetch("customer went on talking")
            if self._reply_user_text and self.responding() and not self._turn_first_audio                     and now - self._last_voiced_at < 0.3:
                await self._hold_reply()  # they paused mid-thought and went on: don't start talking over them
        elif kind == "speech_end":
            self.user_speaking = False
            self.last_user_activity = now
            self._last_speech_end = now  # reply latency is measured from here
            self._maybe_prefetch()  # start the reply now; the final transcript confirms it ~0.4 s later
            if end_of_turn.on():
                end_of_turn.arm(self, now)  # roadmap B5: no final soon after this, a complete partial is used
        elif kind == "partial":
            text = self._heard(data.get("text", ""))
            if not text:
                return
            if end_of_turn.on() and end_of_turn.repeats_release(self, text, now):
                return  # roadmap B5: the recogniser repeating the words already released is not new speech
            self._line_begins(now)
            self.last_user_activity = now
            self.silence_stage = 0
            self._last_words_at = now
            self._segment_from = self._segment_from or now - 1.0  # (no "speech started": the words began before this)
            self._last_partial = text
            pf = self._prefetch
            words_now = _s._turn_key(" ".join([*self.pending_user, text]))
            v2 = _s.settings.early_reply_v2  # roadmap B2 (services/early_reply.py)
            if pf is not None and not pf.ahead and pf.key != words_now:
                if not (v2 and early_reply.same_words(pf.key, words_now)):  # (the same words in the other script: kept)
                    self._drop_prefetch("words changed")
                    pf = None
            if v2 and pf is None and not self.user_speaking:
                self._maybe_prefetch()  # they have stopped: the early reply starts again from these newest words
            await self._emit_transcript("user", text, False)
            # a reaction ("अच्छा, ओह") or, while she is audibly talking, a "Hello?" never stops her (call 77)
            reaction = _s.could_be_reaction(text, greeting=self.greeting_playing or not self.greeted or self.agent_audible())
            if (self._can_barge_in() and not reaction
                    and not self._too_far_to_barge(now) and not self._repeated_hello(text, now)):
                if not self.greeting_playing or (len(_s._norm_words(text)) >= 3 and _s.wants_to_stop(text)):
                    await self.interrupt("speech")
        elif kind == "final":
            if end_of_turn.on() and not data.get("released"):
                end_of_turn.disarm(self)
                if end_of_turn.late_final_is_known(self, str(data.get("text") or ""), now):
                    self.user_speaking = False
                    return  # roadmap B5: the words its release already answered
            heard = data.get("text", "")
            text = self._heard(heard)
            self.user_speaking = False
            self._last_partial = ""
            line, self._open_line = self._line_begins(now), None  # this transcript closes the line (roadmap B1)
            line["final_ms"] = self._ms(now)
            if not text:
                self._line_is(line, "empty")
                await self._answer_after_all(now)
                return
            if text != heard:
                _s.log.info("heard on %s: %r, put right: %r", self.uuid, heard, text)
            # the gate (services/final_gate.py: the same rules the offline bench replays, roadmap B6)
            gate = final_gate.decide(self, now, text)
            level, level2, share, gate_v2 = gate.level, gate.level2, gate.share, gate.v2
            background, noise = gate.background, gate.noise
            began, self._segment_from = self._segment_from, 0.0
            line["from_ms"] = self._ms(began)  # where the gate's window began (the offline bench replays it, B6)
            self._last_final_at, self._last_level, self._last_level_v2 = now, level, level2
            if background:
                # near-silent: shown live (so the team sees why), never answered, not saved as their words
                self.background_ignored += 1
                self._line_is(line, "near_silent", text)
                self._note_discard("near-silent", text, level2, share if gate_v2 else None)
                _s.log.info("near-silent speech ignored on %s (level %d): %s", self.uuid, level2, text)
                await self._emit_transcript("user", f"(background voice, ignored) {text}", True)
                await self._answer_after_all(now)
                again = final_gate.say_again(self, len(_s._norm_words(text)))  # roadmap B4 (voice_gate_v1)
                if again:
                    line["say_again"] = True
                    self._respond_task = asyncio.get_running_loop().create_task(self._speak_system("say_again", again))
                return
            if noise:
                # loud, but nothing in it sounds like a voice: traffic or other noise the recogniser made a word of
                self.noise_ignored += 1
                self._line_is(line, "no_voice", text)
                self._note_discard("no voice", text, level2, share)
                _s.log.info("no voice behind it on %s (%.0f%% voice-like): ignored as noise: %s", self.uuid, share * 100,
                         text)
                await self._emit_transcript("user", f"(noise, no voice in it, ignored) {text}", True)
                await self._answer_after_all(now)
                return
            self._unsaid = None  # real words: they are answered together with what they said before
            if await self._false_start(text, now):
                self._line_is(line, "false_start", text)
                return  # not their answer: shown live, not saved as their words; the agent's reply starts again
            self._line_is(line, "unanswered", text)  # (for now: what follows decides)
            if self._filter_on():
                self._voice_levels.append(level)
                if gate_v2:
                    self._voice_levels_v2.append(level2)
                final_gate.learn_pitch(self, gate)  # roadmap B4: this customer's own pitch (voice_gate_v1 only)
            self.last_user_activity = self._last_words_at = now
            self.silence_stage = 0
            self.user_words += len(text.split())
            await self._emit_transcript("user", text, True)
            # fire-and-forget: a slow DB write must never delay the reply or the STT reader (line_n: roadmap D1)
            _s.spawn(repo.run_db(lambda said=text, at=self.offset_ms(), n=(line or {}).get("n"):
                              repo.add_turn(self.call_id, "user", said, at, line_n=n)))
            if self._repeated_hello(text, now):
                self._line_is(line, "repeated_hello")
                return  # the same "Hello? Hello?" (split in two by STT) while we already answer it
            if self._try_quick_reply(text, now):
                self._line_is(line, "quick_reply")
                return  # "Hello? Hello?": answered at once, in our voice, without the LLM
            if self._is_ignorable_backchannel(text, now):
                self._line_is(line, "reaction")
                return  # "haan" / "ji" while the agent talks: logged, not answered, no interruption
            if (self._said_over_greeting(began, now) and not _s.clear_at_the_start(text)
                    and not _s.is_backchannel(text, greeting=True)):  # (a "हाँ" in its last second is their answer)
                _s.log.info("said over the greeting on %s, not clear: she waits for them: %s", self.uuid, text)
                self._line_is(line, "over_greeting")
                self._opening_wait = True
                return
            self._opening_wait = False
            if not self.pending_user:
                self._pending_since = now
            self.pending_user.append(text)
            self._waiting_lines.append(line["n"])  # unanswered until her reply to it is heard
            # a voice too quiet to cut the agent off (someone nearby, or a soft-spoken customer) waits for
            # the agent's sentence to end instead of interrupting it, and so does a reaction in her last second
            self._schedule_response(defer=self.agent_audible() and (self._too_far_to_barge(now)
                                                                    or _s.is_backchannel(text, greeting=True)))
        elif kind == "error":
            _s.log.error("STT failure on %s: %s", self.uuid, data)
            await self.t.send_event({"type": "error", "detail": data.get("message", "STT error")})
            if self.stt and self.stt.failed:
                self.failure = _s.classify(data, "sarvam_stt")
                await self._speak_clip_and_end("error", "error")

    async def _answer_after_all(self, now: float) -> None:
        """The sound that had stopped her reply was no words (noise, a voice far away, nothing at all). When she hadn't
        begun to say that reply, what it answered still waits for it: it is answered now."""
        unsaid, self._unsaid = self._unsaid, None
        if unsaid is None or now - unsaid[0] > _s.ANSWER_AGAIN_SEC or self.ending:
            return
        prev = self._cancelled_reply
        if prev is not None and not prev.done():
            await asyncio.wait({prev}, timeout=1.0)
        asked = {"role": "user", "content": unsaid[1]}
        if (self.pending_user or self.responding() or self.agent_audible() or self.ending
                or not self.history or self.history[-1] != asked):
            return
        _s.log.info("answering after all on %s: the sound that had stopped the reply was nothing", self.uuid)
        self.history.pop()  # it goes back with the new reply
        self.turns = max(0, self.turns - 1)
        if self._turn_counts is not None:
            _, self._english_streak, self._short_answers = self._turn_counts
        self.last_user_activity = now
        self.silence_stage = 0
        self.pending_user.insert(0, unsaid[1])
        self._pending_since = now
        self._start_response()

    async def _false_start(self, text: str, now: float) -> bool:
        """True when `text` is the transcript of a sound that cut the agent off as it began to speak and is
        only an acknowledgement ("ठीक है?", "हाँ", "Okay"). See FALSE_START_HEARD_SEC. A real interruption
        ("रुकिए", "नहीं, मुझे...") is never one, and neither is an acknowledgement later in the sentence
        (that one is the customer's answer, as before)."""
        cut, self._cut = self._cut, None  # the transcript right after the cut, whatever it says
        if (cut is None or cut["again"] or now - cut["at"] > _s.FALSE_START_FINAL_SEC
                or cut["heard"] > _s.FALSE_START_HEARD_SEC or not _s.is_backchannel(text)
                or self.pending_user or self.agent_audible() or self.responding()):
            return False
        prev = self._cancelled_reply
        if prev is not None and not prev.done():
            await asyncio.wait({prev}, timeout=1.0)  # the cut reply notes what it answered and had said so far
        reply = self._last_reply
        if (reply is None or reply["turn"] != cut["turn"] or self.ending or self.pending_user
                or self.agent_audible() or self.responding()):
            return False
        # Take the cut reply back out of the conversation the model sees (the customer heard a word or two of it)
        # and answer the same words again, through the normal path: a whole reply, in the same voice.
        said = {"role": "assistant", "content": reply["text"]}
        asked = {"role": "user", "content": reply["user"]}
        if reply["text"]:
            if len(self.history) < 2 or self.history[-1] != said or self.history[-2] != asked:
                return False  # not what we expect to undo: leave everything as it is
            del self.history[-2:]
        else:  # they heard nothing of it, so only their question is in the conversation
            if not self.history or self.history[-1] != asked:
                return False
            del self.history[-1:]
        self._cut_answer = None  # the reply starts again from the beginning
        self.turns = max(0, self.turns - 1)
        counts = self._turn_counts
        if counts is not None and counts[0] == cut["turn"]:
            _, self._english_streak, self._short_answers = counts
        self.false_starts += 1
        _s.log.info("false start on %s: %r came %.1f s into the agent's reply: not counted, the reply starts again",
                 self.uuid, text, cut["heard"])
        await self._emit_transcript("user", f"(short sound as the agent began speaking, not counted) {text}", True)
        self.last_user_activity = now
        self.silence_stage = 0
        self.pending_user.insert(0, reply["user"])
        self._waiting_lines[:0] = list(reply.get("lines") or [])  # (roadmap B1: the new reply answers them again)
        self._pending_since = now
        self._retry_next = True
        self._start_response()
        return True

    def _said_over_greeting(self, began: float, now: float) -> bool:
        """These words began before she had finished her greeting (see GREETING_TAIL_SEC). `began` is when they did, 0
        when there was no sign of them before their transcript."""
        if not self.greeting_text or (self.greeted and not self.greeting_playing and not self._greeting_end):
            return False
        if not self.greeted:
            return True
        end = self.play_until if self.greeting_playing else self._greeting_end
        return (began or now - 1.0) < end - _s.GREETING_TAIL_SEC

    def _is_ignorable_backchannel(self, text: str, now: float) -> bool:
        """A short acknowledgement said while the agent is talking is not a turn of its own.

        Exception: in the last second of the agent's audio it is usually the answer to the
        question being finished ("...बात कर सकते हैं?" -> "हाँ"), so it is answered after playback.
        """
        if not _s.is_backchannel(text, greeting=not self.greeted or self.greeting_playing or self.agent_audible()):
            return False  # (while she is audibly talking, a "Hello?" is answered by her voice)
        if not self.greeted:
            return True  # "Hello?" before the greeting: the greeting is the answer
        if self.agent_audible():
            return self.play_until - now > 1.0
        return self.responding()  # agent is preparing a reply: "haan" adds nothing


# last, so that importing this module first works too (session.py imports the mixins to build CallSession)
from . import session as _s  # noqa: E402
