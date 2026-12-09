"""Every paid request of a test goes through here: OpenAI's and Sarvam's (the user, 2026-12-01: tell me before, mind the
rate limits, keep a record; 2026-12-03: no paid test without asking). On 29 and 30 November the tests sent about 9,800
requests (49 million tokens) without a running total, and the account that Tara's live calls also use ran out of credit.

- No limit, no request: a tool must be started with the limits the user approved (OpenAI: --max-requests and --max-usd;
  Sarvam: --max-requests with --max-audio-min for speech recognition and --max-chars for the voice). Without them it
  only shows its plan. The key isn't read.
- It stops before a request that could go over a limit: the requests, the money and, with --max-tokens, all tokens
  together (Sarvam: the minutes of audio and the characters). A request in progress counts at its highest likely size.
- Rate limits (OpenAI): at most --rpm requests and --tpm tokens a minute. Live calls share the account's limits, so the
  defaults are low on purpose. Hidden retries are off. Any error from the account (429: rate limit or no credit, 401/403:
  key) stops the run.
- The key (audit J-11): OPENAI_TEST_API_KEY, a separate OpenAI project with its own monthly limit, when backend/.env has
  it; otherwise the live calls' key, with a warning (the test then spends the calls' credit).
- The record: one line per request in llm-samples/openai-usage.csv (time, tool, model, tokens, estimated cost, result)
  and llm-samples/sarvam-usage.csv (time, tool, service, model, seconds of audio, characters). Never a key or any text.
  Older OpenAI use, from before this file, is in it as estimates.
- A test's requests are not in the app's own record (ai_usage) and don't count towards its monthly spending limits
  (services/spend_caps.py): each run has its own approved limits here.

The tools connected: ask_check.py, heer_fact_check.py, llm_compare.py (OpenAI); stt_benchmark.py, stt_compare.py,
stt_latency_noise.py, voice_compare.py (Sarvam). tests/test_spend_caps.py fails if a tool in this folder sends a paid
request without going through here.

See the record:  .venv/Scripts/python.exe tools/ai_budget.py   (free)
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator, Callable

LOG = Path(__file__).resolve().parents[2] / "llm-samples" / "openai-usage.csv"
SARVAM_LOG = LOG.parent / "sarvam-usage.csv"
FIELDS = ["time_ist", "openai_day", "tool", "model", "requests", "input_tokens", "cached_tokens", "output_tokens", "usd", "result"]
SARVAM_FIELDS = ["time_ist", "tool", "service", "model", "requests", "audio_sec", "chars", "result"]
IST = timezone(timedelta(hours=5, minutes=30))
# US$ per million tokens: input, cached input, output (list prices noted 2026-11-20; gpt-5.5, gpt-6-luna and gpt-6.1-terra
# on 2026-12-01). The same as backend/app/services/ai_prices.py (a test keeps them equal); a model that isn't here is
# refused.
PRICES = {"gpt-4.1-mini": (0.40, 0.10, 1.60), "gpt-4.1": (2.00, 0.50, 8.00), "gpt-4o-mini": (0.15, 0.075, 0.60),
          "gpt-5.5": (5.00, 0.50, 30.00), "gpt-6-luna": (0.10, 0.01, 0.50), "gpt-6.1-terra": (1.00, 0.05, 5.00)}
STOPS_THE_RUN = (401, 403, 429)


class BudgetStop(Exception):
    """The approved limit is reached, or the account refused: nothing more is sent in this run."""


def cost(model: str, input_tokens: int, cached: int, output: int) -> float:
    full, half, out = PRICES[model]
    return ((input_tokens - cached) * full + cached * half + output * out) / 1e6


def likely_most(request: dict[str, Any]) -> tuple[int, int]:
    """(input, output) tokens a request can use at most, near enough: a token is at least three bytes of text."""
    text = json.dumps({k: request.get(k) for k in ("messages", "response_format")}, ensure_ascii=False)
    return (len(text.encode("utf-8")) // 3 + 50,
            int(request.get("max_tokens") or request.get("max_completion_tokens") or 4000))


def write_row(row: dict[str, Any], log: Path | None = None, fields: list[str] | None = None) -> None:
    log = log or LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    new = not log.exists()
    with open(log, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fields or FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def openai_key(env: dict[str, str]) -> str:
    """The key a test sends with: the tests' own (OPENAI_TEST_API_KEY, audit J-11) when backend/.env has one, else the
    live calls' key, said out loud. Never printed."""
    key = (env.get("OPENAI_TEST_API_KEY") or "").strip()
    if key:
        print("Key: OPENAI_TEST_API_KEY (the tests' own OpenAI project)")
        return key
    print("Key: OPENAI_API_KEY, the live calls' own: these requests spend the calls' credit. A separate OpenAI project "
          "and key for tests (OPENAI_TEST_API_KEY, audit J-11) keeps them apart.")
    return env["OPENAI_API_KEY"]


