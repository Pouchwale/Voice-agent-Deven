"""Her reply: turn notes, message readings, the AI's tokens, guards and checks.

CallSession's methods, moved unchanged out of session.py (SUPER wave 3, step 2). A name that session.py
defines, or that tests replace on the session module, is read as `_s.NAME` when the line runs, as before.
"""
from __future__ import annotations

import asyncio
import contextlib
import random
import re
import time
import unicodedata
from typing import TYPE_CHECKING

from . import (agent_config, ask_reader, call_memory, call_state as call_state_mod, early_reply, end_reader,
    line_reader, message_reading, order_reader, preflight, pressing, repo)

if TYPE_CHECKING:  # used only in annotations, which are never evaluated (`from __future__ import annotations`)
    from typing import Any, AsyncIterator
    from .reply_guard import AllowedNumbers
    from .session_rules import _ReplyRules
    from .session import _Prefetch


class ReplyMixin:
    def _messages(self, history: list[dict], notes: list[str]) -> list[dict]:
        """What the LLM sees: the cached static prompt, the call's details, the whole conversation so far, then this
        turn's notes (mood first, language and answer-then-wait last: the last word is the strongest). The whole call:
        with only the last 24 messages, call 82 (8 min, 2026-11-24) asked again after 5 minutes for the product,
        the pouch type and the variants the customer had given in its first minute."""
        return [{"role": "system", "content": self.system_prompt},
                {"role": "system", "content": self.lead_prompt}, *history[-_s.MAX_HISTORY_MESSAGES:],
                *({"role": "system", "content": n} for n in notes)]

    def _turn_notes(self, text: str, mood: str | None, no_calls: str | None, language: str | None,
                    upto: int | None = None) -> list[str]:
        """This turn's notes. A customer who asked for something gets the answer-then-wait note (or, for what only a
        person can commit to, the hand-over note), last. What they
        ask about is not their company name, even when it says "आपके brand का नाम क्या है". Words that were probably
        misheard are asked about first. What they ask for the third time is left out (pressing)."""
        misheard = _s.misheard_note(text)
        last = self._last_agent_text(upto)
        open_q = _s.open_question(self) if _s.settings.ledger_policy else None  # roadmap E (off: None)
        drug = _s.drug_refused(self.history[:upto], text, getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS,
                            getattr(self, "notes", call_memory.EMPTY))
        meant = getattr(self, "meant", None)
        press = _s.Pressed() if drug is not None else _s.pressed(
            self.history[:upto], text, getattr(self, "notes", call_memory.EMPTY), no_calls=bool(no_calls),
            reads=getattr(self, "ask_reads", None), meant=meant)
        if _s.read_later(self.history[:upto], text, _s.later_lines(meant)) and not no_calls:
            mood = _s.MOOD_NOTES["busy"]
        q = press.rest if press.answer else text  # what this reply answers
        asked = (_s.reading_decides(self, text, "asks", _s.asks_for_info(q)) if q == text else _s.asks_for_info(q)) and not \
            pressing.asks_what_we_need(q)  # (her next question answers that one; roadmap C: the reading, switch on)
        # ("आपके brand का नाम क्या है?" asks for ours, also right after she asked for theirs)
        company = None if _s.asks_our_name(text) and not call_memory.introduces(text) else (
            _s.company_name_note(text, last, asked=asked) or _s.supplier_name_note(text, last, asked=asked))
        cut = getattr(self, "_cut_answer", None)
        cut = _s.cut_answer_note(cut["heard"], cut["rest"]) if cut and _s.finish_cut_answer(text, cut["rest"]) else None
        can_call = not misheard and not no_calls and not _s.asked_no_calls(text) and drug is None
        # a time stands when it answers "when should we call" or comes with asking for a call
        time_agreed = can_call and _s.says_a_time(text) and (
            _s.wants_our_expert(text) or _s.asks_for_a_call(text)
            # her question asked when to call ("कब call करूँ?"), not when their design is ready ("design कब तक ready हो
            # जाएगा?" answered "कल शाम 5 बजे तक" became an expert call: phase 3, 14 Dec 2026)
            or _s.asks_when_to_call(last))
        wait = None
        if _s.wants_to_end_call(text):
            wait = _s.HANG_UP_NOTE
        elif _s.is_cut_off(text):
            wait = _s.CUT_OFF_NOTE
        elif _s.asks_to_delete(text) and not misheard:
            wait = _s.DELETE_REQUEST_NOTE
        elif _s.wants_to_speak(text):
            wait = _s.LET_THEM_TALK_NOTE
        elif time_agreed:
            wait = _s.TIME_AGREED_NOTE
        elif can_call and _s.wants_our_expert(text):
            wait = _s.EXPERT_CALL_NOTE
        elif (not misheard and drug is None and _s.off_topic_now(self.history[:upto], text)
              and not _s.ends_the_conversation(text, last) and not _s.hello_check(text)):
            wait = _s.OFF_TOPIC_NOTE  # (call 117: after asking for a joke, food and money, they talked about their lunch)
        elif asked and not misheard:
            # the design / what-we-make answers come from the Knowledge base: with that section emptied, a person answers
            cfg = getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS
            knows_gst = any(_s._GST.search(_s.section_text(cfg, key)) for key in _s.BUSINESS_KEYS)
            wait = (_s.SMELL_NOTE if _s.about_smell(q)
                    else _s.GST_EXPERT_NOTE if _s.asks_gst_detail(q)
                    else _s.HAND_OVER_NOTE if _s.needs_expert(q) or (_s.asks_gst(q) and not knows_gst)
                    else _s.OWN_ANSWER_NOTE if _s.pushes_back_on_team(q)
                    else _s.GST_NOTE if _s.asks_gst(q)
                    else _s.DEADLINE_NOTE if _s.asks_if_by_then(q) and _s.section_text(cfg, "kb_delivery")
                    else _s.COLOUR_NOTE if _s.asks_colour_match(q) and "as close as possible" in
                    _s.section_text(cfg, "kb_products").lower()
                    else _s.COMPANY_INTRO_NOTE if _s.asks_which_company(q)
                    else _s.OUR_NAME_NOTE if _s.asks_our_name(q)
                    else _s.location_note(self.history, upto, cfg) if _s.asks_our_location(q)
                    else _s.visit_note(cfg) if _s.asks_visit(q)
                    else _s.NUMBER_SOURCE_NOTE if _s.asks_number_source(q) and "where we got their number" in
                    _s.section_text(cfg, "kb_boundaries").lower()
                    else _s.AI_QUESTION_NOTE if _s.asks_if_ai(q)
                    else _s.ORDER_STATUS_NOTE if _s.asks_order_status(q)
                    else _s.TEAM_WHEN_NOTE if _s.asks_when_team(q)
                    else _s.PRINT_TECH_NOTE if _s.asks_print_tech(q) and "hybrid led" in _s.section_text(cfg, "kb_products").lower()
                    else _s.COMPANY_INTRO_NOTE if _s.asks_about_our_company(q)
                    else (_s.DESIGN_NOTE if _s.section_text(cfg, "kb_design") else _s.HAND_OVER_NOTE) if _s.asks_if_we_design(q)
                    else (_s.NO_DESIGN_NOTE if _s.section_text(cfg, "kb_design") else _s.HAND_OVER_NOTE) if _s.has_no_design(q)
                    else (_s.WHAT_WE_MAKE_NOTE if _s.section_text(cfg, "kb_company") else _s.HAND_OVER_NOTE)
                    if _s.asks_what_we_make(q) else _s.ANSWER_THEN_WAIT_NOTE)
        smell = _s.SMELL_SAID_NOTE if wait is None and not misheard and _s.about_smell(text) else None
        # how many pieces and which pouch type: what the rules say about them is decided here, not by the model
        before = self.history[:upto]
        may_offer_kit = (not no_calls and not _s.asked_no_calls(text) and not _s._refused_product(before, text)
                         and drug is None)
        english = language in (_s.ENGLISH_AUTO_NOTE, _s.ENGLISH_PREFERRED_NOTE, _s.ENGLISH_TURN_NOTE)
        qty = None if drug is not None else _s.order_note(
            before, text, getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS,
            kit=may_offer_kit, english=english, reads=getattr(self, "order_reads", None))
        if (not misheard and may_offer_kit and wait in (None, _s.ANSWER_THEN_WAIT_NOTE) and _s.unsure_of_the_type(text, last)
                and not _s.kit_was_offered(before)):
            wait = _s.KIT_HELP_ANSWER_NOTE if asked else _s.KIT_HELP_NOTE
        told = None
        if (not misheard and not no_calls and wait not in (_s.HANG_UP_NOTE, _s.CUT_OFF_NOTE, _s.DELETE_REQUEST_NOTE)
                and _s.reading_decides(self, text, "told", _s.told_already(before, text, meant))):
            told = _s.TOLD_YOU_NOTE
            if mood == _s.MOOD_NOTES["irritated"]:
                mood = None  # it would have her say sorry for the call and end it
            if wait == _s.ANSWER_THEN_WAIT_NOTE:
                wait = None  # "कितनी बार बताऊँ" asks nothing (and TOLD_YOU_NOTE covers a real question)
        explain = _s.DETAIL_NOTE if wait == _s.ANSWER_THEN_WAIT_NOTE and _s.wants_detail(q) else None
        # she has told them the area: a question about the place in words the patterns don't know gets the exact one
        cfg = getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS
        address = (_s.exact_address(cfg) if wait == _s.ANSWER_THEN_WAIT_NOTE and _s.area_told(self.history[:upto])
                   and not _s.place_told(self.history[:upto]) else "")
        near = _s.where_next_note(address) if address else None
        needs = None
        # (her next question waits when she had asked none: she only says that again)
        say_again = _s.SAY_AGAIN_NOTE if (wait is None and not misheard and not no_calls and drug is None and told is None
                                       and last and _s.reading_decides(self, text, "cant_hear", _s.didnt_get_it(text))) else None
        known, understood_first = None, False
        if wait not in (_s.HANG_UP_NOTE, _s.CUT_OFF_NOTE, _s.DELETE_REQUEST_NOTE) and not no_calls:
            cfg = getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS
            settled = _s.call_plan(before, text, cfg, getattr(self, "notes", call_memory.EMPTY),
                                getattr(self, "order_reads", None))
            if drug is not None or press.quiet:
                settled = _s.nothing_to_ask(settled)
            self._plan = settled  # (roadmap D1: what the call's state is checked against, in shadow)
            ending = _s.call_ending(before, text, settled, getattr(self, "end_reads", {}).get((text, last)), meant)
            if ending.ok and ending.why in _s._CLOSES and wait in (None, _s.ANSWER_THEN_WAIT_NOTE, _s.KIT_HELP_NOTE):
                wait, qty = _s.GOODBYE_NOTE.format(why=_s._CLOSES[ending.why]), None
            else:
                if (wait is None and not ending.ok and settled.next is None and _s.only_agrees(text)
                        and (_s.asks_anything_else(last) or not last.rstrip().endswith(("?", "？")))
                        and any(m.get("role") == "assistant" and _s._SAID_NEXT_STEP.search(str(m.get("content") or ""))
                                for m in before)):
                    wait = _s.JUST_OK_NOTE
                # her next question is left out when this reply shouldn't ask one: an answer to theirs, a customer who
                # can't talk now or is annoyed, a line that may end the call
                ask = ((told is not None or not asked) and wait is None and not ending.ok
                       and (say_again is None or "?" in last or "？" in last)
                       and not _s.not_now(before, text, _s.later_lines(meant))
                       and _s.wants_now(before, text, meant) not in ("no", "no_calls")
                       and mood not in (_s.MOOD_NOTES["busy"], _s.MOOD_NOTES["irritated"])
                       and not press.again and not pressing.tired_of_questions(text) and open_q is None)
                if ask and told is None and say_again is None and _s.answer_kind(text) == "full":
                    needs = _s.THEIR_LINE_NOTE  # nothing in its words says so, but it may need an answer first
                known = call_memory.memory_note(settled, cfg, english, may_ask=ask, asked_anything_else=any(
                    m.get("role") == "assistant" and _s.asks_anything_else(str(m.get("content") or "")) for m in before))
        if drug is not None:
            known = _s.REFUSED_NOTE.format(drug=drug.english)
        if not misheard and not no_calls and drug is None and told is None and mood != _s.MOOD_NOTES["irritated"]:
            got = _s.all_of_it(text, before, getattr(self, "notes", call_memory.EMPTY),
                            getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS, english)
            if got and wait in (None, _s.ANSWER_THEN_WAIT_NOTE, _s.HAND_OVER_NOTE, _s.DEADLINE_NOTE):
                known = f"{known}\n\n{got}" if known else got
                if wait is not None:
                    understood_first = True
        place = None if misheard else _s.kit_place(text)
        where = _s.kit_place_note(*place) if place else None
        # (only when another note, full of Hindi examples, would otherwise come after the language note)
        last_words = _s.ENGLISH_LAST_NOTE if english and (cut or told or say_again or needs or wait or smell) else None
        # the last word is the strongest: with the language alone there, she asked a question after every answer
        if last_words and wait == _s.ANSWER_THEN_WAIT_NOTE:
            last_words += _s.ENGLISH_ANSWER_WAIT
        elif last_words and wait and "NOT contain a question mark" in wait:
            last_words += _s.ENGLISH_NO_QUESTION
        if understood_first:
            wait += _s.UNDERSTOOD_FIRST
        again = _s.pressed_note(press.again, press.rest) if press.answer else None
        if again:
            told = None  # ("मैंने सब बता दिया, rate बताओ, और zip लगेगी?": no sorry and no question, only the zip)
        pending = _s.PENDING_QUESTION_NOTE.format(question=open_q.text) if open_q is not None else None
        # SUPER S1-4 (OBJECTION_POLICY, off): the pushback the message reading found, with the team's own answer to it
        pushback = (_s.objection_note(self, text, english) if _s.settings.objection_policy and not no_calls and drug is None
                    and not misheard and wait not in (_s.HANG_UP_NOTE, _s.CUT_OFF_NOTE, _s.DELETE_REQUEST_NOTE) else None)
        return [n for n in (mood, no_calls, misheard, known, pending, company, qty, where, smell, language, cut, told,
                            say_again, needs, near, pushback, wait, explain, again, last_words) if n]

    # ------------------------------------------------------------------ the whole message, before she answers it
    def _worth_reading(self, text: str, upto: int) -> bool:
        return _s.settings.openai_ready and _s.read_first(self.history[:upto], text, self.cfg, self._newer_notes or self.notes,
                                                    self.order_reads)

    def _start_reading(self, text: str) -> None:
        """They just stopped talking: read their message while speech recognition is still finishing."""
        key = " ".join(_s.content_words(_s._turn_key(text)))
        reading = self._reading
        if reading is not None:
            if reading[:2] == (key, len(self.history)):
                return
            reading[2].cancel()
        self._reading = (key, len(self.history), asyncio.get_running_loop().create_task(
            line_reader.read(list(self.history), text, self.cfg, kind=_s.answer_kind)))

    async def _read_message(self, text: str, upto: int) -> call_memory.Memory | None:
        """What their message tells, read before she answers: the reading that has already started, when it is of the
        same words, else a new one. None: not worth it, a failure or no answer in time (the word patterns decide)."""
        reading, self._reading = self._reading, None
        if not self._worth_reading(text, upto):
            if reading is not None:
                reading[2].cancel()
            return None
        started, last = time.monotonic(), self._last_agent_text(upto)
        if reading is not None and reading[:2] == (" ".join(_s.content_words(_s._turn_key(text))), upto):
            task, early = reading[2], True
        else:
            if reading is not None:
                reading[2].cancel()
            task, early = asyncio.get_running_loop().create_task(
                line_reader.read(self.history[:upto], text, self.cfg, kind=_s.answer_kind)), False
        try:
            in_time = await self._in_time(task)
        except asyncio.CancelledError:
            task.cancel()  # her reply was cut off or taken back
            raise
        if not in_time:
            _s.log.info("message read on %s: not in time (%.2f s), it counts from her next reply on", self.uuid,
                     time.monotonic() - started)
            _s.spawn(self._keep_late_reading(task, text, last))
            return None
        got = task.result()
        _s.log.info("message read on %s, waited %.2f s%s: %s, products %d, wants %s", self.uuid, time.monotonic() - started,
                 " (started early)" if early else "", sorted(got.topics) if got else None, len(got.items) if got else 0,
                 (got.wants or "talk") if got else None)
        if got is not None and got.wants:
            self.meant[(text, last)] = got.wants
        return got

    async def _in_time(self, reading: asyncio.Task) -> bool:
        """Wait for a reading: READ_MAX_SEC at most, and READ_GRACE_SEC once the reply written meanwhile has begun."""
        start, begun = time.monotonic(), 0.0
        while not reading.done():
            await asyncio.wait({reading}, timeout=0.05)
            now = time.monotonic()
            if not begun and self._prefetch is not None and self._prefetch.tokens:
                begun = now
            if now - start >= _s.READ_MAX_SEC or (begun and now - begun >= _s.READ_GRACE_SEC):
                break
        return reading.done()

    async def _keep_late_reading(self, reading: asyncio.Task, text: str, last: str) -> None:
        got = await reading
        if got is None or self.ending:
            return
        _s.log.info("late reading on %s: %s, products %d, wants %s", self.uuid, sorted(got.topics), len(got.items),
                 got.wants or "talk")
        if got.wants:
            self.meant[(text, last)] = got.wants
        self._newer_notes = call_memory.merge(self._newer_notes or self.notes, got)

    async def _check_order(self, text: str, upto: int) -> None:
        """Read this line a second time when a number in it can decide what she may say (about 1 line in 40): which of the
        numbers the code found is their order, and which type they want (order_reader). What the two readings say
        together is kept for the rest of the call. Nothing to check, a failure or no answer in time: the patterns decide."""
        last = self._last_agent_text(upto)
        if (text, last) in self.order_reads or not _s.worth_checking(text) or not _s.settings.openai_ready:
            return
        numbers = list(_s.numbers_said(text))
        started = time.monotonic()
        answer = await order_reader.ask(self.history[:upto], text, numbers)
        if answer is None:
            return
        read = _s.combine(text, last, answer.number, answer.type)
        self.order_reads[(text, last)] = read
        _s.log.info("order check on %s in %.2f s: pieces %s, unclear %s, type %s", self.uuid, time.monotonic() - started,
                 tuple(read.pieces) if read.pieces else None, tuple(read.unclear) if read.unclear else None, answer.type)

    async def _check_refusal(self, text: str, upto: int) -> None:
        """A line that may turn the whole thing down, in words the patterns aren't sure about (endings.maybe_no, about 1
        real line in 1,000) or as line_reader read it, is read once by the AI before she answers: yes gets her goodbye,
        anything else goes on."""
        key = (text, self._last_agent_text(upto))
        if (key not in self.end_reads and _s.settings.openai_ready
                and (_s.maybe_no(text) or self.meant.get(key) in ("no", "no_calls"))):
            self.end_reads[key] = await end_reader.ask(self.history[:upto], text)
            _s.log.info("session %s: refusal check: %s", self.uuid, self.end_reads[key])

    async def _check_asks(self, text: str, upto: int) -> None:
        """Read the lines that may ask for the rate, a date or a number in words the patterns don't know, only when they
        can make this the third ask (about once in twelve real calls)."""
        lines = pressing.to_read(self.history[:upto], text, self.ask_reads) if _s.settings.openai_ready else []
        if not lines:
            return
        started = time.monotonic()
        found = await ask_reader.ask(self.history[:upto], text, lines)
        _s.log.info("session %s: %d lines read for what they ask, in %.2f s: %s", self.uuid, len(lines),
                 time.monotonic() - started, None if found is None else [sorted(x) for x in found.values()])
        self.ask_reads |= found or {}

    def _last_agent_text(self, upto: int | None = None) -> str:
        """What the agent said last, before history[upto] (default: the whole history)."""
        for m in reversed(self.history[:upto]):
            if m.get("role") == "assistant":
                return str(m.get("content") or "")
        return ""

    def _drop_prefetch(self, why: str = "") -> None:
        pf, self._prefetch = self._prefetch, None
        if pf is not None:
            pf.cancel()
        reading, self._reading = self._reading, None
        if reading is not None:
            reading[2].cancel()

    def _claim_prefetch(self, user_text: str, history_len: int, notes: list[str]) -> _Prefetch | None:
        """The early reply, if it was written for this turn: the same words (or the same content words: the final
        transcript often only adds a "हाँ", repeats a word or spells "okay" / "5" where the partial had "ओके" /
        "पांच"), the same conversation and the same notes. The outcome goes on the turn's timing line."""
        pf, self._prefetch = self._prefetch, None
        skip, self._prefetch_skip = self._prefetch_skip, ""
        if pf is None:
            self._turn_early = f"none ({skip or 'not started'})"
            return None
        final = _s._turn_key(user_text)
        same = (pf.key == final or _s.content_words(pf.key) == _s.content_words(final)
                or (_s.settings.early_reply_v2 and early_reply.same_words(pf.key, user_text)))  # B2: in either script
        if not same:  # logged to tune matching later (local log only)
            self._turn_early = "words differ"
            _s.log.info("early reply not used on %s: final words differ (%r vs %r)", self.uuid, pf.key, final)
        elif pf.history_len != history_len:
            self._turn_early = "conversation moved on"
        elif pf.notes != tuple(notes):
            self._turn_early = "notes differ"
            _s.log.info("early reply not used on %s: notes differ (early %s / final %s)", self.uuid,
                     [n[:40] for n in pf.notes if n not in notes], [n[:40] for n in notes if n not in pf.notes])
        elif pf.error is not None:
            self._turn_early = "failed"
        elif pf.ahead:
            self._turn_early = "written during the check"
            return pf
        else:
            self.prefetch_used += 1
            self._turn_early = "used"
            _s.log.info("early reply used on %s (started %.0f ms before the final transcript)", self.uuid,
                     (time.monotonic() - pf.started) * 1000)
            return pf
        pf.cancel()
        return None

    def _shadow_read(self, text: str, upto: int) -> None:
        """Roadmap C (switch MESSAGE_READING): one AI reading of this message, in the background, beside the word rules.
        The checked reading and where it differs from the rules are kept with the message (call_state.Owner.readings);
        the question ledger takes its questions from it. Never waited for, so nothing she says changes."""
        hearing_only = (not _s.settings.message_reading and _s.settings.reading_cant_hear
                        and not any(getattr(_s.settings, _s.READING_SWITCHES[k]) for k in ("asks", "told", "no_calls")))
        if not (_s.settings.message_reading or _s.reading_switched_on() or _s.settings.objection_policy):
            return
        hearing_only = hearing_only and not _s.settings.objection_policy  # (S1-4 reads every message)
        if hearing_only and not message_reading.may_be_about_hearing(text):
            return  # roadmap B3 alone: the broad pre-check keeps the cost to lines that may be about hearing
        line = _s.answering_line(self)
        if line is None:
            return
        before = list(self.history[:upto])
        to_line = call_state_mod._history_lines(self)  # the customer's earlier messages, by their message id
        numbers = [to_line.get(k, k) for k in range(1, sum(m.get("role") == "user" for m in before) + 1)]
        cfg = self.cfg
        notes = self._newer_notes or self.notes  # what the whole call settled so far (phase 3: read the line against it)
        known = [f"{k}: {v.value}" for k, v in (getattr(notes, "topics", None) or {}).items()
                 if getattr(v, "status", "") == "told" and getattr(v, "value", "") and k not in call_memory.NEVER_SHOWN]

        async def run() -> None:
            got = await message_reading.read(before, text, cfg, earlier=numbers, known=known)
            entry: dict[str, Any] = {"text": text, "reading": got.to_dict() if got is not None else None}
            with contextlib.suppress(Exception):
                rules = message_reading.rules_view(before, text)
                entry["rules"] = rules
                if got is not None:
                    entry["differs"] = message_reading.compare(got, rules)
                # phase 3: what a policy weighing both would do (shadow only: nothing reads it during the call)
                entry["would"] = message_reading.arbiter(rules, got.to_dict() if got is not None else None)
            self.owned.readings[line] = entry

        task = asyncio.create_task(run())
        self._reading_tasks.add(task)
        task.add_done_callback(self._reading_tasks.discard)
        self._reading_now = (text, task, time.monotonic())

    async def _wait_for_reading(self, text: str) -> None:
        """Roadmap C cut-over: with a decision switch on, her reply waits for this message's reading, at most
        READING_DECIDES_SEC from when it started (then the word rules decide). How long it waited is kept."""
        now = getattr(self, "_reading_now", None)
        if not (_s.reading_switched_on() or _s.settings.objection_policy) or now is None or now[0] != text:
            return
        _, task, started = now
        left = _s.READING_DECIDES_SEC - (time.monotonic() - started)
        if not task.done() and left > 0:
            await asyncio.wait({task}, timeout=left)
        entry = next((e for e in self.owned.readings.values() if e.get("text") == text), None)
        if entry is not None:
            entry["waited_ms"] = int((time.monotonic() - started) * 1000)

    def _shadow_state(self) -> None:
        """Roadmap D1: the call's typed state, rebuilt and compared with the plan the call used. Shadow only: nothing
        reads it to decide anything, and a failure here never touches the call."""
        if not _s.settings.call_state_v1:
            return
        try:
            self.call_state = call_state_mod.project(self)
            diff = call_state_mod.difference(self.call_state)
            if diff is not None:
                self.state_differences.append({"turn": self.call_state.turn, **diff})
        except Exception:  # noqa: BLE001
            _s.log.exception("session %s: the call state was not built", self.uuid)

    # ------------------------------------------------------------------ respond
    async def _respond(self, user_text: str) -> None:
        lines = self._reply_lines  # (roadmap B1: taken now; a newer reply gets its own list)
        prev = self._cancelled_reply
        if prev is not None and not prev.done():
            # let the interrupted reply save its (cut) text first, so the history stays in order
            await asyncio.wait({prev}, timeout=1.0)
        self._cancelled_reply = None
        self._turn_seq += 1
        turn = self._turn_seq
        self._active_turn = turn
        if lines is self._reply_lines:
            self._reply_turn = turn  # its first audio settles its lines (_agent_audio)
        if self._retry_next:  # the second try after a false start: if this one is cut too, their word stands
            self._retry_next = False
            self._retry_turn = turn
        # answering a turn counts it (English turns in a row, short answers in a row): a false start puts these
        # back, so the same words answered twice are counted once
        self._turn_counts = (turn, self._english_streak, self._short_answers)
        self._agent_turn_text = ""
        self._agent_turn_started = False
        self._agent_turn_db_id = None
        self._turn_first_audio = 0.0
        self._filler_played = False
        self._filler_end = 0.0
        self._filler_acks = False
        self._ack_played = False
        self._turn_started_at = time.monotonic()
        self._turn_first_word = (0.0, "")
        self._turn_checks_at = 0.0  # phase 4: when the AI checks of their line were done (the reply could be asked)
        self._turn_asked_at = 0.0   # ... and when the request that gave the first words was sent
        self._turn_sent_at = 0.0
        self._turn_filler_at = 0.0
        heard_after = (self._turn_voice_end, self._turn_user_end, self._turn_final_at)  # for the timing line
        self._turn_early = ""
        finishes_cut = self._cut_answer is not None  # this reply's notes ask it to finish a cut-off answer
        self._await_reaction = False
        history_len = len(self.history)
        self.history.append({"role": "user", "content": user_text})
        self._reply_user_text = user_text
        self.turns += 1
        await self._set_state("thinking")

        natural = bool(self.cfg.get("natural_variation", True))
        breath_due = False  # a sentence just ended: a short, slightly different breath before the next one

        async def on_audio(pcm: bytes) -> None:
            nonlocal breath_due
            if breath_due:
                breath_due = False
                # only when the sentences are queued back to back (otherwise there is a pause already)
                if self.play_until - time.monotonic() > 0.02 and turn == self._active_turn:
                    gap = int(self.t.out_rate * random.uniform(0.06, 0.18)) * 2
                    await self._agent_audio(b"\x00" * gap, turn, count_first=False)
            await self._agent_audio(pcm, turn)

        ends: list[float] = []  # when each sentence's audio ends on the playback clock (what was heard, if cut off)

        async def on_sentence_end(done: int) -> None:
            nonlocal breath_due
            breath_due = natural
            ends.append(self.play_until)

        # the language note: for the whole rest of the call once they asked for English (or kept speaking it),
        # else for an English turn only (the Hindi greeting otherwise pulls the reply into Hinglish)
        language_note = self._update_language(user_text)
        mood_note = self._update_mood(user_text)
        if not self.no_calls and _s.asked_no_calls(user_text):
            self._flag("no_calls", True, "words")
            _s.log.info("session %s: customer asked not to be called", self.uuid)
        if not self.deletion_request and _s.asks_to_delete(user_text):
            self._flag("deletion", True, "words")
            _s.log.info("session %s: customer asked us to delete their recording / number", self.uuid)
        self._shadow_read(user_text, history_len)  # roadmap C (switch MESSAGE_READING; off: nothing)
        no_calls_note = _s.NO_CALLS_NOTE if self.no_calls else None
        prefetch: _Prefetch | None = None
        if not self._slow_voice and _s.asks_to_slow_down(user_text):
            self._slow_voice = True  # this reply already slower: the ready socket was set up at the old pace
            _s.log.info("session %s: asked to speak slower: slower voice for the rest of the call", self.uuid)
            self._refresh_spare_tts()
        tts, connect_task = self._take_tts(on_audio)
        tts.on_sentence_end = on_sentence_end
        filler_task: asyncio.Task | None = None
        end_call = False
        close_call = False  # a failure no repeat can fix: the ready-made ERROR_LINE and the end
        ai_used = False     # this reply's words came from the AI (a code-written line needs no AI)
        spoken: list[str] = []
        use_rest = False
        try:
            # (everything that can fail is in here: the customer then hears the apology)
            drug = _s.drug_refused(self.history[:history_len], user_text, self.cfg, self._newer_notes or self.notes)
            # our own line is the whole reply: nothing has to be read or waited for
            own_line = drug is None and _s.pressed(self.history[:history_len], user_text, self._newer_notes or self.notes,
                                                no_calls=self.no_calls, reads=self.ask_reads).alone
            # a joke, food or money asked of her: our own line too (off_topic.py, call 117)
            off_topic = drug is None and _s.asks_off_topic(user_text) is not None
            own_line = own_line or off_topic
            # fillers match the reply's language: none in front of a one-off English reply (the clips are Hindi),
            # English ones ("Hmm", "Right") once the call is in English
            if (self.cfg.get("fillers_enabled", True) and (language_note is None or self.english) and not own_line
                    and not _s.ends_the_conversation(user_text, self._last_agent_text(history_len))):
                filler_task = asyncio.create_task(self._maybe_filler(turn, user_text))
            # while the line is read the filler can play, and a barge-in cleans up as usual
            told = None
            if drug is None and not own_line:
                self._write_ahead(user_text, history_len, mood_note, no_calls_note, language_note)
                told, *_ = await asyncio.gather(self._read_message(user_text, history_len),
                                                self._check_order(user_text, history_len),
                                                self._check_asks(user_text, history_len))
            if not own_line:
                await self._check_refusal(user_text, history_len)
                key = (user_text, self._last_agent_text(history_len))
                if self.meant.get(key) == "no_calls" and self.end_reads.get(key) and not self.no_calls:
                    self._flag("no_calls", True, "ai_reading")
                    no_calls_note = _s.NO_CALLS_NOTE
                    _s.log.info("session %s: customer asked not to be called (as the AI read it)", self.uuid)
            await self._wait_for_reading(user_text)  # roadmap C (a decision switch on; else nothing)
            if (not own_line and not self.no_calls and self.meant.get(key) == "no_calls"
                    and _s.reading_decides(self, user_text, "no_calls", False)):
                self._flag("no_calls", True, "two_readings")  # roadmap C: the reading AND line_reader say so
                no_calls_note = _s.NO_CALLS_NOTE
                _s.log.info("session %s: customer asked not to be called (two readings agree)", self.uuid)
            if self._prefetch is None:  # (one that was started early keeps the notes it was written with)
                self._use_newer_notes()
            self._message_read = told is not None
            if told is not None:
                self.notes = call_memory.merge(self.notes, told)
                if self._newer_notes is not None:  # (they came during the checks: her next reply uses them)
                    self._newer_notes = call_memory.merge(self._newer_notes, told)
            self._turn_checks_at = time.monotonic()
            notes = self._turn_notes(user_text, mood_note, no_calls_note, language_note, history_len)
            rules = self._reply_rules(user_text, history_len, notes, language_note)
            ours = _s.refusal_reply(self.history[:history_len], user_text, rules.drug, rules.ending, rules.english)
            if ours:
                _s.log.info("session %s: our own answer, we refuse packaging for %s", self.uuid, rules.drug.english)
            elif off_topic:
                ours = _s.off_topic_reply(self.history[:history_len], user_text, rules.english,
                                          str(self.cfg.get("company_name") or ""))
                _s.log.info("session %s: our own answer to a line that isn't about packaging", self.uuid)
                self._drop_prefetch("off topic")
            if rules.english and not self.english:
                tts.text_cfg = _s.english_text_cfg(tts.cfg)
            if rules.press.alone:  # (also when _check_asks has just found the third ask)
                self._drop_prefetch("kept asking")
            prefetch = self._claim_prefetch(user_text, history_len, notes)  # started when they stopped talking
            messages = self._messages(self.history, notes)
            chunker = _s.SentenceChunker()
            flat = _s.ListFlattener()  # a list the model wrote anyway is said (and kept) as one short sentence
            first = True
            raw = ""
            ack = self._ack_key(user_text, rules)

            def her_first_words(part: str) -> str:
                """Without a filler that was just played, or the "अच्छा" that is about to be."""
                nonlocal ack
                if part and ack is not None and not _s.ack_fits(part, rules.first):
                    ack = None
                if self._filler_played:
                    part = self._strip_leading_filler(part)
                return _s._OWN_ACK.sub("", unicodedata.normalize("NFC", part)) if ack is not None else part

            async def send(part: str) -> bool:
                nonlocal ack
                if ack is not None:
                    key, ack = ack, None
                    await self._play_ack(key, turn)
                return await self._send_tts(tts, connect_task, part, use_rest, turn)

            async def reply_text() -> AsyncIterator[tuple[str, str]]:
                nonlocal ai_used
                if ours:
                    yield ours, flat.feed(ours)
                elif not rules.press.alone:
                    async for token in self._ai_reply(messages, turn, prefetch):
                        ai_used = True
                        yield token, flat.feed(token)
                yield "", flat.flush()

            async for tok, speech in reply_text():
                raw += tok
                for sentence in (chunker.feed(speech) if speech else ()):
                    sentence, ended = _s.strip_end_token(sentence)
                    end_call |= ended
                    sentence = _s.one_script(sentence)
                    sentence = self._no_long_numbers(sentence)
                    sentence = self._real_kit_price(sentence, user_text, spoken)
                    sentence = self._guard(sentence, spoken, turn, notes)
                    sentence = self._no_repeat_pitch(sentence, user_text, spoken, history_len)
                    sentence = _s.no_wow(sentence)
                    if rules.ending.unsure and _s.is_goodbye(sentence, first_reply=rules.first):
                        await self._second_opinion(rules, user_text, history_len)
                    sentence = self._last_check(sentence, spoken, rules, turn)
                    if first:
                        sentence = her_first_words(sentence)
                    first = False if sentence else first
                    for part in self._her_questions(sentence, spoken, history_len):
                        spoken.append(part)
                        use_rest = await send(part)
            tail, ended = _s.strip_end_token(chunker.flush())
            end_call |= ended or _s.strip_end_token(raw)[1]
            tail = _s.one_script(tail)
            tail = self._no_long_numbers(tail)
            tail = self._real_kit_price(tail, user_text, spoken)
            tail = self._guard(tail, spoken, turn, notes)
            tail = self._no_repeat_pitch(tail, user_text, spoken, history_len)
            tail = _s.no_wow(tail)
            if rules.ending.unsure and (end_call or _s.is_goodbye(tail, first_reply=rules.first)):
                await self._second_opinion(rules, user_text, history_len)
            tail = self._last_check(tail, spoken, rules, turn)
            if tail:
                if first:
                    tail = her_first_words(tail)
                for part in self._her_questions(tail, spoken, history_len):
                    spoken.append(part)
                    use_rest = await send(part)
            line = rules.our_line(spoken)
            if line:
                step = rules.press.step
                _s.log.info("session %s: they keep asking for %s: %s", self.uuid, ", ".join(sorted(rules.press.again)), step)
                self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": "kept_asking", "said": step, "spoken": line})
                end_call = end_call or step == "goodbye"
                for part in _s._her_sentences(line):
                    spoken.append(part)
                    use_rest = await send(part)
            else:
                line = rules.carry_on(spoken, raw)
                if line:
                    spoken.append(line)
                    use_rest = await send(line)
            if end_call and not rules.may_hang_up(spoken):
                _s.log.info("session %s: call kept going (%s)", self.uuid, rules.ending.why)
                self.kept_going += 1
                end_call = False
            if not use_rest and connect_task.done() and not connect_task.exception():
                await tts.finish()
            # Socket died or stayed silent: replay exactly the sentences whose audio never arrived.
            missing = tts.unfinished_sentences if (tts.error or not tts.audio_bytes) else []
            if missing and turn == self._active_turn:
                _s.log.warning("TTS stream failed on %s (%s); REST voice for %d sentence(s)",
                            self.uuid, tts.error or "no audio", len(missing))
                for s in missing:
                    await self._play_rest(s, turn)
            if spoken:
                self.replies_ok += 1
                self._failures_in_a_row = 0
                if ai_used and preflight.ai_down_reason() is not None:
                    preflight.ai_ok(f"a reply worked on call {self.uuid}")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            # which provider failed comes from where it failed (_ai_reply, _play_rest), never from the error's words:
            # an OpenAI quota error used to be read as the voice out of credit (audit N-8)
            failure = e.failure if isinstance(e, _s.ProviderFailure) else _s.classify(e, "internal")
            self.failure = failure
            self._failures_in_a_row += 1
            _s.log.exception("respond failed on %s: %s", self.uuid, failure.message)
            if failure.provider == "openai" and failure.stops_the_provider:
                preflight.ai_down(failure.message)  # no phone call is dialed until a person checks again
            await self.t.send_event({"type": "error", "detail": failure.message})
            if failure.stops_the_provider or self._failures_in_a_row >= _s.MAX_FAILED_REPLIES:
                # nothing she says can work now (no credit, a rejected key), or it failed twice in a row: the
                # ready-made "line problem, our team will call you back" line (made at the start of the call) and the
                # end, instead of going half-silent or asking them to repeat again
                close_call = True
            elif not spoken:
                fallback = _s.ENGLISH_LINES["cut"] if self.english else _s.CUT_LINE
                spoken.append(fallback)
                with contextlib.suppress(Exception):
                    await self._play_rest(fallback, turn)
            elif _s.settings.reply_repair:  # part of the reply was said, then it failed: no sentence left hanging
                repair = _s.REPAIR_LINE_EN if self.english else _s.REPAIR_LINE
                spoken.append(repair)
                with contextlib.suppress(Exception):
                    await self._play_rest(repair, turn)
        finally:
            if filler_task:
                filler_task.cancel()
            if prefetch is not None:
                prefetch.cancel()  # cut off mid-reply: stop paying for tokens nobody hears
            if self._reply_user_text == user_text:
                self._reply_user_text = ""  # written and sent: no longer something to take back
            self._last_reply_had_filler = self._filler_played
            self._last_reply_had_ack = self._ack_played
            if not connect_task.done():
                connect_task.cancel()
            await tts.close()
            text = " ".join(spoken).strip()
            cut = turn != self._active_turn  # barge-in happened while generating
            if self._turn_first_audio and finishes_cut and not cut:
                self._cut_answer = None  # they heard the reply that finishes it (or answers what they asked instead)
            if text and (not cut or self._turn_first_audio):
                self._agent_turn_text = text
                said = text
                if cut:  # the conversation keeps what they heard, and the next reply finishes the rest
                    said = self._note_cut(spoken, ends, self._turn_heard_from, self._interrupted_at, user_text)
                elif self._turn_first_audio:  # playing now: a cut during playback is noted by interrupt()
                    self._playing = {"turn": turn, "sentences": list(spoken), "ends": ends, "user": user_text,
                                     "start": self._turn_heard_from, "said": text}
                self._last_reply = {"turn": turn, "user": user_text, "text": said, "lines": list(lines)}
                if said:
                    self.history.append({"role": "assistant", "content": said})
                self.agent_words += len(text.split())
                latency = int((self._turn_first_audio - self._turn_user_end) * 1000) if self._turn_first_audio else None
                heard = self._heard_wait(*heard_after)  # (cut-off replies too: they waited that long all the same)
                if latency is not None and not cut:
                    self.latencies.append(latency)
                    self._log_turn_timing(turn, *heard_after)
                if heard is not None:
                    self.heard_waits.append(heard)
                if len(self.speech_trace) < _s.MAX_TRACE_KEPT:  # roadmap B1: where the time before this reply went
                    voice_end, speech_end, final_at = heard_after
                    self.speech_trace.append({
                        "turn": turn, "lines": list(lines), "cut": cut, "early": self._turn_early or None,
                        "voice_end_ms": self._ms(voice_end), "speech_end_ms": self._ms(speech_end),
                        "final_ms": self._ms(final_at), "start_ms": self._ms(self._turn_started_at),
                        "first_word_ms": self._ms(self._turn_first_word[0]),
                        "checks_ms": self._ms(getattr(self, "_turn_checks_at", 0.0)),
                        "asked_ms": self._ms(getattr(self, "_turn_asked_at", 0.0)),
                        "first_word_from": self._turn_first_word[1] or None, "filler_ms": self._ms(self._turn_filler_at),
                        "sent_ms": self._ms(self._turn_sent_at), "first_audio_ms": self._ms(self._turn_first_audio),
                        "heard_from_ms": self._ms(self._turn_heard_from), "heard_ms": heard, "latency_ms": latency,
                        "said": (said or "")[:_s.MAX_SAID_KEPT]})  # (roadmap E: what she said, for the question ledger)
                db_id = await repo.run_db(
                    lambda: repo.add_turn(self.call_id, "agent", text, self.offset_ms(), interrupted=cut,
                                          latency_ms=latency, heard_ms=heard, line_n=lines[-1] if lines else None)
                )
                # an interrupted turn is fully recorded here; interrupt() must not mark it again
                self._agent_turn_db_id = None if cut else db_id
                await self._emit_transcript("agent", text, True, interrupted=cut)
                self._keep_notes(user_text, history_len)
                self.cut_answer = text if cut else None
                self._shadow_state()  # roadmap D1

        if close_call and not self.ending:
            _s.log.error("%s on %s: ending the call politely", self.failure.message if self.failure else "failure",
                      self.uuid)
            _s.spawn(self._speak_clip_and_end("error", "error"))  # its own task: this reply is finished
            return
        if turn != self._active_turn or self.ending:
            return
        await self._wait_playback(turn)
        if self._playing is not None and self._playing["turn"] == turn:
            self._playing = None  # heard to the end
        if turn == self._active_turn and not self.ending:
            said = self._agent_turn_text
            self._await_reaction = bool(said) and not end_call and "?" not in said and "？" not in said
            await self._after_agent_turn(end_call=end_call)

    async def _ai_reply(self, messages: list[dict], turn: int,
                        prefetch: _Prefetch | None = None) -> AsyncIterator[str]:
        """The AI's reply tokens (_reply_tokens). Anything that goes wrong in them is the AI provider's failure, and is
        raised tagged with it: the provider is known from where the failure happened, never guessed from its words."""
        try:
            async for tok in self._reply_tokens(messages, turn, prefetch):
                yield tok
        except asyncio.CancelledError:
            raise
        except _s.ProviderFailure:
            raise
        except Exception as e:  # noqa: BLE001
            raise _s.ProviderFailure(_s.classify(e, "openai")) from e

    async def _reply_tokens(self, messages: list[dict], turn: int,
                            prefetch: _Prefetch | None = None) -> AsyncIterator[str]:
        """LLM tokens with a first-word deadline: a slow OpenAI must not leave the line dead.

        The reply started early (prefetch), if any, is the first candidate, else a fresh request. A candidate with
        no word HEDGE_SEC after it started gets a second, identical request racing it, and whichever writes first is
        used; the other is stopped. One that fails or ends empty is dropped (with none left, a fresh request starts;
        at most two fresh requests per reply). With still no word at FIRST_TOKEN_SEC[0] a filler keeps the line
        alive, and FIRST_TOKEN_SEC[1] after that the caller's error path apologises.
        """
        loop = asyncio.get_running_loop()
        start = time.monotonic()
        filler_at, give_up_at = start + _s.FIRST_TOKEN_SEC[0], start + _s.FIRST_TOKEN_SEC[0] + _s.FIRST_TOKEN_SEC[1]
        hedge_sec = min(_s.HEDGE_SEC, _s.FIRST_TOKEN_SEC[0])
        racing: list[tuple[_Prefetch, str]] = []
        requests = 0
        error: BaseException | None = None
        winner: tuple[_Prefetch, str] | None = None

        def ask() -> None:
            nonlocal requests
            requests += 1
            req = _s._Prefetch("", len(self.history), ())
            req.task = loop.create_task(req.run(messages, self.cache_key))
            racing.append((req, f"request {requests}"))

        if prefetch is not None:
            racing.append((prefetch, "early reply"))
        else:
            ask()
        try:
            while winner is None:
                for cand, label in list(racing):
                    if cand.tokens:
                        winner = (cand, label)
                        break
                    if cand.finished:  # failed, or wrote nothing
                        racing.remove((cand, label))
                        error = cand.error or error
                        if cand.error is None and label != "early reply":
                            winner = (cand, label)  # the model wrote nothing: an empty reply, as before
                            break
                        _s.log.info("%s unusable on %s (%s)", label, self.uuid,
                                 type(cand.error).__name__ if cand.error else "empty")
                if winner is not None:
                    break
                now = time.monotonic()
                if now >= give_up_at:
                    _s.log.warning("LLM gave no first word in %.1f s on %s", now - start, self.uuid)
                    raise error or asyncio.TimeoutError("the AI model gave no first word")
                if not racing:
                    if requests >= 2:
                        raise error or RuntimeError("the AI model gave no reply")
                    ask()
                    continue
                oldest = min(cand.started for cand, _ in racing)
                if len(racing) == 1 and requests < 2 and now - oldest >= hedge_sec:
                    _s.log.warning("LLM first word > %.1f s on %s: a second request races the first", hedge_sec, self.uuid)
                    ask()
                    continue
                wake = [give_up_at]
                if len(racing) == 1 and requests < 2:
                    wake.append(oldest + hedge_sec)
                if not self._filler_played and now < filler_at:
                    wake.append(filler_at)
                waiters = [loop.create_task(cand._changed.wait()) for cand, _ in racing]
                try:
                    await asyncio.wait(waiters, timeout=max(0.0, min(wake) - now), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for w in waiters:
                        w.cancel()
                if (not self._filler_played and time.monotonic() >= filler_at and not self._turn_first_audio
                        and turn == self._active_turn and not any(cand.tokens for cand, _ in racing)):
                    user_text = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
                    clip = self._pick_filler(user_text)
                    if clip:
                        self._filler_played = True
                        self._turn_filler_at = max(time.monotonic(), self.play_until)
                        await self._agent_audio(clip, turn, count_first=False)
        finally:
            for cand, _ in racing:
                if winner is None or cand is not winner[0]:
                    cand.cancel()  # lost the race (or the reply was cut off): nobody pays for words never said
        cand, label = winner
        self._turn_first_word = (time.monotonic(), label)
        self._turn_asked_at = cand.started
        try:
            async for tok in cand.stream():
                yield tok
        finally:
            cand.cancel()  # cut off mid-reply: stop paying for tokens nobody hears

    def _her_questions(self, sentence: str, spoken: list[str], upto: int) -> list[str]:
        """How a checked sentence is said, piece by piece. One of the team's questions, asked for the first time in the
        call, is said in the team's own words, and "anything else?" in one of our lines: those have a calm take
        (steady_voice), while a question made on the spot often jumps several semitones. The rest stays as it is."""
        if not sentence or not self.steady or self.english or self._slow_voice:
            return [sentence] if sentence else []
        before = self.history[:upto]
        found = call_memory.team_question(sentence, self.cfg)
        if found is not None:
            start, topic, question = found
            if question in self.steady and not call_memory.has_asked(before, topic):
                return [question] if spoken or not start else [f"{start.rstrip(' ,।.!')}।", question]
        elif _s.asks_anything_else(sentence) and _s.spoke_hindi(sentence) and len(_s._norm_words(sentence)) <= _s.ANYTHING_ELSE_WORDS:
            said = {str(m.get("content") or "") for m in before if m.get("role") == "assistant"}
            for line in _s.CHECK_IN_LINES["hindi"]:
                if line in self.steady and not any(line in x for x in said):
                    return [line]
        return [sentence]

    def _no_long_numbers(self, sentence: str) -> str:
        """Safety net behind the prompt rule: a phone number or other long digit string is never spoken or
        saved as said ("आपका WhatsApp नंबर +9198750 03040 है" -> "आपका WhatsApp नंबर यही है")."""
        if not sentence or not _s.LONG_DIGITS.search(sentence):
            return sentence
        return re.sub(r"[ 	]{2,}", " ", _s.LONG_DIGITS.sub("this same one" if self.english else "यही", sentence)).strip()

    def _real_kit_price(self, sentence: str, user_text: str, spoken: list[str]) -> str:
        """Safety net behind the knowledge base: a rupee amount said about the sample kit is always its real
        shipping charge ("एक सौ उनसठ रुपये" -> "₹199", spoken "one ninety nine रुपये"), on the call and in the
        transcript alike."""
        context = f"{user_text} {spoken[-1] if spoken else ''}"
        return _s.fix_shipping_amount(sentence, _s.kit_shipping_amount(_s.sample_kit_text(self.cfg)), context)

    def _guard(self, sentence: str, spoken: list[str], turn: int, notes: list[str] | None = None) -> str:
        """The last safety net before her voice (reply_guard.py): no rupee amount but the sample kit's charge, no discount,
        no order claimed as confirmed, no number said as a price, size or time that comes from nowhere (notes: the code's
        notes for this turn, whose numbers she may say). A caught sentence becomes a true line (dropped if this reply
        already said it), is logged, and is kept in the call's metrics for the call-review agent."""
        if not sentence:
            return sentence
        theirs = [str(m.get("content") or "") for m in self.history if m.get("role") == "user"]
        safe, kind = _s.guard_sentence(sentence, kit_amount=_s.kit_shipping_amount(_s.sample_kit_text(self.cfg)),
                                    english=self.english, theirs=" ".join(theirs),
                                    begun=bool(spoken) and not _s._ends_a_sentence(spoken[-1]),
                                    smell_asked=bool(theirs) and _s.about_smell(theirs[-1]),
                                    allowed=self._allowed_numbers(notes, spoken))
        if kind is None:
            return sentence
        _s.log.warning("session %s: reply guard (%s) replaced %r", self.uuid, kind, sentence[:160])
        self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": kind, "said": sentence[:200], "spoken": safe})
        return "" if safe in spoken else safe

    def _allowed_numbers(self, notes: list[str] | None, spoken: list[str]) -> AllowedNumbers | None:
        """Audit N-3 (Settings: guard_numbers_traceable): the numbers she may say as a price, size, percentage, weight or
        time span (reply_guard.AllowedNumbers): the customer's words on this call, and her facts for this call
        (knowledge.facts_text), the code's notes for this turn and her own words so far (which passed this check when
        she said them). None: the check is off."""
        if not self.cfg.get("guard_numbers_traceable", True):
            return None
        if self._facts_numbers is None:
            self._facts_numbers = _s.allowed_numbers(ours=_s.facts_text(self.cfg))
        theirs = [str(m.get("content") or "") for m in self.history if m.get("role") == "user"]
        hers = [str(m.get("content") or "") for m in self.history if m.get("role") == "assistant"]
        return self._facts_numbers | _s.allowed_numbers(theirs="\n".join(theirs), ours="\n".join([*hers, *(notes or []),
                                                                                                *spoken]))

    def _reply_rules(self, user_text: str, upto: int, notes: list[str], language: str | None) -> _ReplyRules:
        """The rules the last check holds this reply to, all from the customer's words and what is settled."""
        before = self.history[:upto]
        last = self._last_agent_text(upto)
        plan = _s.call_plan(before, user_text, self.cfg, self.notes, self.order_reads)
        ending = _s.call_ending(before, user_text, plan, self.end_reads.get((user_text, last)), self.meant)
        told = _s.reading_decides(self, user_text, "told", _s.told_already(before, user_text, self.meant))  # (roadmap C)
        asks = (_s.reading_decides(self, user_text, "asks", _s.asks_for_info(user_text)) and not told
                and not pressing.asks_what_we_need(user_text))
        # (said no, as the AI read it: when the second check doesn't agree that they want to go, she only answers)
        declined = not asks and _s.wants_now(before, user_text, self.meant) in ("no", "no_calls")
        later = declined or (not asks and _s.not_now(before, user_text, _s.later_lines(self.meant)))
        drug = _s.drug_refused(before, user_text, self.cfg, self.notes)
        press = _s.Pressed() if drug is not None else _s.pressed(before, user_text, self.notes, no_calls=self.no_calls,
                                                           reads=self.ask_reads, meant=self.meant)
        if later or drug is not None or press.quiet:
            # later: only when to call back may be asked (a busy customer got one of her questions after every "ठीक है")
            plan = _s.nothing_to_ask(plan)
            if drug is not None:  # only which other product it is
                plan.settled.pop("product")
            if drug is not None or press.quiet:
                ending = _s.call_ending(before, user_text, plan, self.end_reads.get((user_text, last)), self.meant)
        may_ask = not (asks or later or self.mood in ("busy", "irritated") or pressing.tired_of_questions(user_text)
                       or any("NOT contain a question mark" in n for n in notes))
        rules = _s._ReplyRules(
            self.cfg, plan, ending, text=user_text, may_ask=may_ask,
            english=language in (_s.ENGLISH_AUTO_NOTE, _s.ENGLISH_PREFERRED_NOTE, _s.ENGLISH_TURN_NOTE), first=self.turns <= 1,
            last=last, told=told, later=later, asks=asks)
        order = _s.order_so_far(before, user_text, skip=lambda said: bool(_s.misheard_note(said)), reads=self.order_reads)
        rules.drug, rules.press, rules.declined = drug, press, declined
        rules.hers = [str(m.get("content") or "") for m in before if m.get("role") == "assistant"]
        rules.her_lines = [s for said in rules.hers for s in _s._her_sentences(said)]
        rules.pieces, rules.source = order.pieces, order.source
        rules.small = _s.under_minimum(order, self.cfg)
        rules.kit_said = _s.kit_was_offered(before)
        steps = [s for s in rules.her_lines if _s.gives_next_step(s)]
        rules.step_said, rules.step_when = bool(steps), frozenset().union(*map(_s._when_said, steps))
        rules.theirs = [*(str(m.get("content") or "") for m in before if m.get("role") == "user"), user_text]
        return rules

    async def _second_opinion(self, rules: _ReplyRules, user_text: str, upto: int) -> None:
        """The model wrote a goodbye and their words say nothing either way: one quick yes-or-no reading decides
        (end_reader), once per reply. Without an answer the call goes on."""
        if not rules.ending.unsure:
            return
        rules.ending = rules.ending._replace(unsure=False)
        if _s.settings.openai_ready and await end_reader.ask(self.history[:upto], user_text):
            rules.ending = _s.Ending(True, "a second reading says they want to stop")
            _s.log.info("session %s: %s", self.uuid, rules.ending.why)

    def _last_check(self, sentence: str, spoken: list[str], rules: _ReplyRules, turn: int) -> str:
        """The last check before her voice, after the reply guard: no goodbye the customer didn't ask for (or after a
        question of hers), and no question about something that is settled (call_memory.one_question). What was changed
        is logged and kept in the call's metrics for the call-review agent."""
        if not sentence or rules.refused:
            return ""
        if rules.no_drugs and _s.breaks_refusal(sentence, rules.drug):
            rules.refused = True
            drug = rules.drug or _s.names_drug(sentence)
            line = "" if any(map(_s.refuses, spoken)) else _s.refusal(drug, rules.hers, rules.english)
            _s.log.warning("session %s: about a product we refuse (%s): %r", self.uuid, drug.english, sentence[:160])
            self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": "refused_product", "said": sentence[:200], "spoken": line})
            return line
        if _s.is_goodbye(sentence, first_reply=rules.first) and not rules.may_hang_up(spoken):
            rules.goodbye_cut = True
            _s.log.info("session %s: goodbye left out (%s): %r", self.uuid, rules.ending.why, sentence[:120])
            self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": "early_goodbye", "said": sentence[:200], "spoken": ""})
            return ""
        if spoken and _s.asks_anything_else(sentence) and _s.asks_anything_else(rules.last):
            return ""  # she asked that in her last reply already
        why = _s.not_needed(sentence, spoken, rules)
        if why:
            _s.log.info("session %s: left out (%s): %r", self.uuid, why, sentence[:120])
            self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": why, "said": sentence[:200], "spoken": ""})
            return ""
        sentence = _s.sorry_once(sentence, spoken, rules)
        fresh_step = _s.gives_next_step(sentence) and not (rules.step_said and _s._when_said(sentence) <= rules.step_when)
        other = None if fresh_step else pressing.other_words(sentence, rules.her_lines, rules.english)
        if other:
            _s.log.info("session %s: nearly the same answer again: %r -> %r", self.uuid, sentence[:120], other)
            self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": "same_answer", "said": sentence[:200], "spoken": other})
            return other
        right = _s.right_numbers(sentence, rules.pieces, rules.source, rules.theirs, rules.english,
                              frozenset(_s.moq_rule(self.cfg) or ()))
        if right != sentence:
            _s.log.info("session %s: their number put right: %r -> %r", self.uuid, sentence[:120], right[:120])
            self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": "wrong_number", "said": sentence[:200], "spoken": right[:200]})
            sentence = right
        unnamed = call_memory.without_name(sentence, self.notes.names)
        if unnamed != sentence:
            _s.log.info("session %s: their company's name left out of her reply", self.uuid)
            self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": "company_name", "said": sentence[:200], "spoken": unnamed[:200]})
            sentence = unnamed
        fixed, topics = call_memory.one_question(sentence, rules.plan, self.cfg, english=rules.english,
                                                 may_ask=rules.may_ask, spoken=spoken, replaced=rules.replaced)
        if topics:
            rules.replaced = rules.replaced or "?" in fixed
            _s.log.info("session %s: already settled (%s): %r -> %r", self.uuid, ", ".join(sorted(topics)), sentence[:120], fixed)
            kind = "busy_question" if rules.later else "asked_again"
            self.guard_events.append({"line": _s.answering_line(self), "turn": turn, "kind": kind, "said": sentence[:200], "spoken": fixed})
        # (the first words may only be "जी Madam,": the name can still come in the sentence they begin)
        if rules.say_name and fixed.strip() and (_s._ends_a_sentence(fixed) or len(fixed.split()) > 4):
            rules.say_name = False
            named = _s.with_our_name(" ".join([*spoken, fixed]), str(self.cfg.get("company_name") or ""), rules.english)
            if named != " ".join([*spoken, fixed]):
                fixed = _s.with_our_name(fixed, str(self.cfg.get("company_name") or ""), rules.english, bool(spoken),
                                      str(self.cfg.get("agent_name") or ""))
                _s.log.info("session %s: our name put in front: %r", self.uuid, fixed[:120])
        return fixed

    # ------------------------------------------------------------------ the notes of this call (call_memory)
    def _use_newer_notes(self) -> None:
        if self._newer_notes is not None:
            self.notes, self._newer_notes = self._newer_notes, None

    def _keep_notes(self, user_text: str, upto: int) -> None:
        """After an exchange: have the notes brought up to date in the background. Not for a line that can't hold
        anything ("hello?", a bare "okay" when she had asked and suggested nothing)."""
        how = _s.answer_kind(user_text)
        last = self._last_agent_text(upto)
        if (self.ending or not _s.settings.openai_ready or not how
                or (how == "yes" and "?" not in last and not _s.suggested_types(last))):
            return
        if self._message_read and not self._notes_waited:
            self._notes_waited = True  # its facts are known: the next message's reading covers the whole call
            return
        self._notes_waited = False
        self._notes_due = True
        if self._notes_task is None or self._notes_task.done():
            self._notes_task = asyncio.get_running_loop().create_task(self._write_notes())

    async def _write_notes(self) -> None:
        """One reading at a time; another follows when the call moved on meanwhile. They are used from the next reply on
        (never in the middle of one that was started early: _maybe_prefetch, _respond)."""
        while self._notes_due and not self.ending:
            self._notes_due = False
            notes = await call_memory.read(list(self.history), self.cfg, kind=_s.answer_kind)
            if notes is not None:
                self._newer_notes = call_memory.merge(self._newer_notes or self.notes, notes)

    def _no_repeat_pitch(self, sentence: str, user_text: str, spoken: list[str], upto: int) -> str:
        """Safety net behind the prompt: once she has told them what we make, a later answer doesn't end with it again
        (calls 68-70). Only a whole extra sentence after something else was said, so a reply is never emptied, nor left at
        the first half of a sentence ("माफ़ कीजिए,")."""
        if (not spoken or not _s._ends_a_sentence(spoken[-1]) or not _s.is_our_pitch(sentence) or _s.asks_what_we_make(user_text)):
            return sentence
        for m in self.history[:upto]:
            said = str(m.get("content") or "").lower()
            if m.get("role") == "assistant" and any(w in said for w in _s._PITCH_WHAT) and any(w in said for w in _s._PITCH_MADE):
                return ""
        return sentence

    def _strip_leading_filler(self, sentence: str) -> str:
        fillers = _s.ENGLISH_FILLERS if self.english else self.cfg.get("filler_words") or []
        words = [w.strip().lower() for w in fillers]
        s = sentence.strip()
        for w in sorted(words, key=len, reverse=True):
            if w and s.lower().startswith(w):
                if s[len(w):len(w) + 1] not in ("", ",", ".", "।", "!", "…", "-", "?"):
                    continue  # "अच्छा सवाल है!" is a sentence, not a filler (it lost "अच्छा" on call 74)
                rest = s[len(w):].lstrip(" ,.।!…-")
                return rest if rest else s
        return s


# last, so that importing this module first works too (session.py imports the mixins to build CallSession)
from . import session as _s  # noqa: E402
