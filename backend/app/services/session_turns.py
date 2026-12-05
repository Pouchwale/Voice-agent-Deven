"""Turn taking: when a reply starts, quick replies, holding, interrupting.

CallSession's methods, moved unchanged out of session.py (SUPER wave 3, step 2). A name that session.py
defines, or that tests replace on the session module, is read as `_s.NAME` when the line runs, as before.
"""
from __future__ import annotations

import asyncio
import time

from . import end_of_turn, repo


class TurnsMixin:
    # ------------------------------------------------------------------ quick replies
    def _repeated_hello(self, text: str, now: float) -> bool:
        """Another plain "Hello" right after we answered one: the same check (STT often splits "Hello?
        Hello?" in two). It neither interrupts our answer nor gets a second one."""
        return (bool(self._quick_replies) and now - self._quick_replies[-1] < _s.QUICK_REPLY_ECHO_SEC
                and _s.hello_check(text) == "hello")

    def _try_quick_reply(self, text: str, now: float) -> bool:
        """"Hello? Hello?" / "are you there?" / "can you hear me?" mid-call: answer at once with a ready clip
        ("जी, मेरी आवाज़ आ रही है?") instead of the LLM carrying on with the script."""
        if (not self.greeted or self.greeting_playing or self.pending_user or self.agent_audible()
                or self.responding()):
            return False
        kind = _s.hello_check(text)
        if kind is None or sum(1 for t in self._quick_replies if now - t < 30) >= _s.QUICK_REPLY_LIMIT:
            return False
        self._quick_replies.append(now)
        self.quick_replies += 1
        self._drop_prefetch("quick reply")
        lang = "english" if self.english else "hindi"
        reply = (_s.HEAR_YOU_REPLY if kind == "hear_me" else _s.HELLO_REPLY)[lang]
        key = ("en_" if self.english else "") + ("hear_you" if kind == "hear_me" else "hello_reply")
        if kind == "hello" and not self.turns and not self.english and not self._opened:
            key, reply = self._opening_line()
        _s.log.info("quick reply on %s (%s): %s", self.uuid, kind, reply)
        self.history.append({"role": "user", "content": text})
        self._respond_task = asyncio.get_running_loop().create_task(self._speak_system(key, reply))
        return True

    def _opening_line(self) -> tuple[str, str]:
        """(clip key, text) for "Hello?" (or nothing clear) as the first thing after her greeting; said once a call."""
        self._opened = True
        self._opening_wait = False
        return "opening_reply", _s.OPENING_REPLY["inbound" if self.direction == "inbound" else "outbound"]

    def _schedule_response(self, defer: bool = False) -> None:
        if not self.greeted or self.greeting_playing:
            # customer spoke during/before the greeting: answer after it (unless it was just "hello")
            self.respond_after_playback = True
            return
        if self.agent_audible() and (defer or not self.responding()):
            self.respond_after_playback = True  # answer once the agent finishes its sentence
            return
        if self._debounce_task and not self._debounce_task.done():
            self._debounce_task.cancel()
        self._debounce_task = asyncio.get_running_loop().create_task(self._debounced_respond())

    async def _debounced_respond(self) -> None:
        try:
            await asyncio.sleep(0.04)
            if _s.sounds_unfinished(" ".join(self.pending_user)):
                # trailed off mid-thought ("...और"): give them a moment before jumping in. If they go on,
                # speech_start holds the reply below and their next final restarts this debounce.
                grace = time.monotonic() + (end_of_turn.grace(" ".join(self.pending_user)) if end_of_turn.on()
                                            else _s.UNFINISHED_GRACE_SEC)  # (roadmap B5: by how it trails off)
                while not self.user_speaking and time.monotonic() < grace:
                    await asyncio.sleep(0.05)
            # customer continued talking: wait (bounded) — a new final restarts this debounce
            deadline = time.monotonic() + 2.5
            while self.user_speaking and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            if self.responding():
                await self.interrupt("new_input")
            self._start_response()
        except asyncio.CancelledError:
            pass

    def _take_pending(self) -> str:
        text = " ".join(t.strip() for t in self.pending_user if t.strip())
        self.pending_user.clear()
        self._pending_since = 0.0
        return text

    def _start_response(self) -> None:
        text = self._take_pending()
        if not text or self.ending:
            return
        # the lines this reply answers: settled when it is heard, given back if it is cancelled before (roadmap B1)
        self._reply_lines, self._waiting_lines = self._waiting_lines, []
        self._reply_turn, self._reply_heard = -1, False
        now = time.monotonic()
        # measure from when the customer actually stopped talking (server VAD), not from now
        self._turn_user_end = self._last_speech_end if 0 < now - self._last_speech_end < 4 else now
        self._turn_voice_end = self._last_voiced_at if 0 < now - self._last_voiced_at < 4 else 0.0
        self._turn_final_at = self._last_final_at if 0 < now - self._last_final_at < 4 else 0.0
        self._respond_task = asyncio.get_running_loop().create_task(self._respond(text))

    async def _after_agent_turn(self, *, end_call: bool) -> None:
        if end_call:
            # words too quiet to stop her goodbye wait here: anything but another "bye" is answered first
            left = " ".join(self.pending_user)
            if not left or _s.ends_the_conversation(left) or _s.is_backchannel(left, greeting=True) or _s.nothing_more(left):
                await self.end("agent_ended")
                return
            _s.log.info("session %s: call kept going (they were speaking during the goodbye): %s", self.uuid, left[:80])
            self.kept_going += 1
            self.respond_after_playback = True
        await self._set_state("listening")
        self.last_user_activity = max(self.last_user_activity, time.monotonic())
        if self.respond_after_playback:
            self.respond_after_playback = False
            if self.pending_user:  # backchannels were already filtered when they arrived
                self._turn_user_end = time.monotonic()
                self._start_response()

    async def _hold_reply(self) -> None:
        """The customer paused (STT closed their sentence) and went on talking before our reply made a sound.
        Take the reply back and answer everything they said together once they finish, instead of starting
        to talk over them. Their words go back in the queue, so nothing is lost even if no more words come
        (the watchdog answers stranded input)."""
        text = self._reply_user_text
        if not text:
            return
        _s.log.info("reply held on %s: the customer went on talking", self.uuid)
        self.replies_held += 1
        self._reply_user_text = ""
        await self.interrupt("customer went on")
        if self.history and self.history[-1] == {"role": "user", "content": text}:
            self.history.pop()  # the cancelled reply's question goes back with the rest of what they say
        self.turns = max(0, self.turns - 1)
        if self._turn_counts is not None:  # counted again with the rest: one English sentence switched the call to English
            _, self._english_streak, self._short_answers = self._turn_counts
        self.pending_user.insert(0, text)
        self._pending_since = self._pending_since or time.monotonic()

    async def interrupt(self, why: str) -> None:
        """Barge-in: stop the agent immediately.

        All state changes happen synchronously first, so input arriving while this coroutine
        awaits already sees a silent, free agent (no stale respond_after_playback flags). The
        cancelled reply saves its cut text in its own cleanup; the next reply waits for that.
        """
        self._barge_pending = False
        if not (self.agent_audible() or self.responding()) or self.ending:
            return
        _s.log.info("barge-in on %s (%s)", self.uuid, why)
        self._interrupted_at = time.monotonic()
        playing, self._playing = self._playing, None
        if playing is not None and playing["turn"] == self._active_turn and self.agent_audible():
            # cut off while its whole text was already in the conversation: keep only what they heard
            said = self._note_cut(playing["sentences"], playing["ends"], playing["start"], self._interrupted_at,
                                  playing["user"])
            whole = {"role": "assistant", "content": playing["said"]}
            if said != playing["said"] and self.history and self.history[-1] == whole:
                if said:
                    self.history[-1] = {"role": "assistant", "content": said}
                else:
                    self.history.pop()
                if self._last_reply is not None and self._last_reply["turn"] == playing["turn"]:
                    self._last_reply["text"] = said
            for entry in reversed(self.speech_trace[-3:]):  # roadmap E: cut while playing (B1's "cut": while being made)
                if entry.get("turn") == playing["turn"]:
                    entry.update(cut_playing=True, said=(said or "")[:_s.MAX_SAID_KEPT])
                    break
        if why in ("speech", "speech_overlap", "new_input"):
            self.barge_ins += 1
        self._drop_prefetch("barge-in")
        was_audible = self.agent_audible()
        if why in ("speech", "speech_overlap"):
            # for false starts: how much of this reply the customer had heard when their sound began
            now = time.monotonic()
            first = self._turn_first_audio
            began = self._stt_speech_start_at if self._stt_speech_start_at > first else now
            self._cut = ({"at": now, "heard": max(0.0, began - self._turn_heard_from), "turn": self._active_turn,
                          "again": self._active_turn == self._retry_turn}
                         if was_audible and first and not self.greeting_playing else None)
        unplayed_ms = max(0, int((self.play_until - time.monotonic()) * 1000))
        self._active_turn = -2  # invalidates audio of the current turn
        task = self._respond_task
        if task and not task.done() and not self._reply_heard and self._reply_lines:
            # cancelled before they heard it: its lines wait for the next reply (roadmap B1), here and not in its own
            # cleanup, which may run after the next reply has already taken the waiting lines
            self._waiting_lines[:0] = self._reply_lines
            self._reply_lines = []
        if why in ("speech", "speech_overlap"):
            unsaid = self._reply_user_text if task and not task.done() and not self._turn_first_audio else ""
            self._unsaid = (time.monotonic(), unsaid) if unsaid else None
        self._respond_task = None
        self.play_until = time.monotonic()
        self.agent_audio_ms = max(0, self.agent_audio_ms - unplayed_ms)
        self._level_q.clear()
        self.recorder.interrupt_agent()
        self.greeting_playing = False
        if task and not task.done():
            task.cancel()
            self._cancelled_reply = task
        await self.t.clear()
        if _s.bus.has_audio_listeners(self.uuid):
            _s.bus.publish_audio(self.uuid, '{"type":"clear"}')
        if was_audible and self._agent_turn_db_id:
            _s.spawn(repo.run_db(repo.mark_turn_interrupted, self._agent_turn_db_id, None))
            await self._emit_transcript("agent", self._agent_turn_text or "", True, interrupted=True)
        await self._set_state("listening")


# last, so that importing this module first works too (session.py imports the mixins to build CallSession)
from . import session as _s  # noqa: E402