class Budget:
    def __init__(self, tool: str, max_requests: int, max_usd: float, rpm: int = 30, tpm: int = 100_000, *,
                 max_tokens: int | None = None, log: Path | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        if max_requests < 1 or max_usd <= 0 or rpm < 1 or tpm < 1 or (max_tokens is not None and max_tokens < 1):
            raise ValueError("every limit must be above zero")
        self.tool, self.max_requests, self.max_usd, self.rpm, self.tpm = tool, max_requests, max_usd, rpm, tpm
        self.max_tokens = max_tokens    # all tokens of the run together
        self.reserved_tokens = 0        # what the requests in progress can use at most
        self.log, self.clock, self.sleep = log, clock, sleep
        self.requests, self.tokens, self.usd = 0, 0, 0.0
        self.reserved = 0.0             # what the requests in progress can cost at most
        self.stopped = ""
        self._sent: deque[list[float]] = deque()   # [when, tokens] of the last minute
        self._lock = threading.Lock()

    def _stop(self, why: str) -> None:
        self.stopped = self.stopped or why
        raise BudgetStop(self.stopped)

    def _size(self, model: str, request: dict[str, Any]) -> tuple[float, int]:
        """(highest likely cost, highest likely tokens) of a request; stops for a model without a price or one request
        bigger than a minute's tokens."""
        if model not in PRICES:
            self._stop(f"no price is known for {model}: add it to PRICES first")
        most_in, most_out = likely_most(request)
        size, most = most_in + most_out, cost(model, most_in, 0, most_out)
        if size > self.tpm:
            self._stop(f"one request can need {size:,} tokens, more than --tpm {self.tpm:,}")
        return most, size

    def _admit(self, most: float, size: int) -> list[float] | float:
        """Count the request if every limit allows it (its rate entry), or the seconds to wait for the rate limits."""
        with self._lock:
            if self.stopped:
                raise BudgetStop(self.stopped)
            if self.requests + 1 > self.max_requests:
                self._stop(f"the approved {self.max_requests} requests are used")
            if self.usd + self.reserved + most > self.max_usd:
                self._stop(f"the next request could go over the approved ${self.max_usd:.2f} (so far ${self.usd:.3f})")
            if self.max_tokens is not None and self.tokens + self.reserved_tokens + size > self.max_tokens:
                self._stop(f"the next request could go over the approved {self.max_tokens:,} tokens (so far {self.tokens:,})")
            now = self.clock()
            while self._sent and now - self._sent[0][0] >= 60:
                self._sent.popleft()
            if len(self._sent) < self.rpm and sum(s[1] for s in self._sent) + size <= self.tpm:
                entry = [now, float(size)]
                self._sent.append(entry)
                self.requests += 1
                self.reserved += most
                self.reserved_tokens += size
                return entry
            return max(0.05, 60 - (now - self._sent[0][0]))

    def _take(self, model: str, request: dict[str, Any]) -> tuple[float, int, list[float]]:
        """Wait for room within the rate limits, then count the request (or stop)."""
        most, size = self._size(model, request)
        while True:
            got = self._admit(most, size)
            if isinstance(got, list):
                return most, size, got
            self.sleep(min(got, 5.0))

    async def _atake(self, model: str, request: dict[str, Any]) -> tuple[float, int, list[float]]:
        most, size = self._size(model, request)
        while True:
            got = self._admit(most, size)
            if isinstance(got, list):
                return most, size, got
            await asyncio.sleep(min(got, 5.0))

    def _refused(self, e: BaseException) -> BaseException:
        """The exception to raise for a failed request: BudgetStop when the account refused (the run is over)."""
        status = getattr(e, "status_code", None)
        if status in STOPS_THE_RUN:
            why = f"OpenAI refused a request (error {status}: rate limit or no credit, or the key)"
            with self._lock:
                self.stopped = self.stopped or why
            return BudgetStop(why)
        return e

    def _done(self, model: str, most: float, size: int, entry: list[float], usage: Any, error: BaseException | None) -> None:
        """A request is over: count what it used (without its tokens: its highest likely cost) and write its row."""
        used_in = cached = used_out = 0
        usd, counted = most, size
        result = "failed: counted at its highest likely cost" if error is not None else \
            "stopped early: counted at its highest likely cost"
        status = getattr(error, "status_code", None) if error is not None else None
        if error is None and usage is not None:
            used_in, used_out = int(usage.prompt_tokens), int(usage.completion_tokens)
            cached = int(getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0)
            usd, counted, result = cost(model, used_in, cached, used_out), used_in + used_out, "ok"
        elif status is not None:  # (the account answered with an error: it isn't charged)
            usd, counted, result = 0.0, 0, f"error {status}"
        with self._lock:
            self.reserved -= most
            self.reserved_tokens -= size
            self.usd += usd
            self.tokens += counted
            if result == "ok":
                entry[1] = float(used_in + used_out)
            now = datetime.now(timezone.utc)
            write_row({"time_ist": now.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S"), "openai_day": now.strftime("%Y-%m-%d"),
                       "tool": self.tool, "model": model, "requests": 1, "input_tokens": used_in, "cached_tokens": cached,
                       "output_tokens": used_out, "usd": f"{usd:.6f}", "result": result}, self.log)

    def send(self, create: Callable[..., Any], **request: Any) -> Any:
        model = str(request.get("model"))
        if request.get("stream"):
            self._stop("a streamed request goes through aguarded(): only it reads the tokens at the end of the stream")
        most, size, entry = self._take(model, request)
        usage, error = None, None
        try:
            reply = create(**request)
            usage = reply.usage
            return reply
        except Exception as e:
            error = e
            refused = self._refused(e)
            if refused is e:
                raise
            raise refused from e
        finally:
            self._done(model, most, size, entry, usage, error)

    async def open_stream(self, create: Callable[..., Any], **request: Any) -> "Stream":
        """A streamed request (an async client's create): waits for the rate limits, sends it and returns the stream.
        OpenAI sends the tokens in the stream's last chunk (include_usage is switched on here); a stream not read to its
        end is counted at its highest likely cost."""
        model = str(request.get("model"))
        request["stream"] = True
        request["stream_options"] = {**(request.get("stream_options") or {}), "include_usage": True}
        most, size, entry = await self._atake(model, request)
        stream = Stream(self, model, most, size, entry)
        stream.sent_at = time.perf_counter()
        try:
            stream.inner = await create(**request)
        except Exception as e:
            stream.close(e)
            refused = self._refused(e)
            if refused is e:
                raise
            raise refused from e
        return stream

    def summary(self) -> str:
        of = f" of {self.max_tokens:,}" if self.max_tokens else ""
        return (f"{self.tool}: {self.requests} of {self.max_requests} requests, {self.tokens:,}{of} tokens, ${self.usd:.3f} of "
                f"${self.max_usd:.2f} (estimate)" + (f". STOPPED: {self.stopped}" if self.stopped else ""))


class Stream:
    """A streamed reply sent through a Budget: read it like OpenAI's own (async for); it is counted when it ends.
    `sent_at` (time.perf_counter) is when it was sent, after any wait for the rate limits: a timing starts there."""

    def __init__(self, budget: Budget, model: str, most: float, size: int, entry: list[float]):
        self.budget, self.model, self.most, self.size, self.entry = budget, model, most, size, entry
        self.inner: Any = None
        self.sent_at = 0.0
        self.usage: Any = None
        self._closed = False

    def close(self, error: BaseException | None = None) -> None:
        if not self._closed:
            self._closed = True
            self.budget._done(self.model, self.most, self.size, self.entry, self.usage, error)

    async def _chunks(self) -> AsyncIterator[Any]:
        error = None
        try:
            async for chunk in self.inner:
                if getattr(chunk, "usage", None):
                    self.usage = chunk.usage
                yield chunk
        except Exception as e:
            error = e
            raise
        finally:
            self.close(error)

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._chunks()


def guarded(client: Any, budget: Budget) -> Any:
    """Something that is used like an OpenAI client, for chat completions only."""
    create = client.chat.completions.create
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **request: budget.send(create, **request))))


