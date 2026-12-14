"""Real-time conversation engine shared by phone (Plivo / Vobiz) and browser test calls.

Pipeline per customer turn:
  customer audio -> Sarvam Saaras v3 realtime STT (partials + server VAD)
  final transcript -> GPT-4o-mini (streamed, 120 max tokens, temp 0.6)
  -> sentence chunks -> Bulbul v3 streaming TTS -> transport (phone / browser)

Behaviours:
  * barge-in: customer talking over the agent (2+ words, or a non-backchannel word)
    stops agent audio instantly; short backchannels ("haan", "ji", "ok") don't.
  * fillers: if the first reply audio is late, a short pre-synthesised filler plays so the line
    never sounds dead: "हम्म, एक second" after a question, "जी" / "अच्छा" after a statement (never one that
    claims to have understood); never the same one twice in a row, and not on back-to-back replies unless the
    reply is clearly slow.
  * background voices (phone): speech much quieter than the customer's own voice (people talking near them)
    can't interrupt the agent and is not answered. Plivo's noise cancellation cleans the line before that.
  * language: once the customer asks for English (or speaks English two turns in a row) the whole rest of
    the call is English: replies, fillers, silence prompts, goodbye, with an Indian-English voice.
  * natural turn-taking: a customer who trails off mid-sentence ("...और") gets a moment to go on.
  * silence: N s of customer silence -> "are you on the call?" -> M s more ->
    goodbye line -> hang up (end_reason = silence_timeout).
  * the LLM ends the call by appending [END_CALL] to a goodbye line.
  * hard cap on call length (closing line, then hang up); inbound calls have their own cap and closing line.
  * inbound calls: the caller expects us to speak first, so the greeting starts almost at once.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import functools
import hashlib
import logging
import random
import re
import unicodedata
import time
from abc import ABC, abstractmethod
from collections import Counter, deque
from datetime import timedelta
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, NamedTuple

from ..config import get_settings
from . import agent_config, call_memory, end_reader, pressing, repo, steady_voice
from . import stamp as version_stamp
from . import call_state as call_state_mod
from . import message_reading, question_ledger
from . import lead_engine, objections, sales_profile
from . import final_gate
from . import early_reply
from . import end_of_turn
from . import resilience  # SUPER S3-4 G10 (integration): log lines name the customer line
from .audio import (CallRecorder, EnergyVAD, NoiseTracker, Resampler, pcm_rms, rms_level, scale_volume, voice_level,
                    voiced_share)
from .endings import _SPLIT as _PUNCT  # (the same word split as endings: one pattern, not two; S1-5)
from .endings import (Ending, asked_no_calls, asks_when_to_call, no_calls_if, asks_anything_else, bye_to_somebody_else, is_goodbye, may_end, maybe_no, not_now,
                      nothing_more, only_agrees, only_thanks, read_later, says_bye, talks_on, turns_us_down,
                      wants_to_end_call, wants_to_stop, without_asked_it, wrong_number)
from .events import bus, spawn
from . import preflight
from .provider_errors import Failure, ProviderFailure, classify
from .hearing import put_right
from .line_reader import products_said, worth_reading
from .line_talk import cant_hear as didnt_get_it
from .llm import ListFlattener, SentenceChunker, stream_reply, strip_end_token, warmup
from .no_smell import about_smell
from .numbers import LONG_DIGITS, SPOKEN_NUMBER
from . import ask_reader, line_reader, metering, order_reader
from .order_size import (OrderRead, OrderSoFar, combine, numbers_said, order_so_far, per_design, right_numbers,
                         says_regular_volume, suggested_types, types_mentioned, types_named, types_refused, worth_checking)
from .prompts import (ANSWER_THEN_WAIT_NOTE, CHECK_IN_LINES, COMPANY_INTRO_NOTE, DESIGN_NOTE, ENGLISH_AUTO_NOTE, CUT_OFF_NOTE, SAY_AGAIN_NOTE, ACK_WORDS, DETAIL_NOTE, THEIR_LINE_NOTE, where_next_note, ENGLISH_FILLERS, HAND_OVER_NOTE, HANG_UP_NOTE, OWN_ANSWER_NOTE, OUR_NAME_NOTE, EXPERT_CALL_NOTE, TIME_AGREED_NOTE, WHAT_WE_MAKE_NOTE, ENGLISH_LINES, ENGLISH_PREFERRED_NOTE, ENGLISH_TURN_NOTE,
                      DELETE_REQUEST_NOTE, GOODBYE_NOTE, HEAR_YOU_REPLY, JUST_OK_NOTE, HELLO_REPLY, LINE_BACK, LET_THEM_TALK_NOTE, SMELL_NOTE, SMELL_SAID_NOTE, LISTENING_SOUNDS, LOCATION_NOTE, MOOD_NOTES,
                      NO_CALLS_NOTE, NO_DESIGN_NOTE, PENDING_QUESTION_NOTE, OPENING_REPLY, ORDER_STATUS_NOTE, TEAM_WHEN_NOTE, AI_QUESTION_NOTE, NUMBER_SOURCE_NOTE,
                      address_note, kit_place_note, quantity_note, visit_note,
                      COLOUR_NOTE, DEADLINE_NOTE, ENGLISH_ANSWER_WAIT, ENGLISH_LAST_NOTE, ENGLISH_NO_QUESTION, GST_EXPERT_NOTE, GST_NOTE, KIT_ALREADY_OFFERED, KIT_HELP_ANSWER_NOTE, KIT_HELP_NOTE, TOLD_YOU_NOTE, designs_unclear_note,
                      asks_for_less_note, known_quantity_note, minimum_note, regular_volume_note, says_already_told, unclear_quantity_note, special_type_note, special_type_reminder,
                      UNDERSTOOD_FIRST, pressed_note, understood_note, company_name_note, cut_answer_note, supplier_name_note, detect_mood, fill_template, first_call_lead, misheard_note, greeting_for, hello_check, language_request, lead_context, spoke_english,
                      spoke_hindi, static_system_prompt)
from .hindi_words import WORDS
from .sarvam import LIVE_SENTENCE, RealtimeSTT, TTSStream, english_text_cfg, forget_clip, tts_rest
from .knowledge import (BUSINESS_KEYS, exact_address, facts_text, moq_rule, sample_kit_text, section_text,
                        special_types)
from .phone_line import GIVE_UP_SEC, NEVER_SEC, PhoneLine
from .refused import (NOTE as REFUSED_NOTE, Drug, just_heard, names_drug, new_product, refusal, refused_drug, refuses,
                      rule_on, says_more_products, says_no)
from .off_topic import OFF_TOPIC_NOTE, asks_off_topic, off_topic_now
from .reply_guard import SAFE_LINES, AllowedNumbers, allowed_numbers, guard_sentence
from .shipping_price import fix_shipping_amount, kit_shipping_amount

log = logging.getLogger("session")
settings = get_settings()
# moved out unchanged (SUPER wave 3, step 1); imported back for this file and for every caller that uses session.X
from .session_words import (BACKCHANNELS, GREETING_WORDS, MAX_BACKCHANNEL_WORDS, _CUT_OFF_WORDS,
    _GREETING_REACTION_WORDS, _QUESTION_STARTS, _QUESTION_WORDS, _REACTION_PHRASE_WORDS, _REACTION_WORDS,
    _SINGLE_REACTIONS, _THINKING_MARKERS, _TRAILING_WORDS, _ends_a_sentence, _her_sentences, _norm_words, _turn_key,
    could_be_reaction, ends_the_conversation, is_backchannel, is_cut_off, is_question, sounds_unfinished)
from .session_asks import (PRINT_TECH_NOTE, WANTS_TO_SPEAK_WORDS, WHOLE_QUESTION_WORDS, _ABOUT_OUR_WORK,
    _ABOUT_THE_ORDER, _ASKS_ABOUT_OUR_COMPANY, _ASKS_DELETE, _ASKS_IF_AI, _ASKS_IF_WE_DESIGN, _ASKS_LESS,
    _ASKS_LOCATION, _ASKS_NUMBER_SOURCE, _ASKS_OUR_NAME, _ASKS_PRINT_TECH, _ASKS_TEAM_WHEN, _ASKS_VISIT,
    _ASKS_WHAT_WE_MAKE, _ASKS_WHEN, _ASKS_WHICH_COMPANY, _ASKS_WHO, _ASK_PHRASES, _ASK_STARTS, _ASK_TOPICS,
    _ASK_WORDS, _A_COLOUR, _CALL_ME, _CAN_YOU, _COLOUR_LIKE, _COLOUR_MATCH, _DAYS_ASKED, _DELETE_HOW, _DELETE_WHAT,
    _DESIGN, _EXPERT_PHRASES, _EXPERT_WORDS, _FOR_WHOM, _GET_THEM, _GO_AHEAD_WORDS, _GST, _GST_DETAIL, _GST_PAPERS,
    _GST_WORDS, _GUJARAT, _KIT_NAMED, _KIT_ORDER, _KIT_OR_DELIVERY, _KIT_PAYMENT, _KIT_SENDING, _KIT_WORDS, _MINIMUM,
    _NAMES_A_KIND, _NAMES_OUR_TECH, _NEEDS_SOMETHING, _NOT_OURS, _NOT_PRINTED, _NOT_STYLE, _NOT_THE_ORDER,
    _NO_ACK_BEFORE, _NO_DESIGN, _ONE_TIME_CHARGE, _ONLY_ACK, _ORDER_STATUS, _OUR_AREA, _OUR_PLACE, _OUTSIDE,
    _OWN_ACK, _PITCH_MADE, _PITCH_STARTS, _PITCH_WHAT, _PRICE_PHRASES, _PRICE_WORDS, _PUSH_BACK, _REFUSED,
    _RHETORICAL, _SAYS_A_TIME, _SAY_AGAIN, _SAY_AGAIN_WORDS, _SENT, _SLOW_DOWN, _STYLE, _TALKS_LATER,
    _TEAM_CONTACTS_THEM, _TEAM_WORDS, _THEIR_DAYS, _UNSURE, _WANTS_DETAIL, _WANTS_EXPERT, _WANTS_TO_SPEAK, _WHERE,
    _WHO_IS_IT, _WHY, _WHY_NOT, _WORD_END, _last_said, _normal_quantity_note, _order_note, _refused_product,
    ack_fits, area_told, asks_about_our_company, asks_about_us, asks_colour_match, asks_for_a_call, asks_for_info,
    asks_gst, asks_gst_detail, asks_if_ai, asks_if_by_then, asks_if_we_design, asks_number_source, asks_order_status,
    asks_our_location, asks_our_name, asks_print_tech, asks_to_delete, asks_to_slow_down, asks_visit,
    asks_what_we_make, asks_when_team, asks_which_company, asks_who_we_are, asks_why_minimum, clear_at_the_start,
    has_no_design, is_our_pitch, kit_place, kit_was_offered, location_note, needs_expert, order_note, place_told,
    pushes_back_on_team, says_a_time, under_minimum, unsure_of_the_type, wants_detail, wants_our_expert,
    wants_to_speak, with_our_name)
from .session_plan import (Meant, Pressed, _CAN_YOU_HEAR, all_of_it, answer_kind, below_smallest_order, call_plan,
    drug_refused, later_lines, nothing_to_ask, off_topic_reply, pressed, read_first, refusal_reply, their_products,
    told_already, wants_now)
from .session_rules import (ANYTHING_ELSE_WORDS, _ABOUT_KIT, _ABOUT_NEXT_STEP, _BARE_THANKS, _CLOSES, _DAYS_SAID,
    _FOR_A_POUCH, _GUJARATI, _OFFERS_KIT, _OUR_TEAM, _REACHES_THEM, _ReplyRules, _SAID_NEXT_STEP, _SAMPLE, _SORRY, _WILL, _WOW,
    SAME_QUESTION, _asks, _when_said, _words_of, asked_often, breaks_refusal, call_ending, gives_next_step, no_wow,
    not_needed, one_script, sorry_once)


UNFINISHED_GRACE_SEC = 0.7  # extra wait for the customer to finish such a sentence

# Before the greeting: on our calls the customer often says "Hello?" first, so we give them a moment. A caller
# who rang us expects US to speak first: a short window that runs while the greeting is synthesised.
HELLO_WAIT_SEC = 0.9
INBOUND_HELLO_WAIT_SEC = 0.3
# Words said over her greeting, before she had even said who she is, can't answer it and are often heard wrong: on call 97
# (2026-11-28, inbound) a short sound 1.5 s into it stopped the greeting, came out as "हाँ, पर वो तो sample kit है।", and
# she began with the sample kit. So only someone who wants to stop the call stops her greeting, and only words that
# clearly ask or need something are answered after it (clear_at_the_start). For anything else she waits for them, and
# after OPENING_WAIT_SEC of quiet asks how she can help.
GREETING_TAIL_SEC = 1.0   # words that begin in its last second do answer it ("...बात कर सकते हैं?" -> "हाँ")
OPENING_WAIT_SEC = 2.5


# A customer who asks her to speak slower ("थोड़ा धीरे बोलिए", "आपकी speed बहुत fast है") hears the rest of the call a
# little slower. Call 82 (2026-11-24): she promised "मैं थोड़ी धीरे बोलती हूँ" and her voice stayed as fast. Her normal
# pace is unchanged: quick, like a person on the phone (the team's wish). Asking her to say it again is not asking for
# a slower voice: that slowed 8 of 9 calls nobody had asked to slow down (call 97 ran at 0.81), and the user wants her
# faster (2026-11-30).
SLOW_DOWN_PACE = 0.88


# The conversation the AI model sees: the whole call (a 10-minute call is ~100 messages, ~5k tokens, mostly cached).
# Only a safety bound, never reached on a real call.
MAX_HISTORY_MESSAGES = 200
FILLER_MAX_SEC = 2.5  # a filler longer than this would hold up the real answer queued behind it
# The AI model's first word comes 0.6-0.9 s after the request (measured 2026-11-24 on the live prompt: median 0.84 s,
# slowest 1.7 s); a rare stall lasts 5+ s. A reply with no word HEDGE_SEC after its request started gets a second,
# identical request racing it, and whichever answers first is used. With still no word at FIRST_TOKEN_SEC[0] a filler
# keeps the line alive, and FIRST_TOKEN_SEC[1] after that the reply gives up (the apology path).
HEDGE_SEC = 1.2
FIRST_TOKEN_SEC = (2.5, 6.0)

# After an answer that asked nothing, the customer gets this long to react before a gentle "anything else?".
# Measured on 10 real calls: 99% of the customers who answered had started speaking within 5.4 s, none after 8 s.
ANSWER_WAIT_SEC = 6.0

# The phone line was down (phone_line.py) and is back. What either side said meanwhile isn't lost, it comes late, so after
# a short break she simply goes on. After a longer one she says sorry and asks whether they can hear her, as a person
# would, unless one of them is already talking.
LINE_SORRY_SEC = 4.0      # a shorter break needs no words
LINE_BACK_WAIT_SEC = 2.0  # they go first: what they said during the break is only arriving now
MAX_LINE_SORRIES = 2      # in one call

# A long message is read by the AI before she answers it (line_reader), so she takes in all of it. On its first real
# call (101, 2026-12-01) her reply was only started after that: 7 replies came 1.25-1.6 s later, and 4 of the readings
# weren't even in time. Her reply is now written meanwhile, as if the reading finds nothing new, and is used when that is
# so. Once it has begun it waits READ_GRACE_SEC more at most. A reading that comes later counts from her next reply on.
READ_MAX_SEC = 2.0
READ_GRACE_SEC = 0.6

VOICED_RMS = 400  # a 20 ms phone frame louder than this has voice in it (line hiss sits far below)
VOICE_BEFORE_SEC = 3.2  # how far back to look for the voice of words whose own stretch has none (_voice_level)
SAME_BREATH_SEC = 1.0   # a transcript this soon after another one is the rest of the same words
# A transcript with no human voice behind it is noise the recogniser turned into a word: on loud traffic with nobody
# speaking, both Sarvam models wrote a word in 3 of 3 clips ("4", "वो"; "हाँ" with saaras:v4). It is not answered when
# at most this share of its audio sounds like a voice (traffic / rumble 0.04-0.11, speech in heavy traffic 0.43+, real
# customer speech median 0.97), judged only on enough audio (NO_VOICE_MIN_FRAMES active 40 ms frames).
NO_VOICE_SHARE = 0.2
NO_VOICE_MIN_FRAMES = 8
# Noise became a single word in every clip. More than two words are somebody speaking: on call 104 (2026-12-01) the
# customer's "regular pouch से।" was 19% voice-like, and was thrown away.
NOISE_MAX_WORDS = 2
# noise_gate_v2 (audit 2026-12-02, S-2): words this many, this clearly a voice and at least this share of the customer's
# usual loudness are theirs, however quiet (a soft-spoken customer, a phone held further away): never background.
KEEP_WORDS = 3
KEEP_VOICE_SHARE = 0.5
KEEP_REF_RATIO = 0.6
MAX_DISCARDS_KEPT = 50  # transcripts not answered (background or noise) kept in a call's metrics, for the review agent
# Roadmap B1: what happened to each customer line, one of these per line (call metrics "lines" and "line_counts"):
#   answered / joined: her reply to it began playing (joined: the line went into a later line's reply);
#   reaction: a "हाँ" while she talks, never a turn; over_greeting: said over her greeting and not clear, she waits;
#   quick_reply: a ready clip answered it ("Hello?"); repeated_hello: the same hello again, already being answered;
#   near_silent / no_voice: the noise gate dropped it; false_start: a "हाँ" that cut her reply as it began (the reply
#   starts again); empty: speech recognition closed it with no words; no_final: speech began and no transcript came;
#   unanswered: still waiting for a reply when the call ended; after_end: said after the call had begun to end.
LINE_DISPOSITIONS = ("answered", "joined", "reaction", "over_greeting", "quick_reply", "repeated_hello", "near_silent",
                     "no_voice", "false_start", "empty", "no_final", "unanswered", "after_end")
MAX_LINES_KEPT = 400   # lines kept in the metrics (the counts cover every line)
MAX_TRACE_KEPT = 200   # replies kept in the speech trace
READING_WAIT_SEC = 2.0  # roadmap C: at the end of a call, how long the last message's reading may still take
MAX_SAID_KEPT = 300    # characters of each reply kept in the trace (roadmap E: what answered which question)
NO_FINAL_SEC = 8.0     # speech began and nothing more came from speech recognition for this long: no transcript is coming
# Their sound stopped a reply she hadn't begun to say, and then turned out to be noise: within this time their words are
# answered after all. On call 104 a question got no answer for 10 s, until "मेरी आवाज़ आ रही है आपको?".
ANSWER_AGAIN_SEC = 6.0

# "अच्छा" belongs after they have finished, with her answer right behind it, as a person does (the user, 2026-12-01). It
# answers a longer message that tells her something.
ACK_MIN_WORDS = 8
_NO_ACK = re.compile(unicodedata.normalize("NFC",  # to a worry, a problem or a "but", "अच्छा" sounds as if she didn't care
    r"लंबा|लम्बा|महँग|महंग|(?:ज़्यादा|ज्यादा)\s+(?:time|टाइम|समय|लग|पैस|नहीं)|problem|प्रॉब्लम|दिक्कत|दिक़्क़त|परेशान|struggle|नुकसान|loss|"
    r"मुश्किल|\blate\b|लेट|खराब|ख़राब|शिकायत|complain|cancel|लेकिन|मगर|\bbut\b|issue|\bdamage|गलत|ग़लत|सहाय|help|"
    r"नहीं\s+चाहिए|(?:ज़रूरत|जरूरत)\s+(?:नहीं|ही\s+नहीं)|not\s+interested|don'?t\s+need"), re.IGNORECASE)

ERROR_LINE = "माफ़ कीजिए, line पर थोड़ी problem आ रही है। हमारी team आपको जल्दी call back करेगी। धन्यवाद!"
CUT_LINE = "माफ़ कीजिए, आपकी बात थोड़ी cut हो गई। क्या आप दोबारा बता सकते हैं?"
# Replies that failed one after another before the call ends with ERROR_LINE: after one failure she asks them to say it
# again (CUT_LINE); a second failure in a row means asking again won't help (audit N-8: CUT_LINE used to repeat).
MAX_FAILED_REPLIES = 2
# CHAT_3's request G1 (REPLY_REPAIR, off): a reply that failed after part of it was said ended mid-sentence. One short
# line says so and gives them the turn. Spoken live, not a ready-made clip (no extra voice request on every call).
REPAIR_LINE = "माफ़ कीजिए, मेरी बात बीच में कट गई। आप बताइए।"
REPAIR_LINE_EN = "Sorry, I got cut off there. Please go on."


# Listening sounds ("हम्म", "जी" while the customer talks): only in a real pause of a long sentence, softly, and
# rarely, as a person on the phone would.
LISTENING_VOLUME = 0.6       # relative to the agent's normal voice
LISTEN_AFTER_SEC = 3.0       # the customer has been talking at least this long
LISTEN_GAP_SEC = 6.0         # at most one every this many seconds (and two per sentence)
LISTEN_PAUSE = (0.16, 0.3)   # s of quiet inside their sentence that invites one (STT ends a turn at 0.35 s)
QUICK_REPLY_LIMIT = 2        # "Hello?" answered without the LLM at most this often per 30 s
QUICK_REPLY_ECHO_SEC = 5.0   # another "Hello" this soon after the instant answer is the same one

# False start: a short sound from the customer in the first moments of the agent's sentence cuts the agent off,
# and speech recognition then labels that fragment with a stock phrase ("ठीक है?", "हाँ", "Okay"). Measured on a
# live call: a 0.4 s sound that began 0.6 s after the agent started speaking became the customer's "ठीक है?" and
# was answered as agreement. The customer had heard a word or two, so it cannot be an answer to that sentence:
# it is not counted as their words, and the agent answers what they really said once more, from the start.
FALSE_START_HEARD_SEC = 1.5  # the agent's sentence had been audible for at most this long when their sound began
FALSE_START_FINAL_SEC = 3.0  # the transcript of that sound arrives within this long after the cut


class _Prefetch:
    """A reply the LLM started writing the moment the customer stopped talking (STT's end of speech, ~0.4 s
    before the final transcript). It is only used if the final transcript says the same words and nothing
    else changed; otherwise it is cancelled. Its tokens are buffered, never spoken on their own.

    The same buffer runs each request of a reply that races for the first word (see _reply_tokens): the HTTP
    stream stays in the task that opened it."""

    def __init__(self, key: str, history_len: int, notes: tuple[str, ...], *, ahead: bool = False):
        self.key = key
        self.history_len = history_len
        self.notes = notes
        self.ahead = ahead  # written for their final words, while the AI still checks them (_write_ahead)
        self.started = time.monotonic()
        self.tokens: list[str] = []
        self.finished = False
        self.error: BaseException | None = None
        self._changed = asyncio.Event()
        self.task: asyncio.Task | None = None

    async def run(self, messages: list[dict], cache_key: str) -> None:
        try:
            async for tok in stream_reply(messages, cache_key):
                self.tokens.append(tok)
                self._changed.set()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.error = e
        finally:
            self.finished = True
            self._changed.set()

    async def stream(self) -> AsyncIterator[str]:
        i = 0
        while True:
            while i < len(self.tokens):
                yield self.tokens[i]
                i += 1
            if self.finished:
                if self.error is not None:
                    raise self.error
                return
            self._changed.clear()
            await self._changed.wait()

    def cancel(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()


def english_voice_cfg(cfg: dict) -> dict:
    """The same voice reading English the Indian-English way (numbers, abbreviations), without the
    Hindi-spelled pronunciation fixes ("PouchWale = पाउचवाले") that only make sense in a Hindi sentence."""
    return english_text_cfg(cfg)


def background_v2(level: int, words: int, share: float, ref: int | None, min_level: int) -> bool:
    """noise_gate_v2 (audit S-2): a transcript is background only when its voice is near-silent (a TV far away, a
    whisper across the room: under min_level) and it is not clearly this customer: KEEP_WORDS words or more, at least
    KEEP_VOICE_SHARE voice-like and at least KEEP_REF_RATIO of how loud they usually are."""
    if level >= min_level:
        return False
    return not (words >= KEEP_WORDS and share >= KEEP_VOICE_SHARE and ref is not None and level >= KEEP_REF_RATIO * ref)


SPEECH_WORDS_PER_SEC = 2.5  # her speaking rate, used only when the playing sentence's audio length is not known yet
MIN_UNHEARD_WORDS = 3       # cut on her last word or two: as good as heard (finishing "...होगी?" would sound odd)


def heard_part(sentences: list[str], ends: list[float], start: float, cut_at: float, *,
               from_sentence_start: bool = False) -> tuple[str, str]:
    """What the customer heard of a reply cut off at `cut_at`, and what they did not: the sentences whose audio had
    ended, plus the share of the playing sentence's words that its played audio covers (by that sentence's audio
    length when known, else by her usual speaking rate). `ends[i]` is when sentence i's audio ends, `start` when the
    reply's audio began, all on the playback clock. from_sentence_start: what they missed starts with the whole
    sentence they were cut off in (a person says that sentence again, not its last words alone)."""
    heard: list[str] = []
    prev = start
    for i, sentence in enumerate(sentences):
        end = ends[i] if i < len(ends) else None
        if end is not None and end <= cut_at:
            heard.append(sentence)
            prev = end
            continue
        words = sentence.split()
        played = max(0.0, cut_at - prev)
        if end is not None and end > prev:
            k = int(len(words) * min(1.0, played / (end - prev)))
        else:
            k = min(len(words), int(played * SPEECH_WORDS_PER_SEC))
        rest = " ".join([" ".join(words if from_sentence_start and k else words[k:]), *sentences[i + 1:]]).strip()
        return " ".join([*heard, *words[:k]]).strip(), rest
    return " ".join(heard).strip(), ""


def finish_cut_answer(text: str, rest: str) -> bool:
    """After her answer was cut off: finish it only when the customer just reacted or checked the line ("अच्छा, ओह",
    "Hello?"), and only when what they missed says something (not just the end of her question, which their "हाँ"
    answers). If they answered, asked something new or said "पता है", the reply responds to that: measured on the
    real model, a note asking it to decide finished the answer in those cases too (0 of 4 right)."""
    if not (is_backchannel(text, greeting=True) or hello_check(text)):
        return False
    tail = rest.strip()
    return not (tail.endswith(("?", "？")) and not re.search(r"[।.!]", tail[:-1]))


_HESITATIONS = {"अ", "अह", "आ", "अं", "उम", "उह", "एह", "uh", "um", "ah", "er", "erm"}
_NUMBER_WORDS = {"एक": "1", "दो": "2", "तीन": "3", "चार": "4", "पांच": "5", "पाँच": "5", "छह": "6", "छः": "6", "सात": "7",
                 "आठ": "8", "नौ": "9", "दस": "10", "ग्यारह": "11", "बारह": "12", "पंद्रह": "15", "बीस": "20", "तीस": "30",
                 "चालीस": "40", "पचास": "50", "सौ": "100"}


def content_words(text: str) -> list[str]:
    """The words that carry meaning in a customer turn, spelled one way, to tell whether a partial transcript and the
    final one say the same thing: reaction and hesitation sounds dropped, repeats collapsed, English words in the
    Devanagari spelling partials use ("okay" -> "ओके"), number words as digits ("पांच" -> "5")."""
    out: list[str] = []
    for w in _turn_key(text).split():
        w = _NUMBER_WORDS.get(WORDS.get(w, w), WORDS.get(w, w)).replace("़", "").replace("ँ", "ं")
        if w in _SINGLE_REACTIONS or w in _HESITATIONS or (out and out[-1] == w):
            continue
        out.append(w)
    return out


def silence_started(now: float, voice_end: float, speech_end: float, agent_end: float) -> float:
    """When the caller started hearing silence before the agent's reply: the end of their own voice, or of the
    agent's audio if that ended later (a pause is only heard once both have stopped).

    voice_end is the last voiced frame of the caller's audio as we heard it: it comes ~0.4 s before speech
    recognition reports the end of speech (speech_end), which stands in when our audio missed the voice. Times more
    than 4 s old are not this turn's: then `now` (the reply's start, as fillers were timed before)."""
    end = voice_end if 0 < now - voice_end < 4 else speech_end
    if not 0 < now - end < 4:
        end = now
    return min(now, max(end, agent_end))


def nearest_rank(values: list[int], q: float) -> int | None:
    """The q-quantile (0-1) of the values by nearest rank: the same method as the analytics report (reporting._pct)."""
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]


# =====================================================================
# Transports
# =====================================================================
class Transport(ABC):
    channel: str = "phone"
    in_rate: int = 8000        # customer audio sample rate
    out_rate: int = 8000       # agent audio sample rate the transport wants
    stt_encoding: str = "mulaw"

    @abstractmethod
    async def send_audio(self, pcm16: bytes) -> None: ...

    @abstractmethod
    async def clear(self) -> None: ...

    async def send_event(self, data: dict) -> None:  # browser only
        return None

    @abstractmethod
    async def close(self, reason: str) -> None: ...

    def user_pcm16(self, raw: bytes) -> bytes:
        """Convert raw inbound audio to PCM16 at in_rate (for recording / levels / VAD)."""
        return raw


# =====================================================================
# Session
# =====================================================================
def answering_line(session: Any) -> int | None:
    """The customer line the reply being made answers (roadmap D1: her rows and guard events name it). A function, not a
    method: the guard also runs on stand-ins of a session (tests, tools/heer_fact_check.py) that have none of this."""
    lines = getattr(session, "_reply_lines", None) or []
    return lines[-1] if lines else getattr(session, "_answered_line", None)


# roadmap C cut-over: one switch per decision (config reading_*, all off), and how long her reply may wait for the reading
READING_SWITCHES = {"asks": "reading_asks", "told": "reading_told", "cant_hear": "reading_cant_hear",
                    "no_calls": "reading_no_calls"}
READING_DECIDES_SEC = 1.5


def reading_switched_on() -> bool:
    return any(getattr(settings, name, False) for name in READING_SWITCHES.values())


def objection_note(session: Any, text: str, english: bool) -> str | None:
    """SUPER S1-4: the team's answer to the pushback this message raises, from its checked reading (None: no reading
    yet, or no pushback, or the team's section has no line for it)."""
    entry = next((e for e in reversed(list((getattr(getattr(session, "owned", None), "readings", None) or {}).values()))
                  if e.get("text") == text), None)
    kinds = [o.get("kind") for o in ((entry or {}).get("reading") or {}).get("objections") or () if isinstance(o, dict)]
    cfg = getattr(session, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS
    return objections.note([k for k in kinds if k], cfg, english=english) if kinds else None


def reading_decides(session: Any, text: str, key: str, rules_said: Any) -> Any:
    """Roadmap C: one decision about the message `text`. With that decision's switch on and a usable checked reading of
    this message, the reading's answer; otherwise the word rules' (`rules_said`). Where the reading changes the outcome,
    the message's record says so ("used"). A module function: the notes also run on stand-ins of a session."""
    if not getattr(settings, READING_SWITCHES[key], False):
        return rules_said
    entry = next((e for e in reversed(list((getattr(getattr(session, "owned", None), "readings", None) or {}).values()))
                  if e.get("text") == text), None)
    reading = (entry or {}).get("reading")
    if not reading:
        return rules_said
    mine = message_reading.decision(reading, key)
    if mine != rules_said:
        entry.setdefault("used", {})[key] = {"rules": rules_said, "reading": mine}
    return mine


LEDGER_WINDOW = 6  # roadmap E: a question older than this many of their lines is not brought back (no nagging)


def open_question(session: Any) -> question_ledger.Question | None:
    """Roadmap E: the oldest question of theirs from an earlier line that is still open (its line was lost to noise, her
    reply to it was cut off, or they asked it again), within the last LEDGER_WINDOW lines; None when there is none. The
    lines being answered now are left out: this reply answers them anyway."""
    lines = [line for line in getattr(session, "lines", None) or [] if isinstance(line.get("n"), int)]
    if not lines:
        return None
    try:
        ledger = question_ledger.of_session(session)
    except Exception:  # noqa: BLE001  (a reading, never a reason for the call to fail)
        log.exception("question ledger failed")
        return None
    newest = max(line["n"] for line in lines)
    now = {line["n"] for line in lines if line.get("what") is None}
    return question_ledger.oldest_pending(q for q in ledger if q.id not in now and q.id > newest - LEDGER_WINDOW)


def _owned(field_name: str) -> property:
    """Roadmap D2: an old attribute name of the session, kept for every reader and writer (and the tests); the value lives
    in the call's owner (call_state.Owner), where a flag also remembers the line that set it."""

    def get(self: "CallSession") -> Any:
        return getattr(self.owned, field_name)

    def put(self: "CallSession", value: Any) -> None:
        self.owned.put(field_name, value, line=answering_line(self), turn=getattr(self, "turns", 0))

    return property(get, put, doc=f"call_state.Owner.{field_name}")


from .session_hearing import HearingMixin
from .session_turns import TurnsMixin
from .session_reply import ReplyMixin
from .session_voice import VoiceMixin
from .session_life import LifeMixin


class CallSession(HearingMixin, TurnsMixin, ReplyMixin, VoiceMixin, LifeMixin):
    # roadmap D2: what the call knows has one owner (self.owned); these names read and write it
    no_calls = _owned("no_calls")            # they said "don't call me"
    deletion_request = _owned("deletion")    # they asked us to delete their recording / number
    language_pref = _owned("language")       # "english" / "hindi" once the customer asks for a language
    mood = _owned("mood")                    # irritated / busy / friendly / brief (from their words)
    notes = _owned("notes")                  # call_memory.Memory: what they have told us on this call
    _newer_notes = _owned("newer_notes")     # ... newer ones, not in use until the next reply
    cut_answer = _owned("cut_answer")        # her last answer the customer cut off (until one plays out)
    meant = _owned("meant")                  # what a line wants of the call (line_reader)
    ask_reads = _owned("ask_reads")          # lines that ask for the rate, a date or a number (_check_asks)
    end_reads = _owned("end_reads")          # lines that may turn us down, as the AI read them (_check_refusal)
    order_reads = _owned("order_reads")      # lines whose number was read twice (_check_order)

    def _flag(self, name: str, value: Any, source: str) -> None:
        """Set a flag of the call, saying how it was found (call_state.Why)."""
        self.owned.put(name, value, line=answering_line(self), turn=getattr(self, "turns", 0), source=source)

    def __init__(
        self,
        *,
        call_id: int,
        call_uuid: str,
        lead: dict | None,
        cfg: dict,
        transport: Transport,
        greeting_pcm: bytes | None = None,
        on_finished: Callable[["CallSession"], Awaitable[None]] | None = None,
        direction: str = "outbound",
        memory: str = "",
        greeting_text: str | None = None,
        purpose: str | None = None,
        stamp: dict | None = None,
    ):
        self.owned = call_state_mod.Owner()  # roadmap D2: the one place the call keeps what it knows (first: see above)
        self.call_id = call_id
        self.uuid = call_uuid
        self.lead = lead or {}
        self.cfg = cfg
        self.t = transport
        self.on_finished = on_finished
        self.direction = direction  # "outbound" (we called) | "inbound" (the customer called us)
        # "outbound" (cold/qualification call) | "inbound" | "callback" (we return a missed inbound call)
        self.purpose = purpose or direction
        # Settings -> "Remember earlier calls" off: this call starts as a first call (all data stays saved)
        remember = bool(cfg.get("caller_memory", True))
        memory = memory if remember else ""
        self.memory = memory        # what we already know about this customer (services/memory.py)
        if greeting_text is None:  # callers pass the greeting they prepared; this is the defensive default
            greeting_text = greeting_for(cfg, self.lead, direction=direction, purpose=self.purpose)
        self.greeting_text = greeting_text.strip()
        self.greeting_pcm = greeting_pcm

        self.history: list[dict] = []
        # Static prompt first (identical across calls with the same settings, direction and purpose -> OpenAI
        # prompt cache), per-call details second (time, customer, memory).
        self.system_prompt = static_system_prompt(cfg, direction, self.purpose)
        self.lead_prompt = lead_context(self.lead if remember else first_call_lead(self.lead), memory,
                                        direction=direction, cfg=cfg)
        self.cache_key = "va-" + hashlib.sha1(self.system_prompt.encode("utf-8")).hexdigest()[:16]
        self._spare_tts: TTSStream | None = None
        self._spare_task: asyncio.Task | None = None
        self._last_speech_end = 0.0

        self.t0 = time.monotonic()
        self.state = "connecting"
        self.ended = asyncio.Event()
        self.ending = False
        self.end_reason: str | None = None

        # playback clock (when currently queued agent audio finishes playing)
        self.play_until = 0.0
        self._level_q: deque[tuple[float, float, float]] = deque(maxlen=400)
        self._user_level = 0.0

        # turn state
        self.greeted = False
        self.greeting_playing = False
        self._greeting_end = 0.0      # when her greeting had been heard to the end
        self._opening_wait = False    # they spoke over it, not clearly: a moment later she asks how she can help
        self._opened = False          # ...and did (once a call)
        self._segment_from = 0.0      # when the words of the next transcript began (the first sign of them)
        self._last_words_at = 0.0     # when speech recognition last heard words
        self.pending_user: list[str] = []
        self.user_speaking = False
        self.last_user_activity = time.monotonic()
        self.respond_after_playback = False
        self._respond_task: asyncio.Task | None = None
        self._debounce_task: asyncio.Task | None = None
        self._turn_seq = 0
        self._active_turn = 0  # turn whose audio is allowed to play
        self._agent_turn_db_id: int | None = None
        self._agent_turn_text = ""
        self._agent_turn_started = False
        self._turn_user_end = 0.0
        self._turn_first_audio = 0.0
        self._filler_played = False
        self.language_pref: str | None = None  # "english" / "hindi" once the customer asks for a language
        self._last_reply_had_filler = False  # fillers on back-to-back replies sound like a tic
        self._recent_fillers: deque[str] = deque(maxlen=2)  # never the same filler twice in a row
        self._filler_texts: dict[str, str] = {}
        self.latencies: list[int] = []     # the old measure: speech recognition's end of speech -> first audio sent
        self.heard_waits: list[int] = []   # their voice ended -> her answer heard, every reply that was heard (_heard_wait)
        # what failed on this call, if anything (provider_errors.classify): the call's end, the campaign item and the
        # dialer depend on it (call_manager.session_finished)
        self.failure: Failure | None = None
        self._failures_in_a_row = 0          # replies that failed one after another (MAX_FAILED_REPLIES)
        self.replies_ok = 0                  # replies the customer heard: an answer, not only a greeting
        self._pending_since = 0.0          # when pending_user got its first unanswered line
        self._last_stt_speech = 0.0        # last time STT itself heard speech (ground truth vs. line noise)
        self._cancelled_reply: asyncio.Task | None = None  # interrupted reply still cleaning up
        self.agent_audio_ms = 0            # audio actually sent to the customer (0 = they heard nothing)
        self._stt_speech_start_at = 0.0    # last STT vad.speech_start
        self._speaking_since = 0.0         # when the agent's current speech began
        self._barge_pending = False        # an overlap barge-in is already on its way
        # the last time the customer's voice cut a reply off: when, and how much of it they had heard (false starts)
        self._cut: dict[str, Any] | None = None
        self._last_reply: dict[str, Any] | None = None  # the reply spoken last: its turn, what it answered, its text
        self._turn_heard_from = 0.0        # when the current reply's own audio starts playing
        # when the steps of the current reply happened (one timing line per turn in the log, see _log_turn_timing)
        self._turn_voice_end = 0.0         # the customer's last voiced frame before it
        self._turn_final_at = 0.0          # their final transcript
        self._turn_started_at = 0.0
        self._turn_first_word: tuple[float, str] = (0.0, "")  # the AI model's first word, and which request wrote it
        self._turn_sent_at = 0.0           # its first words went to the voice engine (their sound follows in ~0.35 s)
        self._turn_filler_at = 0.0         # a filler started playing
        self._turn_early = ""              # what became of the reply started early (timing line)
        self._turn_fresh_voice = False     # its voice socket had to be opened (the ready one was gone)
        self._prefetch_skip = ""           # why no reply was started early this turn
        # a reply the customer cut off: what they heard and what they did not, until a reply finishes it (the next
        # reply's notes say so: on call 77 a cut MOQ answer was taken as given and never finished)
        self._cut_answer: dict[str, str] | None = None
        self._playing: dict[str, Any] | None = None  # the reply now playing: its sentences and when each one ends
        self._interrupted_at = 0.0
        self._slow_voice = False  # they asked her to speak slower: SLOW_DOWN_PACE for the rest of the call
        self._retry_next = False           # the next reply is a second try after a false start...
        self._retry_turn = 0               # ...and this is its turn (a second try is never tried again)
        self._turn_counts: tuple[int, int, int] | None = None  # (turn, English streak, short answers) before it
        self.false_starts = 0              # replies started again after such a cut

        # loudness of the customer's own speech (phone): decides who may cut the agent off (see _voice_level)
        self._frame_levels: deque[tuple[float, int]] = deque(maxlen=2000)  # (time, RMS) of the last ~40 s
        self._recent_pcm: deque[tuple[float, bytes]] = deque(maxlen=600)  # their last ~12 s of audio (no-voice check)
        self.noise_ignored = 0  # transcripts with no voice behind them (traffic and the like), never answered
        self._voice_levels: deque[int] = deque(maxlen=12)  # loudness of the customer's turns
        self._last_final_at = 0.0
        self._last_level = 0  # how loud the previous transcript was
        self.background_ignored = 0  # near-silent "speech" never answered (a TV far away, a whisper)
        self.noise_tracker = NoiseTracker()  # the line's noise as it is now (noise_gate_v2)
        self._voice_levels_v2: deque[int] = deque(maxlen=12)  # the customer's usual loudness, measured the v2 way
        self._last_level_v2 = 0
        self.discards: list[dict[str, Any]] = []  # transcripts not answered as background or noise (call metrics)
        # roadmap B1: every customer line and what happened to it (LINE_DISPOSITIONS), and the timing of every reply
        self.lines: list[dict[str, Any]] = []
        self._open_line: dict[str, Any] | None = None  # speech has begun; its transcript hasn't come yet
        self._waiting_lines: list[int] = []  # the lines of the words waiting for a reply (pending_user's lines)
        self._reply_lines: list[int] = []    # the lines the reply being prepared answers, until it is heard
        self._reply_turn = -1                # that reply's turn
        self._reply_heard = False            # its first audio has played
        # roadmap D1: the call's typed state, in shadow (services/call_state.py): built after every reply, never read
        self._answered_line: int | None = None  # the last line a reply that began playing answers
        self._plan: Any = None                  # the plan the last turn used (what the state is checked against)
        self.cut_answer: str | None = None      # her last answer the customer cut off (until one plays out)
        self.call_state: call_state_mod.CallState | None = None
        self.state_differences: list[dict[str, Any]] = []
        self._reading_tasks: set[asyncio.Task] = set()  # roadmap C: message readings still on their way (shadow)
        self.speech_trace: list[dict[str, Any]] = []
        # roadmap F1: what this call uses (AI requests, voice characters), kept in memory and written at the end;
        # a phone call's greeting, made before the call connected, is already on it
        self.meter = metering.call_meter(self.uuid)

        # language: English once asked (locked) or after two English turns in a row (auto: ends on Hindi)
        self._lang_auto = False
        self._english_streak = 0
        self.tts_cfg = cfg  # what the voice engine reads with (English calls: en-IN)
        self.no_calls = False  # they said "don't call me": no call-back offers for the rest of the call
        self.deletion_request = False  # they asked us to delete their recording / number: the dashboard flags the call
        self.guard_events: list[dict[str, Any]] = []  # sentences the reply guard / the last check changed
        self._facts_numbers: AllowedNumbers | None = None  # the numbers in her facts for this call (N-3, _guard)
        self.kept_going = 0  # times the call went on when it would have ended without the customer wanting it
        self._last_line = False  # the last words before a hang-up nobody can stop (time is up): not cut off
        # lines whose number was read twice (_check_order), by (their line, what Tara had said before it)
        self.order_reads: dict[tuple[str, str], OrderRead] = {}
        # her lines that are ready in a calm take (steady_voice), and how many this call has used
        self.steady: dict[str, bytes] = {}
        self.steady_used = 0
        # lines that may turn us down, as the AI read them (_check_refusal), by the same key
        self.end_reads: dict[tuple[str, str], bool] = {}
        # what they want of the call with a line (later, no, no more calls, "I told you"), as line_reader read it
        self.meant: Meant = {}
        # their lines that ask for the rate, a date or a number in words the patterns don't know (_check_asks)
        self.ask_reads: dict[str, frozenset[str]] = {}
        # what they have told us on this call (call_memory): the notes in use, newer ones not in use yet, and the
        # background task that keeps them; what earlier calls learnt comes with the caller memory (roadmap D2: only with
        # "Remember earlier calls" on, else `memory` is "" here)
        self.notes = call_memory.EMPTY._replace(earlier=tuple(getattr(memory, "earlier", ()) or ()))
        self._newer_notes: call_memory.Memory | None = None
        self._notes_due = False
        self._notes_task: asyncio.Task | None = None
        self._reading: tuple[str, int, asyncio.Task] | None = None  # (words, history length, their message being read)
        self._message_read = False   # this message was read before her reply: the notes wait for the next one
        self._notes_waited = False   # ... but never twice in a row

        # human touches
        self.mood: str | None = None          # irritated / busy / friendly / brief (from their words)
        self._short_answers = 0               # answers of a word or two in a row
        self._quick_replies: deque[float] = deque(maxlen=4)  # "Hello?" answered without the LLM
        self._last_partial = ""
        self._last_voiced_at = 0.0
        self._last_listening_at = 0.0
        self._listening_in_segment = 0
        self._prefetch: _Prefetch | None = None  # reply started before the final transcript (fast_replies)
        self._reply_user_text = ""            # what the reply being prepared answers (taken back if they go on)
        self.prefetch_used = 0
        # facts for the call-review agent (saved in the call's metrics)
        # which versions made this call (roadmap H-C): the settings revision was read with these settings when the
        # call was dialled (answered, started), so a save while the phone rang changes nothing; the prompt's hash added
        if stamp is None:  # (nobody stamped it: today's revision is the closest there is)
            stamp = version_stamp.dial(cfg, agent_config.current_revision(), direction=direction, purpose=self.purpose)
        self.stamp = version_stamp.with_prompt(stamp, self.system_prompt)
        self.settings_rev = self.stamp.get("settings_rev")  # (also in the metrics: the review agent reads it there)
        self.barge_ins = 0        # the customer cut the agent off
        self.replies_held = 0     # a reply taken back because the customer went on talking
        self.quick_replies = 0    # "Hello?" answered without the LLM

        # silence handling
        self.silence_stage = 0  # 0 normal, 1 asked "are you there?"
        self._await_reaction = False  # the agent answered without asking anything: the customer's turn to react
        self._check_ins = 0            # how many "anything else?" lines this call (each one is different)
        self._silence_prompt_end = 0.0
        self._local_speech_since: float | None = None

        # does their sound still reach us? (phone_line.py; browser test calls send none while muted, so not there)
        self.phone_line = PhoneLine() if transport.channel == "phone" else None
        # her small sounds, for the call-review agent: when each one came, and the pause between one and her answer
        self.sounds: list[dict[str, Any]] = []
        self._filler_end = 0.0            # when the filler of this reply ends
        self._filler_acks = False         # ... and it was a "जी" or "हाँ जी", not "हम्म"
        self._ack_played = False          # "अच्छा" was joined to this reply...
        self._last_reply_had_ack = False  # ... or to the last one (never twice in a row)
        # a reply their sound stopped before she had begun to say it: (when, the words it answered)
        self._unsaid: tuple[float, str] | None = None
        self._line_back_at = 0.0  # when it came back after a long break, until somebody speaks
        self._line_sorries = 0
        self._ended_at = 0.0      # when the call ended: closing the sockets and saving come after it

        # audio plumbing
        self.rec_rate = 8000 if transport.in_rate == 8000 else 16000
        self.recorder = CallRecorder(self.rec_rate)
        self._user_to_rec = Resampler(transport.in_rate, self.rec_rate)
        self._agent_to_rec = Resampler(transport.out_rate, self.rec_rate)
        self.vad = EnergyVAD(transport.in_rate)
        self.clips: dict[str, bytes] = {}
        self.stt: RealtimeSTT | None = None
        self._tasks: list[asyncio.Task] = []
        self.user_words = 0
        self.agent_words = 0
        self.turns = 0


    def _write_ahead(self, text: str, upto: int, mood: str | None, no_calls: str | None, language: str | None) -> None:
        """Their final words have to be checked by the AI before she answers: start her reply now, as if the checks find
        nothing new. It is used when that is so, which means with exactly the same notes (_claim_prefetch)."""
        if self._prefetch is not None or not settings.openai_ready or not self.cfg.get("fast_replies", True):
            return
        order = worth_checking(text) and (text, self._last_agent_text(upto)) not in self.order_reads
        if not (order or self._worth_reading(text, upto) or pressing.to_read(self.history[:upto], text, self.ask_reads)):
            return
        self._use_newer_notes()
        notes = self._turn_notes(text, mood, no_calls, language, upto)
        pf = _Prefetch(_turn_key(text), upto, tuple(notes), ahead=True)
        pf.task = asyncio.get_running_loop().create_task(pf.run(self._messages(self.history, notes), self.cache_key))
        self._prefetch = pf


    # ------------------------------------------------------------------ fast replies (prefetch)
    def _maybe_prefetch(self) -> None:
        """The customer just stopped talking (our audio shows 0.3 s of quiet, or STT reports the end of speech):
        let the LLM start on the reply now, from the latest partial transcript. The final transcript, ~0.7 s
        after the voice ends on Sarvam (measured), decides whether it is used."""
        if (not self.cfg.get("fast_replies", True) or not settings.openai_ready or self.ending or not self.greeted
                or self.greeting_playing or (self.english and not settings.early_reply_v2)):
            # English calls: the partial transcripts come in Devanagari ("Around फाइव थाउजेंड") while the final
            # one is English, so an early reply could never match (roadmap B2, early_reply_v2: now it can)
            return
        if self.agent_audible() or self.responding() or self.respond_after_playback:
            self._prefetch_skip = "she was talking"
            return
        partial = self._last_partial.strip()
        if not partial:
            self._prefetch_skip = "no words yet"
            return
        text = " ".join([*self.pending_user, partial]).strip()
        key = _turn_key(text)
        pf = self._prefetch
        if pf is not None and (pf.key == key or len(key.split()) < len(pf.key.split())):
            return  # already writing this (or STT briefly re-decoded a shorter version: keep the longer one)
        # those take another path
        skip = ("sentence unfinished" if sounds_unfinished(text) else "hello" if hello_check(text)
                else "quiet voice" if self._is_background(self._voice_level(time.monotonic()))
                else "refused product" if drug_refused(self.history, text, self.cfg, self._newer_notes or self.notes)
                else "kept asking" if pressing.to_read(self.history, text, self.ask_reads) or pressed(
                    self.history, text, self._newer_notes or self.notes, no_calls=self.no_calls, reads=self.ask_reads).alone
                else "order check" if worth_checking(text) else "refusal check" if maybe_no(text) else "")
        if skip in ("", "order check") and self._worth_reading(text, len(self.history)):
            self._start_reading(text)
            skip = "reading the message"
        if skip:
            self._prefetch_skip = skip
            return
        lang_note = self._language_preview(text)
        if lang_note is False:
            self._prefetch_skip = "language switch"
            return
        self._prefetch_skip = ""
        self._use_newer_notes()
        mood, _ = self._next_mood(text)
        no_calls = NO_CALLS_NOTE if self.no_calls or asked_no_calls(text) else None
        notes = self._turn_notes(text, MOOD_NOTES.get(mood) if mood else None, no_calls, lang_note)
        self._drop_prefetch("replaced")
        pf = _Prefetch(_turn_key(text), len(self.history), tuple(notes))
        messages = self._messages([*self.history, {"role": "user", "content": text}], notes)
        pf.task = asyncio.get_running_loop().create_task(pf.run(messages, self.cache_key))
        self._prefetch = pf


def recording_abs_path(rel: str | None) -> Path | None:
    if not rel:
        return None
    base = settings.recordings_dir.resolve()
    p = (settings.recordings_dir.parent / rel).resolve()
    if not p.is_relative_to(base):  # never serve or delete files outside the recordings folder
        return None
    return p if p.exists() else None
