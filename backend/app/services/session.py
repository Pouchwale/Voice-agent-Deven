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
from .endings import (Ending, asked_no_calls, no_calls_if, asks_anything_else, bye_to_somebody_else, is_goodbye, may_end, maybe_no, not_now,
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
from .session_plan import (Meant, Pressed, _CAN_YOU_HEAR, all_of_it, answer_kind, call_plan, drug_refused,
    later_lines, nothing_to_ask, pressed, read_first, refusal_reply, their_products, told_already, wants_now)
from .session_rules import (ANYTHING_ELSE_WORDS, _ABOUT_KIT, _ABOUT_NEXT_STEP, _BARE_THANKS, _CLOSES, _DAYS_SAID,
    _FOR_A_POUCH, _OFFERS_KIT, _OUR_TEAM, _REACHES_THEM, _ReplyRules, _SAID_NEXT_STEP, _SAMPLE, _SORRY, _WILL, _WOW,
    _asks, _when_said, breaks_refusal, call_ending, gives_next_step, no_wow, not_needed, sorry_once)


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


class CallSession:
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
        # lines whose number was read twice (_check_order), by (their line, what Heer had said before it)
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
        bus.publish({"type": "call.state", "uuid": self.uuid, "state": state})
        await self.t.send_event({"type": "state", "state": state})

    async def _emit_transcript(self, role: str, text: str, final: bool, interrupted: bool = False) -> None:
        ev = {"role": role, "text": text, "final": final, "offset_ms": self.offset_ms()}
        if interrupted:
            ev["interrupted"] = True
        bus.publish({"type": "transcript", "uuid": self.uuid, **ev})
        await self.t.send_event({"type": "transcript", **ev})

    # ------------------------------------------------------------------ run
    async def run(self) -> None:
        metering.attach(self.meter)  # every task the call starts from here on records for it
        log.info("session %s start (%s)", self.uuid, self.t.channel)
        await self._set_state("connecting")
        self.stt = RealtimeSTT(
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
            asyncio.create_task(warmup()),  # open the OpenAI connection before the first reply...
            asyncio.create_task(warmup()),  # ...and a second one, so the call notes never make a reply wait for its own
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
            "error": ERROR_LINE,
            "hello_reply": HELLO_REPLY["hindi"],
            "hear_you": HEAR_YOU_REPLY["hindi"],
            "line_back": LINE_BACK,
            "opening_reply": OPENING_REPLY["inbound" if self.direction == "inbound" else "outbound"],
        }
        for i, w in enumerate(CHECK_IN_LINES["hindi"]):
            texts[f"check_in_hindi_{i}"] = w
        if self.cfg.get("listening_sounds", True):
            for i, w in enumerate(LISTENING_SOUNDS["hindi"]):
                texts[f"listen_{i}"] = w
        for i, (word, said) in enumerate(steady_voice.filler_lines(self.cfg).items()):
            texts[f"filler_{i}"] = said
            self._filler_texts[f"filler_{i}"] = word

        await self._build_clips(texts, self.cfg)

    async def _build_clips(self, texts: dict[str, str], cfg: dict) -> None:
        def too_long(key: str, pcm: bytes) -> bool:
            """A filler plays before the real answer: a long one would hold it up."""
            return key.startswith(("filler_", "en_filler_")) and len(pcm) / 2 / self.t.out_rate > FILLER_MAX_SEC

        async def one(key: str, text: str) -> None:
            if not text.strip() or key in self.clips:
                return
            try:
                pcm = self.steady.get(text) if cfg is self.cfg else None
                pcm = pcm or await tts_rest(text, cfg, self.t.out_rate)
                if too_long(key, pcm):  # one fresh take: most are under 2 s
                    forget_clip(text, cfg, self.t.out_rate)
                    pcm = await tts_rest(text, cfg, self.t.out_rate)
                if not pcm:
                    log.warning("clip %s came back silent: not used", key)
                    return
                if too_long(key, pcm):
                    forget_clip(text, cfg, self.t.out_rate)  # so the next call tries again
                    log.warning("filler %s came back %.1f s long: not used", key, len(pcm) / 2 / self.t.out_rate)
                    return
                # listening sounds are said softly, under the customer's voice
                self.clips[key] = scale_volume(pcm, LISTENING_VOLUME) if "listen_" in key else pcm
            except Exception as e:  # noqa: BLE001
                log.warning("clip %s failed: %s", key, e)

        await asyncio.gather(*(one(k, v) for k, v in texts.items()))

    async def _prepare_english_clips(self) -> None:
        """The English call's fixed lines, fillers and listening sounds, built when the call switches."""
        texts = {f"en_{k}": fill_template(v, self.cfg, self.lead) for k, v in ENGLISH_LINES.items()}
        texts.update({f"check_in_english_{i}": w for i, w in enumerate(CHECK_IN_LINES["english"])})
        if self.cfg.get("fillers_enabled", True):
            for i, w in enumerate(ENGLISH_FILLERS):
                texts[f"en_filler_{i}"] = w + "."
                self._filler_texts[f"en_filler_{i}"] = w
        if self.cfg.get("listening_sounds", True):
            for i, w in enumerate(LISTENING_SOUNDS["english"]):
                texts[f"en_listen_{i}"] = w
        await self._build_clips(texts, english_voice_cfg(self.cfg))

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
        log.info("session %s language -> %s%s", self.uuid, lang or "default", " (auto)" if self._lang_auto else "")
        self.tts_cfg = english_voice_cfg(self.cfg) if self.english else self.cfg
        self._refresh_spare_tts()
        if self.english:
            spawn(self._prepare_english_clips())

    def _update_language(self, user_text: str) -> str | None:
        """Track the language the customer wants; returns the note for this reply (None = default rules)."""
        asked = language_request(user_text)
        if asked:
            self._set_language(asked, auto=False)
        elif spoke_english(user_text):
            self._english_streak += 1
            if self.language_pref is None and self._english_streak >= 2:
                self._set_language("english", auto=True)  # two English turns in a row: they prefer English
        else:
            if spoke_hindi(user_text):
                self._english_streak = 0
                if self._lang_auto:
                    self._set_language(None, auto=False)  # back to Hindi on their own: follow them
        if self.english:
            return ENGLISH_AUTO_NOTE if self._lang_auto else ENGLISH_PREFERRED_NOTE
        if self.language_pref != "hindi" and spoke_english(user_text):
            return ENGLISH_TURN_NOTE
        return None

    def _system_line(self, key: str) -> tuple[str, str]:
        """(clip key, text) of a fixed line ("silence_prompt", "silence_goodbye", "closing", "error", "line_back") in
        the call's language."""
        if self.english:
            en_key = "inbound_closing" if key == "closing" and self.direction == "inbound" else key
            return f"en_{en_key}", fill_template(ENGLISH_LINES.get(en_key, ""), self.cfg, self.lead)
        texts = {
            "silence_prompt": self._cfg_line("silence_prompt_text"),
            "silence_goodbye": self._cfg_line("silence_goodbye_text"),
            "closing": self._closing_text(),
            "error": ERROR_LINE,
            "line_back": LINE_BACK,
        }
        return key, texts.get(key, "")

    # ------------------------------------------------------------------ mood
    def _next_mood(self, user_text: str) -> tuple[str | None, int]:
        """The customer's mood after this turn (and the count of one- or two-word answers in a row)."""
        if not self.cfg.get("mood_matching", True):
            return None, 0
        found = detect_mood(user_text)
        short = self._short_answers + 1 if len(_norm_words(user_text)) <= 2 else 0
        mood = self.mood
        if found == "friendly":
            mood = "friendly"
        elif found in ("irritated", "busy"):
            if not (mood == "irritated" and found == "busy"):  # irritated outranks busy
                mood = found
        elif mood in ("busy", "irritated") and (asks_for_info(user_text) or talks_on(user_text, self._last_agent_text())):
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
            log.info("session %s mood -> %s", self.uuid, self.mood or "neutral")
        return MOOD_NOTES.get(self.mood) if self.mood else None

    def _language_preview(self, text: str) -> str | None | bool:
        """The language note _update_language would return for `text`, without changing anything; False when
        this turn would switch the call's language (then nothing is prepared ahead)."""
        if language_request(text):
            return False
        if spoke_english(text) and self.language_pref is None and self._english_streak + 1 >= 2:
            return False
        if self._lang_auto and spoke_hindi(text):
            return False
        if self.english:
            return ENGLISH_AUTO_NOTE if self._lang_auto else ENGLISH_PREFERRED_NOTE
        if self.language_pref != "hindi" and spoke_english(text):
            return ENGLISH_TURN_NOTE
        return None

    def _messages(self, history: list[dict], notes: list[str]) -> list[dict]:
        """What the LLM sees: the cached static prompt, the call's details, the whole conversation so far, then this
        turn's notes (mood first, language and answer-then-wait last: the last word is the strongest). The whole call:
        with only the last 24 messages, call 82 (8 min, 2026-11-24) asked again after 5 minutes for the product,
        the pouch type and the variants the customer had given in its first minute."""
        return [{"role": "system", "content": self.system_prompt},
                {"role": "system", "content": self.lead_prompt}, *history[-MAX_HISTORY_MESSAGES:],
                *({"role": "system", "content": n} for n in notes)]

    def _turn_notes(self, text: str, mood: str | None, no_calls: str | None, language: str | None,
                    upto: int | None = None) -> list[str]:
        """This turn's notes. A customer who asked for something gets the answer-then-wait note (or, for what only a
        person can commit to, the hand-over note), last. What they
        ask about is not their company name, even when it says "आपके brand का नाम क्या है". Words that were probably
        misheard are asked about first. What they ask for the third time is left out (pressing)."""
        misheard = misheard_note(text)
        last = self._last_agent_text(upto)
        open_q = open_question(self) if settings.ledger_policy else None  # roadmap E (off: None)
        drug = drug_refused(self.history[:upto], text, getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS,
                            getattr(self, "notes", call_memory.EMPTY))
        meant = getattr(self, "meant", None)
        press = Pressed() if drug is not None else pressed(
            self.history[:upto], text, getattr(self, "notes", call_memory.EMPTY), no_calls=bool(no_calls),
            reads=getattr(self, "ask_reads", None), meant=meant)
        if read_later(self.history[:upto], text, later_lines(meant)) and not no_calls:
            mood = MOOD_NOTES["busy"]
        q = press.rest if press.answer else text  # what this reply answers
        asked = (reading_decides(self, text, "asks", asks_for_info(q)) if q == text else asks_for_info(q)) and not \
            pressing.asks_what_we_need(q)  # (her next question answers that one; roadmap C: the reading, switch on)
        # ("आपके brand का नाम क्या है?" asks for ours, also right after she asked for theirs)
        company = None if asks_our_name(text) and not call_memory.introduces(text) else (
            company_name_note(text, last, asked=asked) or supplier_name_note(text, last, asked=asked))
        cut = getattr(self, "_cut_answer", None)
        cut = cut_answer_note(cut["heard"], cut["rest"]) if cut and finish_cut_answer(text, cut["rest"]) else None
        can_call = not misheard and not no_calls and not asked_no_calls(text) and drug is None
        # a time stands when it answers "when should we call" or comes with asking for a call
        time_agreed = can_call and says_a_time(text) and (
            wants_our_expert(text) or asks_for_a_call(text)
            or ("?" in last and any(w in last.lower() for w in ("time", "टाइम", "समय", "कब"))))
        wait = None
        if wants_to_end_call(text):
            wait = HANG_UP_NOTE
        elif is_cut_off(text):
            wait = CUT_OFF_NOTE
        elif asks_to_delete(text) and not misheard:
            wait = DELETE_REQUEST_NOTE
        elif wants_to_speak(text):
            wait = LET_THEM_TALK_NOTE
        elif time_agreed:
            wait = TIME_AGREED_NOTE
        elif can_call and wants_our_expert(text):
            wait = EXPERT_CALL_NOTE
        elif asked and not misheard:
            # the design / what-we-make answers come from the Knowledge base: with that section emptied, a person answers
            cfg = getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS
            knows_gst = any(_GST.search(section_text(cfg, key)) for key in BUSINESS_KEYS)
            wait = (SMELL_NOTE if about_smell(q)
                    else GST_EXPERT_NOTE if asks_gst_detail(q)
                    else HAND_OVER_NOTE if needs_expert(q) or (asks_gst(q) and not knows_gst)
                    else OWN_ANSWER_NOTE if pushes_back_on_team(q)
                    else GST_NOTE if asks_gst(q)
                    else DEADLINE_NOTE if asks_if_by_then(q) and section_text(cfg, "kb_delivery")
                    else COLOUR_NOTE if asks_colour_match(q) and "as close as possible" in
                    section_text(cfg, "kb_products").lower()
                    else COMPANY_INTRO_NOTE if asks_which_company(q)
                    else OUR_NAME_NOTE if asks_our_name(q)
                    else location_note(self.history, upto, cfg) if asks_our_location(q)
                    else visit_note(cfg) if asks_visit(q)
                    else NUMBER_SOURCE_NOTE if asks_number_source(q) and "where we got their number" in
                    section_text(cfg, "kb_boundaries").lower()
                    else AI_QUESTION_NOTE if asks_if_ai(q)
                    else ORDER_STATUS_NOTE if asks_order_status(q)
                    else TEAM_WHEN_NOTE if asks_when_team(q)
                    else PRINT_TECH_NOTE if asks_print_tech(q) and "hybrid led" in section_text(cfg, "kb_products").lower()
                    else COMPANY_INTRO_NOTE if asks_about_our_company(q)
                    else (DESIGN_NOTE if section_text(cfg, "kb_design") else HAND_OVER_NOTE) if asks_if_we_design(q)
                    else (NO_DESIGN_NOTE if section_text(cfg, "kb_design") else HAND_OVER_NOTE) if has_no_design(q)
                    else (WHAT_WE_MAKE_NOTE if section_text(cfg, "kb_company") else HAND_OVER_NOTE)
                    if asks_what_we_make(q) else ANSWER_THEN_WAIT_NOTE)
        smell = SMELL_SAID_NOTE if wait is None and not misheard and about_smell(text) else None
        # how many pieces and which pouch type: what the rules say about them is decided here, not by the model
        before = self.history[:upto]
        may_offer_kit = (not no_calls and not asked_no_calls(text) and not _refused_product(before, text)
                         and drug is None)
        english = language in (ENGLISH_AUTO_NOTE, ENGLISH_PREFERRED_NOTE, ENGLISH_TURN_NOTE)
        qty = None if drug is not None else order_note(
            before, text, getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS,
            kit=may_offer_kit, english=english, reads=getattr(self, "order_reads", None))
        if (not misheard and may_offer_kit and wait in (None, ANSWER_THEN_WAIT_NOTE) and unsure_of_the_type(text, last)
                and not kit_was_offered(before)):
            wait = KIT_HELP_ANSWER_NOTE if asked else KIT_HELP_NOTE
        told = None
        if (not misheard and not no_calls and wait not in (HANG_UP_NOTE, CUT_OFF_NOTE, DELETE_REQUEST_NOTE)
                and reading_decides(self, text, "told", told_already(before, text, meant))):
            told = TOLD_YOU_NOTE
            if mood == MOOD_NOTES["irritated"]:
                mood = None  # it would have her say sorry for the call and end it
            if wait == ANSWER_THEN_WAIT_NOTE:
                wait = None  # "कितनी बार बताऊँ" asks nothing (and TOLD_YOU_NOTE covers a real question)
        explain = DETAIL_NOTE if wait == ANSWER_THEN_WAIT_NOTE and wants_detail(q) else None
        # she has told them the area: a question about the place in words the patterns don't know gets the exact one
        cfg = getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS
        address = (exact_address(cfg) if wait == ANSWER_THEN_WAIT_NOTE and area_told(self.history[:upto])
                   and not place_told(self.history[:upto]) else "")
        near = where_next_note(address) if address else None
        needs = None
        # (her next question waits when she had asked none: she only says that again)
        say_again = SAY_AGAIN_NOTE if (wait is None and not misheard and not no_calls and drug is None and told is None
                                       and last and reading_decides(self, text, "cant_hear", didnt_get_it(text))) else None
        known, understood_first = None, False
        if wait not in (HANG_UP_NOTE, CUT_OFF_NOTE, DELETE_REQUEST_NOTE) and not no_calls:
            cfg = getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS
            settled = call_plan(before, text, cfg, getattr(self, "notes", call_memory.EMPTY),
                                getattr(self, "order_reads", None))
            if drug is not None or press.quiet:
                settled = nothing_to_ask(settled)
            self._plan = settled  # (roadmap D1: what the call's state is checked against, in shadow)
            ending = call_ending(before, text, settled, getattr(self, "end_reads", {}).get((text, last)), meant)
            if ending.ok and ending.why in _CLOSES and wait in (None, ANSWER_THEN_WAIT_NOTE, KIT_HELP_NOTE):
                wait, qty = GOODBYE_NOTE.format(why=_CLOSES[ending.why]), None
            else:
                if (wait is None and not ending.ok and settled.next is None and only_agrees(text)
                        and (asks_anything_else(last) or not last.rstrip().endswith(("?", "？")))
                        and any(m.get("role") == "assistant" and _SAID_NEXT_STEP.search(str(m.get("content") or ""))
                                for m in before)):
                    wait = JUST_OK_NOTE
                # her next question is left out when this reply shouldn't ask one: an answer to theirs, a customer who
                # can't talk now or is annoyed, a line that may end the call
                ask = ((told is not None or not asked) and wait is None and not ending.ok
                       and (say_again is None or "?" in last or "？" in last)
                       and not not_now(before, text, later_lines(meant))
                       and wants_now(before, text, meant) not in ("no", "no_calls")
                       and mood not in (MOOD_NOTES["busy"], MOOD_NOTES["irritated"])
                       and not press.again and not pressing.tired_of_questions(text) and open_q is None)
                if ask and told is None and say_again is None and answer_kind(text) == "full":
                    needs = THEIR_LINE_NOTE  # nothing in its words says so, but it may need an answer first
                known = call_memory.memory_note(settled, cfg, english, may_ask=ask, asked_anything_else=any(
                    m.get("role") == "assistant" and asks_anything_else(str(m.get("content") or "")) for m in before))
        if drug is not None:
            known = REFUSED_NOTE.format(drug=drug.english)
        if not misheard and not no_calls and drug is None and told is None and mood != MOOD_NOTES["irritated"]:
            got = all_of_it(text, before, getattr(self, "notes", call_memory.EMPTY),
                            getattr(self, "cfg", None) or agent_config.DEFAULT_AGENT_SETTINGS, english)
            if got and wait in (None, ANSWER_THEN_WAIT_NOTE, HAND_OVER_NOTE, DEADLINE_NOTE):
                known = f"{known}\n\n{got}" if known else got
                if wait is not None:
                    understood_first = True
        place = None if misheard else kit_place(text)
        where = kit_place_note(*place) if place else None
        # (only when another note, full of Hindi examples, would otherwise come after the language note)
        last_words = ENGLISH_LAST_NOTE if english and (cut or told or say_again or needs or wait or smell) else None
        # the last word is the strongest: with the language alone there, she asked a question after every answer
        if last_words and wait == ANSWER_THEN_WAIT_NOTE:
            last_words += ENGLISH_ANSWER_WAIT
        elif last_words and wait and "NOT contain a question mark" in wait:
            last_words += ENGLISH_NO_QUESTION
        if understood_first:
            wait += UNDERSTOOD_FIRST
        again = pressed_note(press.again, press.rest) if press.answer else None
        if again:
            told = None  # ("मैंने सब बता दिया, rate बताओ, और zip लगेगी?": no sorry and no question, only the zip)
        pending = PENDING_QUESTION_NOTE.format(question=open_q.text) if open_q is not None else None
        # SUPER S1-4 (OBJECTION_POLICY, off): the pushback the message reading found, with the team's own answer to it
        pushback = (objection_note(self, text, english) if settings.objection_policy and not no_calls and drug is None
                    and not misheard and wait not in (HANG_UP_NOTE, CUT_OFF_NOTE, DELETE_REQUEST_NOTE) else None)
        return [n for n in (mood, no_calls, misheard, known, pending, company, qty, where, smell, language, cut, told,
                            say_again, needs, near, pushback, wait, explain, again, last_words) if n]

    # ------------------------------------------------------------------ the whole message, before she answers it
    def _worth_reading(self, text: str, upto: int) -> bool:
        return settings.openai_ready and read_first(self.history[:upto], text, self.cfg, self._newer_notes or self.notes,
                                                    self.order_reads)

    def _start_reading(self, text: str) -> None:
        """They just stopped talking: read their message while speech recognition is still finishing."""
        key = " ".join(content_words(_turn_key(text)))
        reading = self._reading
        if reading is not None:
            if reading[:2] == (key, len(self.history)):
                return
            reading[2].cancel()
        self._reading = (key, len(self.history), asyncio.get_running_loop().create_task(
            line_reader.read(list(self.history), text, self.cfg, kind=answer_kind)))

    async def _read_message(self, text: str, upto: int) -> call_memory.Memory | None:
        """What their message tells, read before she answers: the reading that has already started, when it is of the
        same words, else a new one. None: not worth it, a failure or no answer in time (the word patterns decide)."""
        reading, self._reading = self._reading, None
        if not self._worth_reading(text, upto):
            if reading is not None:
                reading[2].cancel()
            return None
        started, last = time.monotonic(), self._last_agent_text(upto)
        if reading is not None and reading[:2] == (" ".join(content_words(_turn_key(text))), upto):
            task, early = reading[2], True
        else:
            if reading is not None:
                reading[2].cancel()
            task, early = asyncio.get_running_loop().create_task(
                line_reader.read(self.history[:upto], text, self.cfg, kind=answer_kind)), False
        try:
            in_time = await self._in_time(task)
        except asyncio.CancelledError:
            task.cancel()  # her reply was cut off or taken back
            raise
        if not in_time:
            log.info("message read on %s: not in time (%.2f s), it counts from her next reply on", self.uuid,
                     time.monotonic() - started)
            spawn(self._keep_late_reading(task, text, last))
            return None
        got = task.result()
        log.info("message read on %s, waited %.2f s%s: %s, products %d, wants %s", self.uuid, time.monotonic() - started,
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
            if now - start >= READ_MAX_SEC or (begun and now - begun >= READ_GRACE_SEC):
                break
        return reading.done()

    async def _keep_late_reading(self, reading: asyncio.Task, text: str, last: str) -> None:
        got = await reading
        if got is None or self.ending:
            return
        log.info("late reading on %s: %s, products %d, wants %s", self.uuid, sorted(got.topics), len(got.items),
                 got.wants or "talk")
        if got.wants:
            self.meant[(text, last)] = got.wants
        self._newer_notes = call_memory.merge(self._newer_notes or self.notes, got)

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

    async def _check_order(self, text: str, upto: int) -> None:
        """Read this line a second time when a number in it can decide what she may say (about 1 line in 40): which of the
        numbers the code found is their order, and which type they want (order_reader). What the two readings say
        together is kept for the rest of the call. Nothing to check, a failure or no answer in time: the patterns decide."""
        last = self._last_agent_text(upto)
        if (text, last) in self.order_reads or not worth_checking(text) or not settings.openai_ready:
            return
        numbers = list(numbers_said(text))
        started = time.monotonic()
        answer = await order_reader.ask(self.history[:upto], text, numbers)
        if answer is None:
            return
        read = combine(text, last, answer.number, answer.type)
        self.order_reads[(text, last)] = read
        log.info("order check on %s in %.2f s: pieces %s, unclear %s, type %s", self.uuid, time.monotonic() - started,
                 tuple(read.pieces) if read.pieces else None, tuple(read.unclear) if read.unclear else None, answer.type)

    async def _check_refusal(self, text: str, upto: int) -> None:
        """A line that may turn the whole thing down, in words the patterns aren't sure about (endings.maybe_no, about 1
        real line in 1,000) or as line_reader read it, is read once by the AI before she answers: yes gets her goodbye,
        anything else goes on."""
        key = (text, self._last_agent_text(upto))
        if (key not in self.end_reads and settings.openai_ready
                and (maybe_no(text) or self.meant.get(key) in ("no", "no_calls"))):
            self.end_reads[key] = await end_reader.ask(self.history[:upto], text)
            log.info("session %s: refusal check: %s", self.uuid, self.end_reads[key])

    async def _check_asks(self, text: str, upto: int) -> None:
        """Read the lines that may ask for the rate, a date or a number in words the patterns don't know, only when they
        can make this the third ask (about once in twelve real calls)."""
        lines = pressing.to_read(self.history[:upto], text, self.ask_reads) if settings.openai_ready else []
        if not lines:
            return
        started = time.monotonic()
        found = await ask_reader.ask(self.history[:upto], text, lines)
        log.info("session %s: %d lines read for what they ask, in %.2f s: %s", self.uuid, len(lines),
                 time.monotonic() - started, None if found is None else [sorted(x) for x in found.values()])
        self.ask_reads |= found or {}

    def _last_agent_text(self, upto: int | None = None) -> str:
        """What the agent said last, before history[upto] (default: the whole history)."""
        for m in reversed(self.history[:upto]):
            if m.get("role") == "assistant":
                return str(m.get("content") or "")
        return ""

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
        final = _turn_key(user_text)
        same = (pf.key == final or content_words(pf.key) == content_words(final)
                or (settings.early_reply_v2 and early_reply.same_words(pf.key, user_text)))  # B2: in either script
        if not same:  # logged to tune matching later (local log only)
            self._turn_early = "words differ"
            log.info("early reply not used on %s: final words differ (%r vs %r)", self.uuid, pf.key, final)
        elif pf.history_len != history_len:
            self._turn_early = "conversation moved on"
        elif pf.notes != tuple(notes):
            self._turn_early = "notes differ"
            log.info("early reply not used on %s: notes differ (early %s / final %s)", self.uuid,
                     [n[:40] for n in pf.notes if n not in notes], [n[:40] for n in notes if n not in pf.notes])
        elif pf.error is not None:
            self._turn_early = "failed"
        elif pf.ahead:
            self._turn_early = "written during the check"
            return pf
        else:
            self.prefetch_used += 1
            self._turn_early = "used"
            log.info("early reply used on %s (started %.0f ms before the final transcript)", self.uuid,
                     (time.monotonic() - pf.started) * 1000)
            return pf
        pf.cancel()
        return None

    # ------------------------------------------------------------------ quick replies
    def _repeated_hello(self, text: str, now: float) -> bool:
        """Another plain "Hello" right after we answered one: the same check (STT often splits "Hello?
        Hello?" in two). It neither interrupts our answer nor gets a second one."""
        return (bool(self._quick_replies) and now - self._quick_replies[-1] < QUICK_REPLY_ECHO_SEC
                and hello_check(text) == "hello")

    def _try_quick_reply(self, text: str, now: float) -> bool:
        """"Hello? Hello?" / "are you there?" / "can you hear me?" mid-call: answer at once with a ready clip
        ("जी, मेरी आवाज़ आ रही है?") instead of the LLM carrying on with the script."""
        if (not self.greeted or self.greeting_playing or self.pending_user or self.agent_audible()
                or self.responding()):
            return False
        kind = hello_check(text)
        if kind is None or sum(1 for t in self._quick_replies if now - t < 30) >= QUICK_REPLY_LIMIT:
            return False
        self._quick_replies.append(now)
        self.quick_replies += 1
        self._drop_prefetch("quick reply")
        lang = "english" if self.english else "hindi"
        reply = (HEAR_YOU_REPLY if kind == "hear_me" else HELLO_REPLY)[lang]
        key = ("en_" if self.english else "") + ("hear_you" if kind == "hear_me" else "hello_reply")
        if kind == "hello" and not self.turns and not self.english and not self._opened:
            key, reply = self._opening_line()
        log.info("quick reply on %s (%s): %s", self.uuid, kind, reply)
        self.history.append({"role": "user", "content": text})
        self._respond_task = asyncio.get_running_loop().create_task(self._speak_system(key, reply))
        return True

    def _opening_line(self) -> tuple[str, str]:
        """(clip key, text) for "Hello?" (or nothing clear) as the first thing after her greeting; said once a call."""
        self._opened = True
        self._opening_wait = False
        return "opening_reply", OPENING_REPLY["inbound" if self.direction == "inbound" else "outbound"]

    # ------------------------------------------------------------------ background voices
    def _filter_on(self) -> bool:
        return bool(settings.background_voice_filter) and self.t.channel == "phone"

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
        floor = max(VOICED_RMS, int(self.vad.noise_floor * 2))
        for since in (self._words_since(now), max(now - VOICE_BEFORE_SEC, self._last_final_at)):
            voiced = sorted(r for t, r in self._frame_levels if t >= since and r > floor)
            if len(voiced) >= 3:
                return voiced[int(0.75 * (len(voiced) - 1))]
        same_words = now - self._last_final_at < SAME_BREATH_SEC and self._turn_first_audio < self._last_final_at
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
        for since in (self._words_since(now), max(now - VOICE_BEFORE_SEC, self._last_final_at)):
            level = voice_level(self._frame_levels, since, noise, min_rms=VOICED_RMS)
            if level is not None:
                return level
        same_words = now - self._last_final_at < SAME_BREATH_SEC and self._turn_first_audio < self._last_final_at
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
        if len(self.discards) < MAX_DISCARDS_KEPT:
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

    def _shadow_read(self, text: str, upto: int) -> None:
        """Roadmap C (switch MESSAGE_READING): one AI reading of this message, in the background, beside the word rules.
        The checked reading and where it differs from the rules are kept with the message (call_state.Owner.readings);
        the question ledger takes its questions from it. Never waited for, so nothing she says changes."""
        hearing_only = (not settings.message_reading and settings.reading_cant_hear
                        and not any(getattr(settings, READING_SWITCHES[k]) for k in ("asks", "told", "no_calls")))
        if not (settings.message_reading or reading_switched_on() or settings.objection_policy):
            return
        hearing_only = hearing_only and not settings.objection_policy  # (S1-4 reads every message)
        if hearing_only and not message_reading.may_be_about_hearing(text):
            return  # roadmap B3 alone: the broad pre-check keeps the cost to lines that may be about hearing
        line = answering_line(self)
        if line is None:
            return
        before = list(self.history[:upto])
        to_line = call_state_mod._history_lines(self)  # the customer's earlier messages, by their message id
        numbers = [to_line.get(k, k) for k in range(1, sum(m.get("role") == "user" for m in before) + 1)]
        cfg = self.cfg

        async def run() -> None:
            got = await message_reading.read(before, text, cfg, earlier=numbers)
            entry: dict[str, Any] = {"text": text, "reading": got.to_dict() if got is not None else None}
            if got is not None:
                with contextlib.suppress(Exception):
                    entry["differs"] = message_reading.compare(got, message_reading.rules_view(before, text))
            self.owned.readings[line] = entry

        task = asyncio.create_task(run())
        self._reading_tasks.add(task)
        task.add_done_callback(self._reading_tasks.discard)
        self._reading_now = (text, task, time.monotonic())

    async def _wait_for_reading(self, text: str) -> None:
        """Roadmap C cut-over: with a decision switch on, her reply waits for this message's reading, at most
        READING_DECIDES_SEC from when it started (then the word rules decide). How long it waited is kept."""
        now = getattr(self, "_reading_now", None)
        if not (reading_switched_on() or settings.objection_policy) or now is None or now[0] != text:
            return
        _, task, started = now
        left = READING_DECIDES_SEC - (time.monotonic() - started)
        if not task.done() and left > 0:
            await asyncio.wait({task}, timeout=left)
        entry = next((e for e in self.owned.readings.values() if e.get("text") == text), None)
        if entry is not None:
            entry["waited_ms"] = int((time.monotonic() - started) * 1000)

    def _shadow_state(self) -> None:
        """Roadmap D1: the call's typed state, rebuilt and compared with the plan the call used. Shadow only: nothing
        reads it to decide anything, and a failure here never touches the call."""
        if not settings.call_state_v1:
            return
        try:
            self.call_state = call_state_mod.project(self)
            diff = call_state_mod.difference(self.call_state)
            if diff is not None:
                self.state_differences.append({"turn": self.call_state.turn, **diff})
        except Exception:  # noqa: BLE001
            log.exception("session %s: the call state was not built", self.uuid)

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
        return voiced_share(pcm, self.t.in_rate) if pcm else (0.0, 0)

    def _no_voice(self, now: float) -> tuple[bool, float]:
        """True when the transcript arriving now has no human voice behind it (see NO_VOICE_SHARE)."""
        if not self._filter_on():
            return False, 0.0
        share, active = self._voice_behind(now)
        return active >= NO_VOICE_MIN_FRAMES and share <= NO_VOICE_SHARE, share

    def _is_background(self, level: int) -> bool:
        """Near-silent: a TV far away, a whisper across the room. Only this is never answered.

        Measured on two live calls, customers' real answers and people talking near them overlap in
        loudness (a quiet customer: 1370 median, background talk: 1480), so ordinary loudness can't tell
        them apart. Unclear words are answered with a polite "could you repeat that?" instead (prompt).
        """
        return self._filter_on() and level < settings.min_voice_level

    def _too_far_to_barge(self, now: float) -> bool:
        """Cutting the agent off mid-sentence needs speech about as loud as this customer usually is (before
        we have heard them: clearly loud speech). A quiet voice that can't interrupt loses nothing: its words
        are answered as soon as the agent's sentence ends."""
        if not self._filter_on():
            return False
        ref = self._voice_ref()
        need = ref * settings.near_field_ratio if ref is not None else settings.first_barge_level
        return self._voice_level(now) < max(settings.min_voice_level, need)

    # ------------------------------------------------------------------ greeting
    async def _greet(self) -> None:
        # Inbound: the caller already waits for us, so the short "hello" window starts now and overlaps the
        # greeting synthesis. Outbound: the customer gets the full window after it (they often say "Hello?").
        inbound_deadline = time.monotonic() + INBOUND_HELLO_WAIT_SEC if self.direction == "inbound" else None
        try:
            if self.greeting_pcm is None and self.greeting_text:
                self.greeting_pcm = await tts_rest(self.greeting_text, self.cfg, self.t.out_rate)
        except Exception as e:  # noqa: BLE001
            # The customer would hear silence: end now instead of logging a greeting nobody heard.
            self.failure = classify(e, "sarvam_tts")
            log.error("greeting TTS failed on %s: %s", self.uuid, e)
            await self.t.send_event({"type": "error", "detail": f"Voice (TTS) failed: {e}"})
            await self.end("error")
            return
        # Let the customer say "Hello?" first (common on Indian calls) — but don't wait long.
        await self._set_state("listening")
        deadline = inbound_deadline or time.monotonic() + HELLO_WAIT_SEC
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
            await self._play_pcm(self.greeting_pcm or b"", self._active_turn)
            self.history.append({"role": "assistant", "content": self.greeting_text})
            self.agent_words += len(self.greeting_text.split())
            self._agent_turn_db_id = await repo.run_db(repo.add_turn, self.call_id, "agent", self.greeting_text,
                                                       self.offset_ms())
            await self._emit_transcript("agent", self.greeting_text, True)
            await self._wait_playback(self._active_turn)
            self.greeting_playing = False
            self._greeting_end = time.monotonic()
            if not self.ending and self.state == "speaking":
                await self._after_agent_turn(end_call=False)

    # ------------------------------------------------------------------ audio in
    def on_user_audio(self, raw: bytes) -> None:
        if self.ending:
            return
        if self.stt:
            self.stt.send_audio(raw)
        pcm = self.t.user_pcm16(raw)
        self._recent_pcm.append((time.monotonic(), pcm))
        level = pcm_rms(pcm)
        self._frame_levels.append((time.monotonic(), level))
        self.noise_tracker.add(self._frame_levels[-1][0], level)
        voiced = level > max(VOICED_RMS, int(self.vad.noise_floor * 2))
        if voiced:
            self._last_voiced_at = time.monotonic()
        if self.phone_line is not None:
            down_for = self.phone_line.packet(time.monotonic(), quiet=not voiced, sound=level > 0)
            if down_for:
                self._line_is_back(down_for)
        rec = self._user_to_rec(pcm)
        self.recorder.add_user(rec)
        if bus.has_audio_listeners(self.uuid):
            bus.publish_audio(self.uuid, b"\x00" + rec)
        self._user_level = max(self._user_level * 0.6, rms_level(pcm))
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
                and not (self._last_partial and could_be_reaction(self._last_partial, greeting=self.agent_audible()))):
            self._barge_pending = True
            spawn(self.interrupt("speech_overlap"))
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
        log.warning("phone line back on %s after %.1f s", self.uuid, down_for)
        now = time.monotonic()
        self.user_speaking = False
        self.last_user_activity = now
        self.silence_stage = 0
        self._await_reaction = False
        if (down_for >= LINE_SORRY_SEC and self._line_sorries < MAX_LINE_SORRIES
                and self.greeted and not self.greeting_playing):
            self._line_back_at = now
        if self.stt:
            spawn(self.stt.check())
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
        if now - self._stt_speech_start_at < LISTEN_AFTER_SEC or now - self._last_listening_at < LISTEN_GAP_SEC:
            return
        if len(_norm_words(self._last_partial)) < 8:  # a real sentence, not a hesitant "हाँ... वो..."
            return
        if not LISTEN_PAUSE[0] <= now - self._last_voiced_at <= LISTEN_PAUSE[1]:
            return
        prefix = "en_listen_" if self.english else "listen_"
        keys = [k for k in self.clips if k.startswith(prefix)]
        if not keys:
            return
        self._last_listening_at = now
        self._listening_in_segment += 1
        key = random.choice(keys)
        words = LISTENING_SOUNDS["english" if self.english else "hindi"]
        n = int(key.rsplit("_", 1)[1])
        self._note_sound("while they talk", words[n] if n < len(words) else key)
        spawn(self._play_listening(self.clips[key]))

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
        if bus.has_audio_listeners(self.uuid):
            bus.publish_audio(self.uuid, b"\x01" + rec)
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
            named |= types_mentioned(said)
        return put_right(text, frozenset(named))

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
            words_now = _turn_key(" ".join([*self.pending_user, text]))
            v2 = settings.early_reply_v2  # roadmap B2 (services/early_reply.py)
            if pf is not None and not pf.ahead and pf.key != words_now:
                if not (v2 and early_reply.same_words(pf.key, words_now)):  # (the same words in the other script: kept)
                    self._drop_prefetch("words changed")
                    pf = None
            if v2 and pf is None and not self.user_speaking:
                self._maybe_prefetch()  # they have stopped: the early reply starts again from these newest words
            await self._emit_transcript("user", text, False)
            # a reaction ("अच्छा, ओह") or, while she is audibly talking, a "Hello?" never stops her (call 77)
            reaction = could_be_reaction(text, greeting=self.greeting_playing or not self.greeted or self.agent_audible())
            if (self._can_barge_in() and not reaction
                    and not self._too_far_to_barge(now) and not self._repeated_hello(text, now)):
                if not self.greeting_playing or (len(_norm_words(text)) >= 3 and wants_to_stop(text)):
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
                log.info("heard on %s: %r, put right: %r", self.uuid, heard, text)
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
                log.info("near-silent speech ignored on %s (level %d): %s", self.uuid, level2, text)
                await self._emit_transcript("user", f"(background voice, ignored) {text}", True)
                await self._answer_after_all(now)
                again = final_gate.say_again(self, len(_norm_words(text)))  # roadmap B4 (voice_gate_v1)
                if again:
                    line["say_again"] = True
                    self._respond_task = asyncio.get_running_loop().create_task(self._speak_system("say_again", again))
                return
            if noise:
                # loud, but nothing in it sounds like a voice: traffic or other noise the recogniser made a word of
                self.noise_ignored += 1
                self._line_is(line, "no_voice", text)
                self._note_discard("no voice", text, level2, share)
                log.info("no voice behind it on %s (%.0f%% voice-like): ignored as noise: %s", self.uuid, share * 100,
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
            spawn(repo.run_db(lambda said=text, at=self.offset_ms(), n=(line or {}).get("n"):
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
            if (self._said_over_greeting(began, now) and not clear_at_the_start(text)
                    and not is_backchannel(text, greeting=True)):  # (a "हाँ" in its last second is their answer)
                log.info("said over the greeting on %s, not clear: she waits for them: %s", self.uuid, text)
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
                                                                    or is_backchannel(text, greeting=True)))
        elif kind == "error":
            log.error("STT failure on %s: %s", self.uuid, data)
            await self.t.send_event({"type": "error", "detail": data.get("message", "STT error")})
            if self.stt and self.stt.failed:
                self.failure = classify(data, "sarvam_stt")
                await self._speak_clip_and_end("error", "error")

    async def _answer_after_all(self, now: float) -> None:
        """The sound that had stopped her reply was no words (noise, a voice far away, nothing at all). When she hadn't
        begun to say that reply, what it answered still waits for it: it is answered now."""
        unsaid, self._unsaid = self._unsaid, None
        if unsaid is None or now - unsaid[0] > ANSWER_AGAIN_SEC or self.ending:
            return
        prev = self._cancelled_reply
        if prev is not None and not prev.done():
            await asyncio.wait({prev}, timeout=1.0)
        asked = {"role": "user", "content": unsaid[1]}
        if (self.pending_user or self.responding() or self.agent_audible() or self.ending
                or not self.history or self.history[-1] != asked):
            return
        log.info("answering after all on %s: the sound that had stopped the reply was nothing", self.uuid)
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
        if (cut is None or cut["again"] or now - cut["at"] > FALSE_START_FINAL_SEC
                or cut["heard"] > FALSE_START_HEARD_SEC or not is_backchannel(text)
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
        log.info("false start on %s: %r came %.1f s into the agent's reply: not counted, the reply starts again",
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
        return (began or now - 1.0) < end - GREETING_TAIL_SEC

    def _is_ignorable_backchannel(self, text: str, now: float) -> bool:
        """A short acknowledgement said while the agent is talking is not a turn of its own.

        Exception: in the last second of the agent's audio it is usually the answer to the
        question being finished ("...बात कर सकते हैं?" -> "हाँ"), so it is answered after playback.
        """
        if not is_backchannel(text, greeting=not self.greeted or self.greeting_playing or self.agent_audible()):
            return False  # (while she is audibly talking, a "Hello?" is answered by her voice)
        if not self.greeted:
            return True  # "Hello?" before the greeting: the greeting is the answer
        if self.agent_audible():
            return self.play_until - now > 1.0
        return self.responding()  # agent is preparing a reply: "haan" adds nothing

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
            if sounds_unfinished(" ".join(self.pending_user)):
                # trailed off mid-thought ("...और"): give them a moment before jumping in. If they go on,
                # speech_start holds the reply below and their next final restarts this debounce.
                grace = time.monotonic() + (end_of_turn.grace(" ".join(self.pending_user)) if end_of_turn.on()
                                            else UNFINISHED_GRACE_SEC)  # (roadmap B5: by how it trails off)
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
        if not self.no_calls and asked_no_calls(user_text):
            self._flag("no_calls", True, "words")
            log.info("session %s: customer asked not to be called", self.uuid)
        if not self.deletion_request and asks_to_delete(user_text):
            self._flag("deletion", True, "words")
            log.info("session %s: customer asked us to delete their recording / number", self.uuid)
        self._shadow_read(user_text, history_len)  # roadmap C (switch MESSAGE_READING; off: nothing)
        no_calls_note = NO_CALLS_NOTE if self.no_calls else None
        prefetch: _Prefetch | None = None
        if not self._slow_voice and asks_to_slow_down(user_text):
            self._slow_voice = True  # this reply already slower: the ready socket was set up at the old pace
            log.info("session %s: asked to speak slower: slower voice for the rest of the call", self.uuid)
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
            drug = drug_refused(self.history[:history_len], user_text, self.cfg, self._newer_notes or self.notes)
            # our own line is the whole reply: nothing has to be read or waited for
            own_line = drug is None and pressed(self.history[:history_len], user_text, self._newer_notes or self.notes,
                                                no_calls=self.no_calls, reads=self.ask_reads).alone
            # fillers match the reply's language: none in front of a one-off English reply (the clips are Hindi),
            # English ones ("Hmm", "Right") once the call is in English
            if (self.cfg.get("fillers_enabled", True) and (language_note is None or self.english) and not own_line
                    and not ends_the_conversation(user_text, self._last_agent_text(history_len))):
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
                    no_calls_note = NO_CALLS_NOTE
                    log.info("session %s: customer asked not to be called (as the AI read it)", self.uuid)
            await self._wait_for_reading(user_text)  # roadmap C (a decision switch on; else nothing)
            if (not own_line and not self.no_calls and self.meant.get(key) == "no_calls"
                    and reading_decides(self, user_text, "no_calls", False)):
                self._flag("no_calls", True, "two_readings")  # roadmap C: the reading AND line_reader say so
                no_calls_note = NO_CALLS_NOTE
                log.info("session %s: customer asked not to be called (two readings agree)", self.uuid)
            if self._prefetch is None:  # (one that was started early keeps the notes it was written with)
                self._use_newer_notes()
            self._message_read = told is not None
            if told is not None:
                self.notes = call_memory.merge(self.notes, told)
                if self._newer_notes is not None:  # (they came during the checks: her next reply uses them)
                    self._newer_notes = call_memory.merge(self._newer_notes, told)
            notes = self._turn_notes(user_text, mood_note, no_calls_note, language_note, history_len)
            rules = self._reply_rules(user_text, history_len, notes, language_note)
            ours = refusal_reply(self.history[:history_len], user_text, rules.drug, rules.ending, rules.english)
            if ours:
                log.info("session %s: our own answer, we refuse packaging for %s", self.uuid, rules.drug.english)
            if rules.english and not self.english:
                tts.text_cfg = english_text_cfg(tts.cfg)
            if rules.press.alone:  # (also when _check_asks has just found the third ask)
                self._drop_prefetch("kept asking")
            prefetch = self._claim_prefetch(user_text, history_len, notes)  # started when they stopped talking
            messages = self._messages(self.history, notes)
            chunker = SentenceChunker()
            flat = ListFlattener()  # a list the model wrote anyway is said (and kept) as one short sentence
            first = True
            raw = ""
            ack = self._ack_key(user_text, rules)

            def her_first_words(part: str) -> str:
                """Without a filler that was just played, or the "अच्छा" that is about to be."""
                nonlocal ack
                if part and ack is not None and not ack_fits(part, rules.first):
                    ack = None
                if self._filler_played:
                    part = self._strip_leading_filler(part)
                return _OWN_ACK.sub("", unicodedata.normalize("NFC", part)) if ack is not None else part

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
                    sentence, ended = strip_end_token(sentence)
                    end_call |= ended
                    sentence = self._no_long_numbers(sentence)
                    sentence = self._real_kit_price(sentence, user_text, spoken)
                    sentence = self._guard(sentence, spoken, turn, notes)
                    sentence = self._no_repeat_pitch(sentence, user_text, spoken, history_len)
                    sentence = no_wow(sentence)
                    if rules.ending.unsure and is_goodbye(sentence, first_reply=rules.first):
                        await self._second_opinion(rules, user_text, history_len)
                    sentence = self._last_check(sentence, spoken, rules, turn)
                    if first:
                        sentence = her_first_words(sentence)
                    first = False if sentence else first
                    for part in self._her_questions(sentence, spoken, history_len):
                        spoken.append(part)
                        use_rest = await send(part)
            tail, ended = strip_end_token(chunker.flush())
            end_call |= ended or strip_end_token(raw)[1]
            tail = self._no_long_numbers(tail)
            tail = self._real_kit_price(tail, user_text, spoken)
            tail = self._guard(tail, spoken, turn, notes)
            tail = self._no_repeat_pitch(tail, user_text, spoken, history_len)
            tail = no_wow(tail)
            if rules.ending.unsure and (end_call or is_goodbye(tail, first_reply=rules.first)):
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
                log.info("session %s: they keep asking for %s: %s", self.uuid, ", ".join(sorted(rules.press.again)), step)
                self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": "kept_asking", "said": step, "spoken": line})
                end_call = end_call or step == "goodbye"
                for part in _her_sentences(line):
                    spoken.append(part)
                    use_rest = await send(part)
            else:
                line = rules.carry_on(spoken, raw)
                if line:
                    spoken.append(line)
                    use_rest = await send(line)
            if end_call and not rules.may_hang_up(spoken):
                log.info("session %s: call kept going (%s)", self.uuid, rules.ending.why)
                self.kept_going += 1
                end_call = False
            if not use_rest and connect_task.done() and not connect_task.exception():
                await tts.finish()
            # Socket died or stayed silent: replay exactly the sentences whose audio never arrived.
            missing = tts.unfinished_sentences if (tts.error or not tts.audio_bytes) else []
            if missing and turn == self._active_turn:
                log.warning("TTS stream failed on %s (%s); REST voice for %d sentence(s)",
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
            failure = e.failure if isinstance(e, ProviderFailure) else classify(e, "internal")
            self.failure = failure
            self._failures_in_a_row += 1
            log.exception("respond failed on %s: %s", self.uuid, failure.message)
            if failure.provider == "openai" and failure.stops_the_provider:
                preflight.ai_down(failure.message)  # no phone call is dialed until a person checks again
            await self.t.send_event({"type": "error", "detail": failure.message})
            if failure.stops_the_provider or self._failures_in_a_row >= MAX_FAILED_REPLIES:
                # nothing she says can work now (no credit, a rejected key), or it failed twice in a row: the
                # ready-made "line problem, our team will call you back" line (made at the start of the call) and the
                # end, instead of going half-silent or asking them to repeat again
                close_call = True
            elif not spoken:
                fallback = ENGLISH_LINES["cut"] if self.english else CUT_LINE
                spoken.append(fallback)
                with contextlib.suppress(Exception):
                    await self._play_rest(fallback, turn)
            elif settings.reply_repair:  # part of the reply was said, then it failed: no sentence left hanging
                repair = REPAIR_LINE_EN if self.english else REPAIR_LINE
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
                if len(self.speech_trace) < MAX_TRACE_KEPT:  # roadmap B1: where the time before this reply went
                    voice_end, speech_end, final_at = heard_after
                    self.speech_trace.append({
                        "turn": turn, "lines": list(lines), "cut": cut, "early": self._turn_early or None,
                        "voice_end_ms": self._ms(voice_end), "speech_end_ms": self._ms(speech_end),
                        "final_ms": self._ms(final_at), "start_ms": self._ms(self._turn_started_at),
                        "first_word_ms": self._ms(self._turn_first_word[0]),
                        "first_word_from": self._turn_first_word[1] or None, "filler_ms": self._ms(self._turn_filler_at),
                        "sent_ms": self._ms(self._turn_sent_at), "first_audio_ms": self._ms(self._turn_first_audio),
                        "heard_from_ms": self._ms(self._turn_heard_from), "heard_ms": heard, "latency_ms": latency,
                        "said": (said or "")[:MAX_SAID_KEPT]})  # (roadmap E: what she said, for the question ledger)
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
            log.error("%s on %s: ending the call politely", self.failure.message if self.failure else "failure",
                      self.uuid)
            spawn(self._speak_clip_and_end("error", "error"))  # its own task: this reply is finished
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
        except ProviderFailure:
            raise
        except Exception as e:  # noqa: BLE001
            raise ProviderFailure(classify(e, "openai")) from e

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
        filler_at, give_up_at = start + FIRST_TOKEN_SEC[0], start + FIRST_TOKEN_SEC[0] + FIRST_TOKEN_SEC[1]
        hedge_sec = min(HEDGE_SEC, FIRST_TOKEN_SEC[0])
        racing: list[tuple[_Prefetch, str]] = []
        requests = 0
        error: BaseException | None = None
        winner: tuple[_Prefetch, str] | None = None

        def ask() -> None:
            nonlocal requests
            requests += 1
            req = _Prefetch("", len(self.history), ())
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
                        log.info("%s unusable on %s (%s)", label, self.uuid,
                                 type(cand.error).__name__ if cand.error else "empty")
                if winner is not None:
                    break
                now = time.monotonic()
                if now >= give_up_at:
                    log.warning("LLM gave no first word in %.1f s on %s", now - start, self.uuid)
                    raise error or asyncio.TimeoutError("the AI model gave no first word")
                if not racing:
                    if requests >= 2:
                        raise error or RuntimeError("the AI model gave no reply")
                    ask()
                    continue
                oldest = min(cand.started for cand, _ in racing)
                if len(racing) == 1 and requests < 2 and now - oldest >= hedge_sec:
                    log.warning("LLM first word > %.1f s on %s: a second request races the first", hedge_sec, self.uuid)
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
        try:
            async for tok in cand.stream():
                yield tok
        finally:
            cand.cancel()  # cut off mid-reply: stop paying for tokens nobody hears

    # ------------------------------------------------------------------ TTS socket pool
    def _prepare_spare_tts(self) -> None:
        """Keep one Bulbul socket connected and configured, so a reply never waits for a handshake."""
        if self.ending or not settings.sarvam_ready:
            return
        spare = TTSStream(self._voice_cfg(), self.t.out_rate, self._discard_audio)
        self._spare_tts = spare
        self._spare_task = asyncio.get_running_loop().create_task(spare.connect())

    def _refresh_spare_tts(self) -> None:
        """The open spare socket was set up for an older language / speed: replace it."""
        old = self._spare_tts
        self._spare_tts = self._spare_task = None
        if old is not None:
            spawn(old.close())
        self._prepare_spare_tts()

    def _voice_cfg(self) -> dict:
        """The voice for the next reply: the call's language, at one speed and one expressiveness for the whole call.
        A slightly different speed on each reply and for each mood (once meant to sound natural) is heard as a new tone
        on every line (the user, 2026-11-30). Only a customer who asks her to speak slower changes her speed."""
        cfg = dict(self.tts_cfg)
        pace = float(cfg.get("tts_pace") or 1.0) * (SLOW_DOWN_PACE if self._slow_voice else 1.0)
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
                spawn(spare.close())
            tts = TTSStream(self._voice_cfg(), self.t.out_rate, on_audio)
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
                log.warning("TTS websocket unavailable (%s); using REST", e)
        await self._play_rest(sentence, turn)
        return True

    def _steady_clip(self, sentence: str) -> bytes | None:
        """The calm take of this exact line. Not when they asked her to speak slower, nor on an English call."""
        return None if self._slow_voice or self.english else self.steady.get(sentence)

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
        elif asks_anything_else(sentence) and spoke_hindi(sentence) and len(_norm_words(sentence)) <= ANYTHING_ELSE_WORDS:
            said = {str(m.get("content") or "") for m in before if m.get("role") == "assistant"}
            for line in CHECK_IN_LINES["hindi"]:
                if line in self.steady and not any(line in x for x in said):
                    return [line]
        return [sentence]

    def _no_long_numbers(self, sentence: str) -> str:
        """Safety net behind the prompt rule: a phone number or other long digit string is never spoken or
        saved as said ("आपका WhatsApp नंबर +9198750 03040 है" -> "आपका WhatsApp नंबर यही है")."""
        if not sentence or not LONG_DIGITS.search(sentence):
            return sentence
        return re.sub(r"[ 	]{2,}", " ", LONG_DIGITS.sub("this same one" if self.english else "यही", sentence)).strip()

    def _real_kit_price(self, sentence: str, user_text: str, spoken: list[str]) -> str:
        """Safety net behind the knowledge base: a rupee amount said about the sample kit is always its real
        shipping charge ("एक सौ उनसठ रुपये" -> "₹199", spoken "one ninety nine रुपये"), on the call and in the
        transcript alike."""
        context = f"{user_text} {spoken[-1] if spoken else ''}"
        return fix_shipping_amount(sentence, kit_shipping_amount(sample_kit_text(self.cfg)), context)

    def _guard(self, sentence: str, spoken: list[str], turn: int, notes: list[str] | None = None) -> str:
        """The last safety net before her voice (reply_guard.py): no rupee amount but the sample kit's charge, no discount,
        no order claimed as confirmed, no number said as a price, size or time that comes from nowhere (notes: the code's
        notes for this turn, whose numbers she may say). A caught sentence becomes a true line (dropped if this reply
        already said it), is logged, and is kept in the call's metrics for the call-review agent."""
        if not sentence:
            return sentence
        theirs = [str(m.get("content") or "") for m in self.history if m.get("role") == "user"]
        safe, kind = guard_sentence(sentence, kit_amount=kit_shipping_amount(sample_kit_text(self.cfg)),
                                    english=self.english, theirs=" ".join(theirs),
                                    begun=bool(spoken) and not _ends_a_sentence(spoken[-1]),
                                    smell_asked=bool(theirs) and about_smell(theirs[-1]),
                                    allowed=self._allowed_numbers(notes, spoken))
        if kind is None:
            return sentence
        log.warning("session %s: reply guard (%s) replaced %r", self.uuid, kind, sentence[:160])
        self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": kind, "said": sentence[:200], "spoken": safe})
        return "" if safe in spoken else safe

    def _allowed_numbers(self, notes: list[str] | None, spoken: list[str]) -> AllowedNumbers | None:
        """Audit N-3 (Settings: guard_numbers_traceable): the numbers she may say as a price, size, percentage, weight or
        time span (reply_guard.AllowedNumbers): the customer's words on this call, and her facts for this call
        (knowledge.facts_text), the code's notes for this turn and her own words so far (which passed this check when
        she said them). None: the check is off."""
        if not self.cfg.get("guard_numbers_traceable", True):
            return None
        if self._facts_numbers is None:
            self._facts_numbers = allowed_numbers(ours=facts_text(self.cfg))
        theirs = [str(m.get("content") or "") for m in self.history if m.get("role") == "user"]
        hers = [str(m.get("content") or "") for m in self.history if m.get("role") == "assistant"]
        return self._facts_numbers | allowed_numbers(theirs="\n".join(theirs), ours="\n".join([*hers, *(notes or []),
                                                                                                *spoken]))

    def _reply_rules(self, user_text: str, upto: int, notes: list[str], language: str | None) -> _ReplyRules:
        """The rules the last check holds this reply to, all from the customer's words and what is settled."""
        before = self.history[:upto]
        last = self._last_agent_text(upto)
        plan = call_plan(before, user_text, self.cfg, self.notes, self.order_reads)
        ending = call_ending(before, user_text, plan, self.end_reads.get((user_text, last)), self.meant)
        told = reading_decides(self, user_text, "told", told_already(before, user_text, self.meant))  # (roadmap C)
        asks = (reading_decides(self, user_text, "asks", asks_for_info(user_text)) and not told
                and not pressing.asks_what_we_need(user_text))
        # (said no, as the AI read it: when the second check doesn't agree that they want to go, she only answers)
        declined = not asks and wants_now(before, user_text, self.meant) in ("no", "no_calls")
        later = declined or (not asks and not_now(before, user_text, later_lines(self.meant)))
        drug = drug_refused(before, user_text, self.cfg, self.notes)
        press = Pressed() if drug is not None else pressed(before, user_text, self.notes, no_calls=self.no_calls,
                                                           reads=self.ask_reads, meant=self.meant)
        if later or drug is not None or press.quiet:
            # later: only when to call back may be asked (a busy customer got one of her questions after every "ठीक है")
            plan = nothing_to_ask(plan)
            if drug is not None:  # only which other product it is
                plan.settled.pop("product")
            if drug is not None or press.quiet:
                ending = call_ending(before, user_text, plan, self.end_reads.get((user_text, last)), self.meant)
        may_ask = not (asks or later or self.mood in ("busy", "irritated") or pressing.tired_of_questions(user_text)
                       or any("NOT contain a question mark" in n for n in notes))
        rules = _ReplyRules(
            self.cfg, plan, ending, text=user_text, may_ask=may_ask,
            english=language in (ENGLISH_AUTO_NOTE, ENGLISH_PREFERRED_NOTE, ENGLISH_TURN_NOTE), first=self.turns <= 1,
            last=last, told=told, later=later, asks=asks)
        order = order_so_far(before, user_text, skip=lambda said: bool(misheard_note(said)), reads=self.order_reads)
        rules.drug, rules.press, rules.declined = drug, press, declined
        rules.hers = [str(m.get("content") or "") for m in before if m.get("role") == "assistant"]
        rules.her_lines = [s for said in rules.hers for s in _her_sentences(said)]
        rules.pieces, rules.source = order.pieces, order.source
        rules.small = under_minimum(order, self.cfg)
        rules.kit_said = kit_was_offered(before)
        steps = [s for s in rules.her_lines if gives_next_step(s)]
        rules.step_said, rules.step_when = bool(steps), frozenset().union(*map(_when_said, steps))
        rules.theirs = [*(str(m.get("content") or "") for m in before if m.get("role") == "user"), user_text]
        return rules

    async def _second_opinion(self, rules: _ReplyRules, user_text: str, upto: int) -> None:
        """The model wrote a goodbye and their words say nothing either way: one quick yes-or-no reading decides
        (end_reader), once per reply. Without an answer the call goes on."""
        if not rules.ending.unsure:
            return
        rules.ending = rules.ending._replace(unsure=False)
        if settings.openai_ready and await end_reader.ask(self.history[:upto], user_text):
            rules.ending = Ending(True, "a second reading says they want to stop")
            log.info("session %s: %s", self.uuid, rules.ending.why)

    def _last_check(self, sentence: str, spoken: list[str], rules: _ReplyRules, turn: int) -> str:
        """The last check before her voice, after the reply guard: no goodbye the customer didn't ask for (or after a
        question of hers), and no question about something that is settled (call_memory.one_question). What was changed
        is logged and kept in the call's metrics for the call-review agent."""
        if not sentence or rules.refused:
            return ""
        if rules.no_drugs and breaks_refusal(sentence, rules.drug):
            rules.refused = True
            drug = rules.drug or names_drug(sentence)
            line = "" if any(map(refuses, spoken)) else refusal(drug, rules.hers, rules.english)
            log.warning("session %s: about a product we refuse (%s): %r", self.uuid, drug.english, sentence[:160])
            self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": "refused_product", "said": sentence[:200], "spoken": line})
            return line
        if is_goodbye(sentence, first_reply=rules.first) and not rules.may_hang_up(spoken):
            rules.goodbye_cut = True
            log.info("session %s: goodbye left out (%s): %r", self.uuid, rules.ending.why, sentence[:120])
            self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": "early_goodbye", "said": sentence[:200], "spoken": ""})
            return ""
        if spoken and asks_anything_else(sentence) and asks_anything_else(rules.last):
            return ""  # she asked that in her last reply already
        why = not_needed(sentence, spoken, rules)
        if why:
            log.info("session %s: left out (%s): %r", self.uuid, why, sentence[:120])
            self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": why, "said": sentence[:200], "spoken": ""})
            return ""
        sentence = sorry_once(sentence, spoken, rules)
        fresh_step = gives_next_step(sentence) and not (rules.step_said and _when_said(sentence) <= rules.step_when)
        other = None if fresh_step else pressing.other_words(sentence, rules.her_lines, rules.english)
        if other:
            log.info("session %s: nearly the same answer again: %r -> %r", self.uuid, sentence[:120], other)
            self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": "same_answer", "said": sentence[:200], "spoken": other})
            return other
        right = right_numbers(sentence, rules.pieces, rules.source, rules.theirs, rules.english,
                              frozenset(moq_rule(self.cfg) or ()))
        if right != sentence:
            log.info("session %s: their number put right: %r -> %r", self.uuid, sentence[:120], right[:120])
            self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": "wrong_number", "said": sentence[:200], "spoken": right[:200]})
            sentence = right
        unnamed = call_memory.without_name(sentence, self.notes.names)
        if unnamed != sentence:
            log.info("session %s: their company's name left out of her reply", self.uuid)
            self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": "company_name", "said": sentence[:200], "spoken": unnamed[:200]})
            sentence = unnamed
        fixed, topics = call_memory.one_question(sentence, rules.plan, self.cfg, english=rules.english,
                                                 may_ask=rules.may_ask, spoken=spoken, replaced=rules.replaced)
        if topics:
            rules.replaced = rules.replaced or "?" in fixed
            log.info("session %s: already settled (%s): %r -> %r", self.uuid, ", ".join(sorted(topics)), sentence[:120], fixed)
            kind = "busy_question" if rules.later else "asked_again"
            self.guard_events.append({"line": answering_line(self), "turn": turn, "kind": kind, "said": sentence[:200], "spoken": fixed})
        # (the first words may only be "जी Madam,": the name can still come in the sentence they begin)
        if rules.say_name and fixed.strip() and (_ends_a_sentence(fixed) or len(fixed.split()) > 4):
            rules.say_name = False
            named = with_our_name(" ".join([*spoken, fixed]), str(self.cfg.get("company_name") or ""), rules.english)
            if named != " ".join([*spoken, fixed]):
                fixed = with_our_name(fixed, str(self.cfg.get("company_name") or ""), rules.english, bool(spoken),
                                      str(self.cfg.get("agent_name") or ""))
                log.info("session %s: our name put in front: %r", self.uuid, fixed[:120])
        return fixed

    # ------------------------------------------------------------------ the notes of this call (call_memory)
    def _use_newer_notes(self) -> None:
        if self._newer_notes is not None:
            self.notes, self._newer_notes = self._newer_notes, None

    def _keep_notes(self, user_text: str, upto: int) -> None:
        """After an exchange: have the notes brought up to date in the background. Not for a line that can't hold
        anything ("hello?", a bare "okay" when she had asked and suggested nothing)."""
        how = answer_kind(user_text)
        last = self._last_agent_text(upto)
        if (self.ending or not settings.openai_ready or not how
                or (how == "yes" and "?" not in last and not suggested_types(last))):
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
            notes = await call_memory.read(list(self.history), self.cfg, kind=answer_kind)
            if notes is not None:
                self._newer_notes = call_memory.merge(self._newer_notes or self.notes, notes)

    def _no_repeat_pitch(self, sentence: str, user_text: str, spoken: list[str], upto: int) -> str:
        """Safety net behind the prompt: once she has told them what we make, a later answer doesn't end with it again
        (calls 68-70). Only a whole extra sentence after something else was said, so a reply is never emptied, nor left at
        the first half of a sentence ("माफ़ कीजिए,")."""
        if (not spoken or not _ends_a_sentence(spoken[-1]) or not is_our_pitch(sentence) or asks_what_we_make(user_text)):
            return sentence
        for m in self.history[:upto]:
            said = str(m.get("content") or "").lower()
            if m.get("role") == "assistant" and any(w in said for w in _PITCH_WHAT) and any(w in said for w in _PITCH_MADE):
                return ""
        return sentence

    def _strip_leading_filler(self, sentence: str) -> str:
        fillers = ENGLISH_FILLERS if self.english else self.cfg.get("filler_words") or []
        words = [w.strip().lower() for w in fillers]
        s = sentence.strip()
        for w in sorted(words, key=len, reverse=True):
            if w and s.lower().startswith(w):
                if s[len(w):len(w) + 1] not in ("", ",", ".", "।", "!", "…", "-", "?"):
                    continue  # "अच्छा सवाल है!" is a sentence, not a filler (it lost "अच्छा" on call 74)
                rest = s[len(w):].lstrip(" ,.।!…-")
                return rest if rest else s
        return s

    def _pick_filler(self, user_text: str) -> bytes | None:
        """A filler that fits the moment: "thinking" (हम्म) after a question, an acknowledgement (जी, अच्छा)
        otherwise; never the one used just before (with a single thinking sound, the next question gets an
        acknowledgement rather than "हम्म" again). English calls use the English set ("Hmm", "Right", "Sure")."""
        prefix = "en_filler_" if self.english else "filler_"
        keys = [k for k in self.clips if k.startswith(prefix)]
        if not keys:
            return None
        # "अच्छा" followed by a pause sounds unfinished: that one is joined to her answer (_ack_key)
        keys = [k for k in keys if not self._filler_texts.get(k, "").startswith(ACK_WORDS)] or keys
        thinking = [k for k in keys if any(m in self._filler_texts.get(k, "").lower() for m in _THINKING_MARKERS)]
        acks = [k for k in keys if k not in thinking]
        pool = (thinking if is_question(user_text) or self._tells_us_more(user_text) else acks) or keys
        last = self._recent_fillers[-1] if self._recent_fillers else None
        key = random.choice([k for k in pool if k != last] or [k for k in keys if k != last] or pool)
        self._recent_fillers.append(key)
        return self.clips[key]

    def _tells_us_more(self, user_text: str) -> bool:
        """A longer message that tells her something, by its words: no question, worry, problem or "no"."""
        return (not self.english and not self._last_reply_had_ack and len(_norm_words(user_text)) >= ACK_MIN_WORDS
                and answer_kind(user_text) == "full" and not is_question(user_text)
                and not _NO_ACK.search(unicodedata.normalize("NFC", user_text)) and not wants_to_stop(user_text))

    def _ack_key(self, user_text: str, rules: _ReplyRules) -> str | None:
        """"अच्छा" for the start of her answer, once they have told her something longer and finished. Hindi calls only;
        never twice in a row, and never to a question, a worry, a problem, a "no", somebody upset or a goodbye."""
        if (not self.cfg.get("fillers_enabled", True) or rules.english or rules.asks or rules.told or rules.later
                or rules.ending.ok or rules.drug is not None or rules.press.step or rules.say_name
                or self.mood in ("irritated", "busy") or not self._tells_us_more(user_text)):
            return None
        keys = [k for k in self.clips if k.startswith("filler_") and self._filler_texts.get(k, "").startswith(ACK_WORDS)]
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
            quiet = silence_started(time.monotonic(), self._last_voiced_at, self._turn_user_end, self.play_until)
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
            self._filler_acks = not any(m in word.lower() for m in _THINKING_MARKERS)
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
        self._level_q.append((start, start + dur, rms_level(pcm)))
        rec = self._agent_to_rec(pcm)
        self.recorder.add_agent(rec)
        if bus.has_audio_listeners(self.uuid):
            bus.publish_audio(self.uuid, b"\x01" + rec)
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
            live = LIVE_SENTENCE.set(True)  # (CHAT_3's G3: VOICE_REST_RETRY) a sentence of her reply, said now
            try:
                pcm = self._steady_clip(text) or await tts_rest(text, self._voice_cfg(), self.t.out_rate)
            finally:
                LIVE_SENTENCE.reset(live)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            raise ProviderFailure(classify(e, "sarvam_tts")) from e  # the voice failed, whatever its words say
        await self._play_pcm(pcm, turn)

    def _note_cut(self, sentences: list[str], ends: list[float], start: float, cut_at: float, question: str) -> str:
        """A reply cut off at `cut_at`: remembers what the customer did not hear (the next reply finishes it unless
        they asked something new) and returns what the conversation keeps as said ("" when they heard nothing)."""
        heard, rest = heard_part(sentences, ends, start, cut_at)
        if len(rest.split()) < MIN_UNHEARD_WORDS:
            self._cut_answer = None
            return " ".join(s.strip() for s in sentences).strip()
        _, missed = heard_part(sentences, ends, start, cut_at, from_sentence_start=True)
        self._cut_answer = {"question": question, "heard": heard, "rest": missed}
        log.info("reply cut off on %s: heard %r, not heard %r", self.uuid, heard[-60:], rest[:60])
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
        log.info("timing on %s, turn %d (ms after %s): speech end %s, final %s, reply start %s, first word %s (%s), "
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

    async def _after_agent_turn(self, *, end_call: bool) -> None:
        if end_call:
            # words too quiet to stop her goodbye wait here: anything but another "bye" is answered first
            left = " ".join(self.pending_user)
            if not left or ends_the_conversation(left) or is_backchannel(left, greeting=True) or nothing_more(left):
                await self.end("agent_ended")
                return
            log.info("session %s: call kept going (they were speaking during the goodbye): %s", self.uuid, left[:80])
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
        log.info("reply held on %s: the customer went on talking", self.uuid)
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
        log.info("barge-in on %s (%s)", self.uuid, why)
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
                    entry.update(cut_playing=True, said=(said or "")[:MAX_SAID_KEPT])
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
        if bus.has_audio_listeners(self.uuid):
            bus.publish_audio(self.uuid, '{"type":"clear"}')
        if was_audible and self._agent_turn_db_id:
            spawn(repo.run_db(repo.mark_turn_interrupted, self._agent_turn_db_id, None))
            await self._emit_transcript("agent", self._agent_turn_text or "", True, interrupted=True)
        await self._set_state("listening")

    # ------------------------------------------------------------------ watchdog
    def _closing_text(self) -> str:
        """Said when the call hits its maximum length. Inbound callers get their own line and limit (they
        chose to call, so a real enquiry may run longer; the line promises an expert call-back)."""
        key = "inbound_closing_line" if self.direction == "inbound" else "closing_line"
        return fill_template(self.cfg.get(key) or self.cfg.get("closing_line", ""), self.cfg, self.lead)

    def _cfg_line(self, key: str) -> str:
        """A fixed line from Settings with its {company_name} / {lead_name_ji} placeholders filled in (spoken
        as written otherwise)."""
        return fill_template(self.cfg.get(key) or "", self.cfg, self.lead).strip()

    async def _watchdog(self) -> None:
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
                        log.warning("phone line down on %s: nothing has come for %.1f s", self.uuid, line.silent_for(now))
                    if line.down and line.silent_for(now) >= GIVE_UP_SEC:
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
                        and now - self._last_stt_speech > NO_FINAL_SEC):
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
                    log.info("answering stranded input on %s", self.uuid)
                    self.respond_after_playback = False
                    self._start_response()
                    continue
                if busy or self.pending_user:
                    continue
                if self._line_back_at and max(self._last_words_at, self.play_until) > self._line_back_at:
                    self._line_back_at = 0.0  # one of them has spoken since
                if self._line_back_at:
                    if now - self._line_back_at >= LINE_BACK_WAIT_SEC:
                        self._line_back_at = 0.0
                        self._line_sorries += 1
                        await self._speak_system(*self._system_line("line_back"))
                    continue
                quiet_since = max(self.last_user_activity, self.play_until)
                if self._opening_wait and not self._opened and now - quiet_since >= OPENING_WAIT_SEC:
                    await self._speak_system(*self._opening_line())
                    continue
                if self._await_reaction and self.silence_stage == 0 and now - quiet_since >= ANSWER_WAIT_SEC:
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
        lines = CHECK_IN_LINES[lang]
        i = self._check_ins % len(lines)
        self._check_ins += 1
        return f"check_in_{lang}_{i}", lines[i]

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
                pcm = await tts_rest(text, self.tts_cfg, self.t.out_rate)
        except Exception as e:  # noqa: BLE001
            log.warning("system line TTS failed: %s", e)
            pcm = b""
        if not pcm:
            # (CHAT_3's G5, via CHAT_2) nothing could be voiced: she said nothing, so the history and the transcript don't
            # claim she did (the next reply would treat it as heard)
            log.warning("system line not said on %s (no voice): %r", self.uuid, text[:60])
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
                log.info("session %s: call kept going (they spoke during the goodbye)", self.uuid)
                self.kept_going += 1
                self.silence_stage = 0
                left = " ".join(self.pending_user)
                if heard and left and not (hello_check(left) or is_backchannel(left, greeting=True)):
                    self.respond_after_playback = True
                    await self._after_agent_turn(end_call=False)  # answers what they said under her voice
                elif heard and not (self.user_speaking or self.responding()):  # "hello?": they are there
                    self.pending_user.clear()
                    for n in self._waiting_lines:  # roadmap B1: the ready "hello" clip below answers them
                        self._line_is(self._line_n(n), "quick_reply")
                    self._waiting_lines = []
                    self.respond_after_playback = False
                    await self._speak_system("en_hello_reply" if self.english else "hello_reply",
                                             HELLO_REPLY["english" if self.english else "hindi"])
                return False
            if not self._last_line and not self.ending and self.phone_line and self.phone_line.stopped(time.monotonic()):
                self.silence_stage = 0  # the line went down while she said it: they aren't quiet, we can't hear them
                return False
        await self.end(reason)
        return True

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
                bus.publish({"type": "level", "uuid": self.uuid, "user": round(user, 3), "agent": round(agent, 3)})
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
                    and settings.provider == "plivo" and self._ended_at - self.t0 >= NEVER_SEC):
                log.warning("session %s: no sound ever came from their side (%d packets, %s)", self.uuid,
                            self.phone_line.packets, reason)
                reason = "connection_lost"  # (they may have talked all the time)
        self.end_reason = reason
        log.info("session %s ending: %s", self.uuid, reason)
        self._shutdown_task = spawn(self._shutdown(reason))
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
                log.exception("finalize failed for %s", self.uuid)
            with contextlib.suppress(Exception):
                await self.t.close(reason)
        finally:
            self.ended.set()
            if self.on_finished:
                with contextlib.suppress(Exception):
                    await self.on_finished(self)

    async def _finalize(self) -> None:
        uses = self.meter.take()  # a request still running now is written on its own when it ends
        metering.end_call(self.uuid)
        since_end = time.monotonic() - self._ended_at if self._ended_at else 0.0
        duration = time.monotonic() - self.t0 - since_end
        path = settings.recordings_dir / f"{self.uuid}.wav"
        try:
            await asyncio.to_thread(self.recorder.save, path)
            rec_path: str | None = path.relative_to(settings.recordings_dir.parent).as_posix() if path.exists() else None
        except Exception as e:  # noqa: BLE001
            log.error("recording save failed: %s", e)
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
            metrics.update({"heard_ms_p50": nearest_rank(self.heard_waits, 0.5),
                            "heard_ms_p95": nearest_rank(self.heard_waits, 0.95), "heard_turns": len(self.heard_waits)})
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
        metrics.update({"lines": self.lines[:MAX_LINES_KEPT],
                        "line_counts": dict(Counter(line["what"] for line in self.lines)),
                        "speech_trace": self.speech_trace})
        if self._reading_tasks:  # roadmap C: the last message's reading, if it comes soon (else the state goes without it)
            await asyncio.wait(list(self._reading_tasks), timeout=READING_WAIT_SEC)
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
                    log.exception("session %s: the lead engine failed", self.uuid)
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
            log.error("AI usage of %s not written: %s", self.uuid, e)
        if self.call_state is not None and settings.call_state_v1:
            try:  # roadmap D1: what the call knew, written once (shadow)
                await repo.run_db(call_state_mod.save, self.call_id, self.call_state)
            except Exception as e:  # noqa: BLE001
                log.error("call state of %s not written: %s", self.uuid, e)


def recording_abs_path(rel: str | None) -> Path | None:
    if not rel:
        return None
    base = settings.recordings_dir.resolve()
    p = (settings.recordings_dir.parent / rel).resolve()
    if not p.is_relative_to(base):  # never serve or delete files outside the recordings folder
        return None
    return p if p.exists() else None