def aguarded(client: Any, budget: Budget) -> Any:
    """The same for an async client (AsyncOpenAI), for streamed chat completions: `await create(**request)` gives a
    Stream."""
    create = client.chat.completions.create

    async def guarded_create(**request: Any) -> Stream:
        return await budget.open_stream(create, **request)

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=guarded_create)))


def add_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--max-requests", type=int, help="the requests the user approved (nothing is sent without it)")
    ap.add_argument("--max-usd", type=float, help="the US$ the user approved (nothing is sent without it)")
    ap.add_argument("--max-tokens", type=int, help="the tokens the user approved, all requests together")
    ap.add_argument("--rpm", type=int, default=30, help="at most this many requests a minute")
    ap.add_argument("--tpm", type=int, default=100_000, help="at most this many tokens a minute")


def approved(args: argparse.Namespace, tool: str, plan: str) -> Budget:
    """The budget the user approved. Without one, the plan is shown and the tool ends before it reads the key."""
    print(f"PLAN for {tool}: {plan}")
    if args.max_requests is None or args.max_usd is None:
        sys.exit("Nothing was sent. Ask the user first, then give --max-requests and --max-usd.")
    most_tokens = getattr(args, "max_tokens", None)
    print(f"APPROVED: at most {args.max_requests} requests" + (f", {most_tokens:,} tokens" if most_tokens else "") +
          f" and ${args.max_usd:.2f}, {args.rpm} requests and {args.tpm:,} tokens a minute. Record: {LOG}")
    return Budget(tool, args.max_requests, args.max_usd, args.rpm, args.tpm, max_tokens=most_tokens)


