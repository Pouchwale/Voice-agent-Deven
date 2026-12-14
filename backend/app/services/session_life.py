"""The call's life: start, clips, language and mood, greeting, watchdog, end, finalize.

CallSession's methods, moved unchanged out of session.py (SUPER wave 3, step 2). A name that session.py
defines, or that tests replace on the session module, is read as `_s.NAME` when the line runs, as before.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import time
from collections import Counter
from datetime import timedelta
from typing import TYPE_CHECKING

from . import call_state as call_state_mod, lead_engine, metering, objections, repo, sales_profile, steady_voice

if TYPE_CHECKING:  # used only in annotations, which are never evaluated (`from __future__ import annotations`)
    from typing import Any


class LifeMixin:
    # ------------------------------------------------------------------ utils
    def offset_ms(self) -> int:
        return int((time.monotonic() - self.t0) * 1000)

    def agent_audible(self) -> bool:
        return time.monotonic() < self.play_until

    def responding(self) -> bool:
        return self._respond_task is not None and not self._respond_task.done()

    async def _set_state(self, state: str) -> None:
        if state == self.state:
            return
        if state == "speaking":
            self._speaking_since = time.monotonic()
        self.state = state
        _s.bus.publish({"type": "call.state", "uuid": self.uuid, "state": state})
        await self.t.send_event({"type": "state", "state": state})

    async def _emit_transcript(self, role: str, text: str, final: bool, interrupted: bool = False) -> None:
        ev = {"role": role, "text": text, "final": final, "offset_ms": self.offset_ms()}
        if interrupted:
            ev["interrupted"] = True
        _s.bus.publish({"type": "transcript", "uuid": self.uuid, **ev})
        await self.t.send_event({"type": "transcript", **ev})

    # ------------------------------------------------------------------ run
    async def run(self) -> None:
        metering.attach(self.meter)  # every task the call starts from here on records for it
        _s.log.info("session %s start (%s)", self.uuid, self.t.channel)
        await self._set_state("connecting")
        self.stt = _s.RealtimeSTT(
            sample_rate=self.t.in_rate,
            encoding=self.t.stt_encoding,
            language_code=self.cfg.get("language_code") or "hi-IN",
            on_event=self._on_stt,
        )
        self.stt.keep_trying = self._line_breaking
        await self.stt.start()
        self._tasks += [
            asyncio.create_task(self._prepare_clips()),
            asyncio.create_task(self._watchdog()),
            asyncio.create_task(self._level_reporter()),
            asyncio.create_task(self._greet()),
            asyncio.create_task(_s.warmup()),  # open the OpenAI connection before the first reply...
            asyncio.create_task(_s.warmup()),  # ...and a second one, so the call notes never make a reply wait for its own
        ]
        self._prepare_spare_tts()
        await self.ended.wait()

    async def _prepare_clips(self) -> None:
        """Pre-synthesise short lines so they play with zero latency."""
        self.steady = await asyncio.to_thread(steady_voice.load_all, self.cfg, self.t.out_rate)
        texts: dict[str, str] = {
            "silence_prompt": self._cfg_line("silence_prompt_text"),
            "silence_goodbye": self._cfg_line("silence_goodbye_text"),
            "closing": self._closing_text(),
            "error": _s.ERROR_LINE,
            "hello_reply": _s.HELLO_REPLY["hindi"],
            "hear_you": _s.HEAR_YOU_REPLY["hindi"],
            "line_back": _s.LINE_BACK,
            "opening_reply": _s.OPENING_REPLY["inbound" if self.direction == "inbound" else "outbound"],
        }
        for i, w in enumerate(_s.CHECK_IN_LINES["hindi"]):
            texts[f"check_in_hindi_{i}"] = w
        if self.cfg.get("listening_sounds", True):
            for i, w in enumerate(_s.LISTENING_SOUNDS["hindi"]):
                texts[f"listen_{i}"] = w
        for i, (word, said) in enumerate(steady_voice.filler_lines(self.cfg).items()):
            texts[f"filler_{i}"] = said
            self._filler_texts[f"filler_{i}"] = word

        await self._build_clips(texts, self.cfg)

    async def _build_clips(self, texts: dict[str, str], cfg: dict) -> None:
        def too_long(key: str, pcm: bytes) -> bool:
            """A filler plays before the real answer: a long one would hold it up."""
            return key.startswith(("filler_", "en_filler_")) and len(pcm) / 2 / self.t.out_rate > _s.FILLER_MAX_SEC

        async def one(key: str, text: str) -> None:
            if not text.strip() or key in self.clips:
                return
            try:
                pcm = self.steady.get(text) if cfg is self.cfg else None
                pcm = pcm or await _s.tts_rest(text, cfg, self.t.out_rate)
                if too_long(key, pcm):  # one fresh take: most are under 2 s
                    _s.forget_clip(text, cfg, self.t.out_rate)
                    pcm = await _s.tts_rest(text, cfg, self.t.out_rate)
                if not pcm:
                    _s.log.warning("clip %s came back silent: not used", key)
                    return
                if too_long(key, pcm):
                    _s.forget_clip(text, cfg, self.t.out_rate)  # so the next call tries again
                    _s.log.warning("filler %s came back %.1f s long: not used", key, len(pcm) / 2 / self.t.out_rate)
                    return
                # listening sounds are said softly, under the customer's voice
                self.clips[key] = _s.scale_volume(pcm, _s.LISTENING_VOLUME) if "listen_" in key else pcm
            except Exception as e:  # noqa: BLE001
                _s.log.warning("clip %s failed: %s", key, e)

        await asyncio.gather(*(one(k, v) for k, v in texts.items()))

    async def _prepare_english_clips(self) -> None:
        """The English call's fixed lines, fillers and listening sounds, built when the call switches."""
        texts = {f"en_{k}": _s.fill_template(v, self.cfg, self.lead) for k, v in _s.ENGLISH_LINES.items()}
        texts.update({f"check_in_english_{i}": w for i, w in enumerate(_s.CHECK_IN_LINES["english"])})
        if self.cfg.get("fillers_enabled", True):
            for i, w in enumerate(_s.ENGLISH_FILLERS):
                texts[f"en_filler_{i}"] = w + "."
                self._filler_texts[f"en_filler_{i}"] = w
        if self.cfg.get("listening_sounds", True):
            for i, w in enumerate(_s.LISTENING_SOUNDS["english"]):
                texts[f"en_listen_{i}"] = w
        await self._build_clips(texts, _s.english_voice_cfg(self.cfg))

    @property
    def english(self) -> bool:
        return self.language_pref == "english"

    def _set_language(self, lang: str | None, *, auto: bool) -> None:
        """Switch the call's language. English: replies, fillers and fixed lines in English, read with the
        Indian-English voice settings; the pre-opened voice socket is replaced (it was set up for Hindi)."""
        was_english = self.english
        self._flag("language", lang, "auto" if auto else "asked")
        self._lang_auto = auto and lang == "english"
        if self.english == was_english:
            return
        _s.log.info("session %s language -> %s%s", self.uuid, lang or "default", " (auto)" if self._lang_auto else "")
        self.tts_cfg = _s.english_voice_cfg(self.cfg) if self.english else self.cfg
        self._refresh_spare_tts()
        if self.english:
            _s.spawn(self._prepare_english_clips())

    def _update_language(self, user_text: str) -> str | None:
        """Track the language the customer wants; returns the note for this reply (None = default rules)."""
        asked = _s.language_request(user_text)
        if asked:
            self._set_language(asked, auto=False)
        elif _s.spoke_english(user_text):
            self._english_streak += 1
            if self.language_pref is None and self._english_streak >= 2:
                self._set_language("english", auto=True)  # two English turns in a row: they prefer English
        else:
            if _s.spoke_hindi(user_text):
                self._english_streak = 0
                if self._lang_auto:
                    self._set_language(None, auto=False)  # back to Hindi on their own: follow them
        if self.english:
            return _s.ENGLISH_AUTO_NOTE if self._lang_auto else _s.ENGLISH_PREFERRED_NOTE
        if self.language_pref != "hindi" and _s.spoke_english(user_text):
            return _s.ENGLISH_TURN_NOTE
        return None

    def _system_line(self, key: str) -> tuple[str, str]:
        """(clip key, text) of a fixed line ("silence_prompt", "silence_goodbye", "closing", "error", "line_back") in
        the call's language."""
        if self.english:
            en_key = "inbound_closing" if key == "closing" and self.direction == "inbound" else key
            return f"en_{en_key}", _s.fill_template(_s.ENGLISH_LINES.get(en_key, ""), self.cfg, self.lead)
        texts = {
            "silence_prompt": self._cfg_line("silence_prompt_text"),
            "silence_goodbye": self._cfg_line("silence_goodbye_text"),
            "closing": self._closing_text(),
            "error": _s.ERROR_LINE,
            "line_back": _s.LINE_BACK,
        }
        return key, texts.get(key, "")

    # ------------------------------------------------------------------ mood
    def _next_mood(self, user_text: str) -> tuple[str | None, int]:
        """The customer's mood after this turn (and the count of one- or two-word answers in a row)."""
        if not self.cfg.get("mood_matching", True):
            return None, 0
        found = _s.detect_mood(user_text)
        short = self._short_answers + 1 if len(_s._norm_words(user_text)) <= 2 else 0
        mood = self.mood
        if found == "friendly":
            mood = "friendly"
        elif found in ("irritated", "busy"):
            if not (mood == "irritated" and found == "busy"):  # irritated outranks busy
                mood = found
        elif mood in ("busy", "irritated") and (_s.asks_for_info(user_text) or _s.talks_on(user_text, self._last_agent_text())):
            mood = None  # they go on talking to us: they have the time (call 98 kept offering a call back), or are calm again
        elif found == "brief" and mood != "busy" and mood != "irritated":
            mood = "brief"
        elif mood in (None, "brief", "friendly"):
            if short >= 3:
                mood = "brief"
            elif mood == "brief":
                mood = None  # they are talking normally again
        return mood, short

    def _update_mood(self, user_text: str) -> str | None:
        """Track the mood; returns the note for this reply. Only her words follow the mood, never her voice."""
        before = self.mood
        mood, self._short_answers = self._next_mood(user_text)
        self._flag("mood", mood, "words")
        if self.mood != before:
            _s.log.info("session %s mood -> %s", self.uuid, self.mood or "neutral")
        return _s.MOOD_NOTES.get(self.mood) if self.mood else None

    def _language_preview(self, text: str) -> str | None | bool:
        """The language note _update_language would return for `text`, without changing anything; False when
        this turn would switch the call's language (then nothing is prepared ahead)."""
        if _s.language_request(text):
            return False
        if _s.spoke_english(text) and self.language_pref is None and self._english_streak + 1 >= 2:
            return False
        if self._lang_auto and _s.spoke_hindi(text):
            return False
        if self.english:
            return _s.ENGLISH_AUTO_NOTE if self._lang_auto else _s.ENGLISH_PREFERRED_NOTE
        if self.language_pref != "hindi" and _s.spoke_english(text):
            return _s.ENGLISH_TURN_NOTE
        return None

    # ------------------------------------------------------------------ greeting
    async def _greet(self) -> None:
        # Inbound: the caller already waits for us, so the short "hello" window starts now and overlaps the
        # greeting synthesis. Outbound: the customer gets the full window after it (they often say "Hello?").
        inbound_deadline = time.monotonic() + _s.INBOUND_HELLO_WAIT_SEC if self.direction == "inbound" else None
        try:
            if self.greeting_pcm is None and self.greeting_text:
                self.greeting_pcm = await _s.tts_rest(self.greeting_text, self.cfg, self.t.out_rate)
        except Exception as e:  # noqa: BLE001
            # The customer would hear silence: end now instead of logging a greeting nobody heard.
            self.failure = _s.classify(e, "sarvam_tts")
            _s.log.error("greeting TTS failed on %s: %s", self.uuid, e)
            await self.t.send_event({"type": "error", "detail": f"Voice (TTS) failed: {e}"})
            await self.end("error")
            return
        # Let the customer say "Hello?" first (common on Indian calls) — but don't wait long.
        await self._set_state("listening")
        deadline = inbound_deadline or time.monotonic() + _s.HELLO_WAIT_SEC
        while time.monotonic() < deadline and not self.user_speaking:
            await asyncio.sleep(0.05)
        if self.user_speaking:  # already talking: let them finish (bounded), then greet
            hard = time.monotonic() + 2.5
            while self.user_speaking and time.monotonic() < hard:
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.15)
        if self.ending:
            return
        self.greeted = True
        if not self.greeting_text:  # no opening line configured: answer whatever they said first
            await self._after_agent_turn(end_call=False)
            return
        if self.greeting_text:
            self.greeting_playing = True
            self._turn_seq += 1
            self._active_turn = self._turn_seq
            await self._set_state("speaking")
            try:
                await self._play_pcm(self.greeting_pcm or b"", self._active_turn)
                self.history.append({"role": "assistant", "content": self.greeting_text})
                self.agent_words += len(self.greeting_text.split())
                try:  # phase 4: a failed write used to leave greeting_playing on, so no line of theirs was answered
                    self._agent_turn_db_id = await repo.run_db(repo.add_turn, self.call_id, "agent", self.greeting_text,
                                                               self.offset_ms())
                except Exception:  # noqa: BLE001
                    _s.log.exception("session %s: the greeting's transcript line was not saved", self.uuid)
                with contextlib.suppress(Exception):
                    await self._emit_transcript("agent", self.greeting_text, True)
                await self._wait_playback(self._active_turn)
            finally:
                self.greeting_playing = False
            self._greeting_end = time.monotonic()
            if not self.ending and self.state == "speaking":
                await self._after_agent_turn(end_call=False)

    # ------------------------------------------------------------------ watchdog
    def _closing_text(self) -> str:
        """Said when the call hits its maximum length. Inbound callers get their own line and limit (they
        chose to call, so a real enquiry may run longer; the line promises an expert call-back)."""
        key = "inbound_closing_line" if self.direction == "inbound" else "closing_line"
        return _s.fill_template(self.cfg.get(key) or self.cfg.get("closing_line", ""), self.cfg, self.lead)

    def _cfg_line(self, key: str) -> str:
        """A fixed line from Settings with its {company_name} / {lead_name_ji} placeholders filled in (spoken
        as written otherwise)."""
        return _s.fill_template(self.cfg.get(key) or "", self.cfg, self.lead).strip()

    async def _watchdog(self) -> None:
        """Phase 4 (14 Dec 2026): one error inside it (a database write of a silence prompt) used to stop the silence
        prompts, the call's time limit and the line-down end for the rest of the call. It now starts again."""
        errors = 0
        while not self.ending:
            try:
                await self._watchdog_loop()
                return
            except asyncio.CancelledError:
                return
            except Exception:  # noqa: BLE001
                errors += 1
                _s.log.exception("session %s: watchdog error %d, starting it again", self.uuid, errors)
                await asyncio.sleep(0.5)

    async def _watchdog_loop(self) -> None:
        if self.direction == "inbound":
            max_sec = int(self.cfg.get("inbound_max_call_sec") or 600)
        else:
            max_sec = int(self.cfg.get("max_call_sec") or 300)
        timeout = float(self.cfg.get("silence_timeout_sec") or 10)
        final_wait = float(self.cfg.get("silence_final_wait_sec") or 3)
        try:
            while not self.ending:
                await asyncio.sleep(0.25)
                now = time.monotonic()
                line = self.phone_line
                if line is not None:
                    if line.tick(now):
                        _s.log.warning("phone line down on %s: nothing has come for %.1f s", self.uuid, line.silent_for(now))
                    if line.down and line.silent_for(now) >= _s.GIVE_UP_SEC:
                        await self.end("connection_lost")
                        return
                    if line.breaking(now):
                        continue  # she can't be heard, and this isn't the customer being quiet: no line check, no goodbye
                if now - self.t0 > max_sec:
                    await self._speak_clip_and_end("closing", "max_duration")
                    return
                if self.user_speaking and now - self.last_user_activity > 6:
                    self.user_speaking = False
                if (self._open_line is not None and not self.user_speaking
                        and now - self._last_stt_speech > _s.NO_FINAL_SEC):
                    # speech began and no transcript came (roadmap B1): a later one starts a line of its own
                    self._line_is(self._open_line, "no_final")
                    self._open_line = None
                if not self.greeted or self.greeting_playing:
                    continue
                noise_only = now - self._last_stt_speech > 3.0  # energy VAD alone is not speech
                busy = (self.user_speaking or (self.vad.speaking and not noise_only)
                        or self.responding() or self.agent_audible())
                if (self.pending_user and not busy and self._pending_since and now - self._pending_since > 1.5
                        and not (self._debounce_task and not self._debounce_task.done())):
                    # self-heal: input that nothing is going to answer (lost race) gets answered now
                    _s.log.info("answering stranded input on %s", self.uuid)
                    self.respond_after_playback = False
                    self._start_response()
                    continue
                if busy or self.pending_user:
                    continue
                if (_s.settings.stt_silence_check and self.stt is not None
                        and not getattr(self.stt, "hearing_ok", lambda: True)()):
                    # speech recognition is reconnecting or misses its pings: their silence can't be told from our
                    # deafness, so no "are you there?" and no goodbye now; the silence clock starts again once it hears
                    self.last_user_activity = now
                    continue
                if self._line_back_at and max(self._last_words_at, self.play_until) > self._line_back_at:
                    self._line_back_at = 0.0  # one of them has spoken since
                if self._line_back_at:
                    if now - self._line_back_at >= _s.LINE_BACK_WAIT_SEC:
                        self._line_back_at = 0.0
                        self._line_sorries += 1
                        await self._speak_system(*self._system_line("line_back"))
                    continue
                quiet_since = max(self.last_user_activity, self.play_until)
                if self._opening_wait and not self._opened and now - quiet_since >= _s.OPENING_WAIT_SEC:
                    await self._speak_system(*self._opening_line())
                    continue
                if self._await_reaction and self.silence_stage == 0 and now - quiet_since >= _s.ANSWER_WAIT_SEC:
                    self._await_reaction = False  # once: a longer silence is the normal line check below
                    await self._speak_system(*self._check_in_line())
                    continue
                if self.silence_stage == 0 and now - quiet_since >= timeout:
                    self.silence_stage = 1
                    await self._speak_system(*self._system_line("silence_prompt"))
                    self._silence_prompt_end = self.play_until
                elif self.silence_stage == 1 and now - max(quiet_since, self._silence_prompt_end) >= final_wait:
                    if await self._speak_clip_and_end("silence_goodbye", "silence_timeout"):
                        return
        except asyncio.CancelledError:
            pass

    def _check_in_line(self) -> tuple[str, str]:
        """(clip key, text) of the gentle "anything else?" after a quiet pause, a different one each time. Made at
        the start of the call: synthesised on the spot, it could start just as the customer begins to speak."""
        lang = "english" if self.english else "hindi"
        lines = _s.CHECK_IN_LINES[lang]
        i = self._check_ins % len(lines)
        self._check_ins += 1
        return f"check_in_{lang}_{i}", lines[i]

    async def _level_reporter(self) -> None:
        try:
            while not self.ending:
                await asyncio.sleep(0.125)
                now = time.monotonic()
                while self._level_q and self._level_q[0][1] < now:
                    self._level_q.popleft()
                agent = self._level_q[0][2] if self._level_q and self._level_q[0][0] <= now else 0.0
                user = self._user_level
                self._user_level *= 0.5
                _s.bus.publish({"type": "level", "uuid": self.uuid, "user": round(user, 3), "agent": round(agent, 3)})
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------------ end
    async def end(self, reason: str) -> None:
        """End the call. Shutdown runs in its own shielded task so a cancelled caller
        (e.g. a dropped websocket handler) can never skip saving the call."""
        if self.ending:
            await self.ended.wait()
            return
        self.ending = True
        self._ended_at = time.monotonic()
        if self.phone_line is not None:
            self.phone_line.close(self._ended_at)
            if (not self.phone_line.sound and reason in ("user_hangup", "silence_timeout")
                    and _s.settings.provider == "plivo" and self._ended_at - self.t0 >= _s.NEVER_SEC):
                _s.log.warning("session %s: no sound ever came from their side (%d packets, %s)", self.uuid,
                            self.phone_line.packets, reason)
                reason = "connection_lost"  # (they may have talked all the time)
        self.end_reason = reason
        _s.log.info("session %s ending: %s", self.uuid, reason)
        self._shutdown_task = _s.spawn(self._shutdown(reason))
        await asyncio.shield(self._shutdown_task)

    async def _shutdown(self, reason: str) -> None:
        self._drop_prefetch("call ended")
        try:
            task = self._respond_task
            if task and not task.done():
                task.cancel()
            for t in self._tasks:
                t.cancel()
            if self._spare_task:
                self._spare_task.cancel()
            if self._notes_task:
                self._notes_task.cancel()
            await asyncio.gather(*(s.close() for s in (self._spare_tts, self.stt) if s), return_exceptions=True)
            await self._set_state("ended")
            try:
                await self._finalize()  # save before telling the client, so its next fetch is complete
            except Exception:  # noqa: BLE001
                _s.log.exception("finalize failed for %s", self.uuid)
                await self._finalize_minimal()
            with contextlib.suppress(Exception):
                await self.t.close(reason)
        finally:
            self.ended.set()
            if self.on_finished:
                with contextlib.suppress(Exception):
                    await self.on_finished(self)

    async def _finalize_minimal(self) -> None:
        """Phase 4: what must be saved even when _finalize fails: the call ends, with its length and its own recording."""
        try:
            path = _s.settings.recordings_dir / f"{self.uuid}.wav"
            rec_path = None
            with contextlib.suppress(Exception):
                if getattr(self, "recorder", None) is not None and not path.exists():
                    self.recorder.save(path)
                rec_path = str(path) if path.exists() else None
            duration = round(time.monotonic() - self.t0, 1)
            await repo.run_db(lambda: repo.update_call(
                self.uuid, status="completed", end_reason=self.end_reason or "error", ended_at=repo.now(),
                duration_sec=duration, recording_path=rec_path,
                metrics={"finalize_failed": True, "user_words": self.user_words, "turns": self.turns}))
        except Exception:  # noqa: BLE001
            _s.log.exception("even the minimal save failed for %s", self.uuid)

    async def _finalize(self) -> None:
        uses = self.meter.take()  # a request still running now is written on its own when it ends
        metering.end_call(self.uuid)
        since_end = time.monotonic() - self._ended_at if self._ended_at else 0.0
        duration = time.monotonic() - self.t0 - since_end
        path = _s.settings.recordings_dir / f"{self.uuid}.wav"
        try:
            await asyncio.to_thread(self.recorder.save, path)
            rec_path: str | None = path.relative_to(_s.settings.recordings_dir.parent).as_posix() if path.exists() else None
        except Exception as e:  # noqa: BLE001
            _s.log.error("recording save failed: %s", e)
            rec_path = None
        metrics: dict[str, Any] = {
            "turns": self.turns,
            "user_words": self.user_words,
            "agent_words": self.agent_words,
            "agent_audio_ms": self.agent_audio_ms,  # 0 = the customer never heard the agent
        }
        if self.latencies:
            metrics["avg_latency_ms"] = int(sum(self.latencies) / len(self.latencies))
        if self.heard_waits:  # what the customer waited (see _heard_wait): the call page and the reports show this
            metrics.update({"heard_ms_p50": _s.nearest_rank(self.heard_waits, 0.5),
                            "heard_ms_p95": _s.nearest_rank(self.heard_waits, 0.95), "heard_turns": len(self.heard_waits)})
        metrics.update({
            "settings_rev": self.settings_rev, "barge_ins": self.barge_ins, "replies_held": self.replies_held,
            "quick_replies": self.quick_replies, "background_ignored": self.background_ignored,
            "noise_ignored": self.noise_ignored,
            "discarded": self.discards,  # what was not answered, and why (S-2; review/evidence.py)
            "false_starts": self.false_starts,
            "early_replies": self.prefetch_used, "language": self.language_pref or "default",
            "mood": self.mood or "neutral",
            # "don't call me" heard on the call (roadmap D2: the lead becomes Do-Not-Call when the call ends,
            # call_state.wants_no_calls), a request to delete their recording / number (flagged on the dashboard), the
            # line and reason that set each flag, and every sentence the reply guard replaced
            "no_calls": self.no_calls, "deletion_request": self.deletion_request, "guard": self.guard_events,
            "flags_why": {name: dataclasses.asdict(w) for name, w in sorted(self.owned.why.items())},
            "kept_going": self.kept_going,
        })
        if self.sounds:
            metrics["sounds"] = self.sounds
        # roadmap F1: AI tokens and their cost, seconds of sound sent to speech recognition, the voice's characters
        metrics["usage"] = metering.summary(uses, voice_chars=self.meter.voice_chars,
                                            stt_sec=float(getattr(self.stt, "audio_sec", 0.0) or 0.0))
        # roadmap B1: every customer line with what happened to it, and where the time before each reply went
        if self._open_line is not None and self._open_line["what"] is None:
            self._line_is(self._open_line, "no_final")
        for line in self.lines:
            if line["what"] is None:
                line["what"] = "unanswered"
        metrics.update({"lines": self.lines[:_s.MAX_LINES_KEPT],
                        "line_counts": dict(Counter(line["what"] for line in self.lines)),
                        "speech_trace": self.speech_trace})
        if self._reading_tasks:  # roadmap C: the last message's reading, if it comes soon (else the state goes without it)
            await asyncio.wait(list(self._reading_tasks), timeout=_s.READING_WAIT_SEC)
        self._shadow_state()  # roadmap D1: the final state, every line's outcome now known
        if self.call_state is not None:
            metrics["call_state"] = {"version": self.call_state.version, "messages": len(self.call_state.messages),
                                     "facts": len(self.call_state.facts), "unanswered": self.call_state.unanswered,
                                     "differences": self.state_differences[:20]}
            # roadmap E: their questions by what became of them; "questions_open" = still pending when the call ended
            # (for the review and the dashboard)
            metrics["questions"] = self.call_state.ledger_counts
            metrics["questions_open"] = self.call_state.ledger_counts.get("pending", 0)
            if self.call_state.sales:  # SUPER S1-1: the sales profile's counts (the profile itself is in call_states)
                metrics["sales"] = sales_profile.summary_of(self.call_state.sales)
                try:  # SUPER S1-2: the lead engine's priority and next action (measurement; the AI's stays beside it)
                    metrics["lead_engine"] = lead_engine.decide(
                        sales_profile.build(self.call_state.to_dict()), self.cfg).to_dict()
                except Exception:  # noqa: BLE001
                    _s.log.exception("session %s: the lead engine failed", self.uuid)
        if self.owned.readings:  # roadmap C: how many messages were read, and on which decisions reading and rules differ
            differs = Counter(k for e in self.owned.readings.values() for k in (e.get("differs") or {}))
            metrics["message_readings"] = {
                "read": sum(e.get("reading") is not None for e in self.owned.readings.values()),
                "unusable": sum(e.get("reading") is None for e in self.owned.readings.values()), "differs": dict(differs),
                # roadmap C cut-over: where a switched-on decision went by the reading instead of the rules
                "used": dict(Counter(k for e in self.owned.readings.values() for k in (e.get("used") or {})))}
            heard = objections.heard(self.owned.readings, self.cfg)  # SUPER S1-4: their pushback, and the team's answer
            if heard:
                metrics["objections_heard"] = heard
        if self.phone_line is not None:  # the phone line itself: how often it went down, the longest gap in their sound
            metrics.update({"line_drops": self.phone_line.drops, "line_packets": self.phone_line.packets,
                            "line_gap_ms": int(self.phone_line.longest_gap * 1000)})
        status, end_reason = "completed", self.end_reason
        if self.direction == "inbound" and self.agent_audio_ms == 0 and self.t.channel == "phone":
            # The caller never heard us (greeting failed, or they hung up first): a missed call the team
            # calls back, not an answered one. The analysis words the summary from the original reason.
            # (A browser rehearsal never counts as missed and nobody calls a test back: it stays completed.)
            status, end_reason = "failed", "error"
            metrics["session_end_reason"] = self.end_reason
        await repo.run_db(
            lambda: repo.update_call(
                self.uuid,
                status=status,
                end_reason=end_reason,
                ended_at=repo.now() - timedelta(seconds=since_end),
                duration_sec=round(duration, 1),
                recording_path=rec_path,
                metrics=metrics,
                stamp=self.stamp,
            )
        )
        try:
            await repo.run_db(metering.save, uses)
        except Exception as e:  # noqa: BLE001  (the call's own record above is what matters)
            _s.log.error("AI usage of %s not written: %s", self.uuid, e)
        if self.call_state is not None and _s.settings.call_state_v1:
            try:  # roadmap D1: what the call knew, written once (shadow)
                await repo.run_db(call_state_mod.save, self.call_id, self.call_state)
            except Exception as e:  # noqa: BLE001
                _s.log.error("call state of %s not written: %s", self.uuid, e)


# last, so that importing this module first works too (session.py imports the mixins to build CallSession)
from . import session as _s  # noqa: E402