# ------------------------------------------------------------------------------------------------ Sarvam
class SarvamBudget:
    """Sarvam requests of a test: speech recognition is charged by the second of audio sent, the voice by the character.
    The limits are in those units (Sarvam's prices aren't in this file: the team gives them). Each request is counted
    before it is sent, at its full size, and written to the record."""

    def __init__(self, tool: str, max_requests: int, max_audio_min: float | None = None, max_chars: int | None = None,
                 *, log: Path | None = None):
        if max_requests < 1 or (max_audio_min is not None and max_audio_min <= 0) or (max_chars is not None and max_chars < 1):
            raise ValueError("every limit must be above zero")
        self.tool, self.max_requests, self.max_audio_min, self.max_chars = tool, max_requests, max_audio_min, max_chars
        self.log = log or SARVAM_LOG
        self.requests, self.audio_sec, self.chars = 0, 0.0, 0
        self.stopped = ""
        self._lock = threading.Lock()

    def _stop(self, why: str) -> None:
        self.stopped = self.stopped or why
        raise BudgetStop(self.stopped)

    def take(self, service: str, model: str, *, audio_sec: float = 0.0, chars: int = 0) -> None:
        """Count one request before it is sent ("stt": seconds of audio; "tts": characters), or stop: nothing sent."""
        with self._lock:
            if self.stopped:
                raise BudgetStop(self.stopped)
            if self.requests + 1 > self.max_requests:
                self._stop(f"the approved {self.max_requests} Sarvam requests are used")
            if audio_sec > 0:
                if self.max_audio_min is None:
                    self._stop("speech recognition wasn't approved: give --max-audio-min")
                if self.audio_sec + audio_sec > self.max_audio_min * 60:
                    self._stop(f"the next request could go over the approved {self.max_audio_min:g} minutes of audio "
                               f"(so far {self.audio_sec / 60:.1f})")
            if chars > 0:
                if self.max_chars is None:
                    self._stop("the voice wasn't approved: give --max-chars")
                if self.chars + chars > self.max_chars:
                    self._stop(f"the next request could go over the approved {self.max_chars:,} characters "
                               f"(so far {self.chars:,})")
            self.requests += 1
            self.audio_sec += audio_sec
            self.chars += chars
            write_row({"time_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), "tool": self.tool,
                       "service": service, "model": model, "requests": 1, "audio_sec": f"{audio_sec:.1f}",
                       "chars": chars, "result": "sent"}, self.log, SARVAM_FIELDS)

    def summary(self) -> str:
        return (f"{self.tool}: {self.requests} of {self.max_requests} Sarvam requests, {self.audio_sec / 60:.1f} minutes "
                f"of audio, {self.chars:,} characters" + (f". STOPPED: {self.stopped}" if self.stopped else ""))


_sarvam: SarvamBudget | None = None  # the run's approved Sarvam budget (approved_sarvam)


def sarvam_take(service: str, model: str, *, audio_sec: float = 0.0, chars: int = 0) -> None:
    """Call before every Sarvam request of a test: counts it, or stops (BudgetStop) with nothing sent."""
    if _sarvam is None:
        raise BudgetStop("no approved Sarvam budget: start the tool with --max-requests and --max-audio-min / --max-chars")
    _sarvam.take(service, model, audio_sec=audio_sec, chars=chars)


def add_sarvam_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--max-requests", type=int, help="the Sarvam requests the user approved (nothing is sent without it)")
    ap.add_argument("--max-audio-min", type=float, help="the minutes of speech recognition the user approved")
    ap.add_argument("--max-chars", type=int, help="the voice characters the user approved")


def approved_sarvam(args: argparse.Namespace, tool: str, plan: str) -> SarvamBudget:
    """The Sarvam budget the user approved, for every request of this run (sarvam_take). Without one, the plan is shown
    and the tool ends before anything is sent."""
    global _sarvam
    print(f"PLAN for {tool}: {plan}")
    if args.max_requests is None or (args.max_audio_min is None and args.max_chars is None):
        sys.exit("Nothing was sent. Ask the user first, then give --max-requests and --max-audio-min and/or --max-chars.")
    print(f"APPROVED: at most {args.max_requests} Sarvam requests"
          + (f", {args.max_audio_min:g} minutes of audio" if args.max_audio_min is not None else "")
          + (f", {args.max_chars:,} characters" if args.max_chars is not None else "") + f". Record: {SARVAM_LOG}")
    _sarvam = SarvamBudget(tool, args.max_requests, args.max_audio_min, args.max_chars)
    return _sarvam


# ------------------------------------------------------------------------------------------------ the record
def report(log: Path | None = None) -> str:
    log = log or LOG
    if not log.exists():
        return "The record is empty."
    days: dict[str, list[float]] = {}
    estimated = set()
    with open(log, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            d = days.setdefault(row["openai_day"], [0, 0, 0.0])
            d[0] += int(row["requests"] or 0)
            d[1] += int(row["input_tokens"] or 0) + int(row["output_tokens"] or 0)
            d[2] += float(row["usd"] or 0)
            if row["result"].startswith("estimate"):
                estimated.add(row["openai_day"])
    lines = ["OpenAI test requests by OpenAI day (5:30 am to 5:30 am India time). Not Tara's own calls, scoring or reviews."]
    for day, (n, tokens, usd) in sorted(days.items()):
        about = "about " if day in estimated else ""
        money = "cost: see OpenAI's Costs page" if day in estimated and not usd else f"${usd:.3f} (estimate)"
        lines.append(f"  {day}: {about}{int(n):,} requests, {about}{int(tokens):,} tokens, {money}")
    return "\n".join(lines)


def sarvam_report(log: Path | None = None) -> str:
    log = log or SARVAM_LOG
    if not log.exists():
        return "Sarvam test requests: none recorded."
    days: dict[str, list[float]] = {}
    with open(log, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            d = days.setdefault(row["time_ist"][:10], [0, 0.0, 0])
            d[0] += int(row["requests"] or 0)
            d[1] += float(row["audio_sec"] or 0)
            d[2] += int(row["chars"] or 0)
    lines = ["Sarvam test requests by day (India time):"]
    for day, (n, sec, chars) in sorted(days.items()):
        lines.append(f"  {day}: {int(n):,} requests, {sec / 60:.1f} minutes of audio, {int(chars):,} characters")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(report())
    print(sarvam_report())
