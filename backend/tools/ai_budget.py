"""Every paid OpenAI request of a test goes through here (the user, 2026-12-01: tell me before, mind the rate limits, keep
a record). On 29 and 30 November the tests sent about 9,800 requests (49 million tokens) without a running total, and the
account that Heer's live calls also use ran out of credit.

- No limit, no request: a tool must be started with --max-requests and --max-usd, the numbers the user approved.
  Without them it only shows its plan. The key isn't read.
- It stops before a request that could go over a limit: the requests, the money and, with --max-tokens, all tokens
  together. A request in progress counts at its highest likely size.
- Rate limits: at most --rpm requests and --tpm tokens a minute. Live calls share the account's limits, so the defaults are
  low on purpose. Hidden retries are off. Any error from the account (429: rate limit or no credit, 401/403: key) stops the run.
- The record: one line per request in llm-samples/openai-usage.csv (time, tool, model, tokens, estimated cost, result).
  Never the key or any text. Older use, from before this file, is in it as estimates.

See the record:  .venv/Scripts/python.exe tools/ai_budget.py   (free)
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

LOG = Path(__file__).resolve().parents[2] / "llm-samples" / "openai-usage.csv"
FIELDS = ["time_ist", "openai_day", "tool", "model", "requests", "input_tokens", "cached_tokens", "output_tokens", "usd", "result"]
IST = timezone(timedelta(hours=5, minutes=30))
# US$ per million tokens: input, cached input, output (list prices noted 2026-11-20, gpt-5.5 on 2026-12-01; a model that
# isn't here is refused)
PRICES = {"gpt-4.1-mini": (0.40, 0.10, 1.60), "gpt-4.1": (2.00, 0.50, 8.00), "gpt-4o-mini": (0.15, 0.075, 0.60),
          "gpt-5.5": (5.00, 0.50, 30.00)}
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


def write_row(row: dict[str, Any], log: Path | None = None) -> None:
    log = log or LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    new = not log.exists()
    with open(log, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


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

    def _take(self, model: str, request: dict[str, Any]) -> tuple[float, list[float]]:
        """Wait for room within the rate limits, then count the request (or stop)."""
        if model not in PRICES:
            self._stop(f"no price is known for {model}: add it to PRICES first")
        most_in, most_out = likely_most(request)
        size, most = most_in + most_out, cost(model, most_in, 0, most_out)
        if size > self.tpm:
            self._stop(f"one request can need {size:,} tokens, more than --tpm {self.tpm:,}")
        while True:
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
                    return most, entry
                wait = max(0.05, 60 - (now - self._sent[0][0]))
            self.sleep(min(wait, 5.0))

    def send(self, create: Callable[..., Any], **request: Any) -> Any:
        model = str(request.get("model"))
        if request.get("stream"):
            self._stop("streamed requests don't report their tokens: not allowed here")
        most, entry = self._take(model, request)
        size = int(entry[1])
        used_in = cached = used_out = 0
        usd, counted, result = most, size, "failed: counted at its highest likely cost"
        try:
            reply = create(**request)
            usage = reply.usage
            used_in, used_out = int(usage.prompt_tokens), int(usage.completion_tokens)
            cached = int(getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0)
            usd, counted, result = cost(model, used_in, cached, used_out), used_in + used_out, "ok"
            return reply
        except Exception as e:
            status = getattr(e, "status_code", None)
            if status is not None:  # (the account answered with an error: it isn't charged)
                usd, counted, result = 0.0, 0, f"error {status}"
            if status in STOPS_THE_RUN:
                why = f"OpenAI refused a request (error {status}: rate limit or no credit, or the key)"
                with self._lock:
                    self.stopped = self.stopped or why
                raise BudgetStop(why) from e
            raise
        finally:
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

    def summary(self) -> str:
        of = f" of {self.max_tokens:,}" if self.max_tokens else ""
        return (f"{self.tool}: {self.requests} of {self.max_requests} requests, {self.tokens:,}{of} tokens, ${self.usd:.3f} of "
                f"${self.max_usd:.2f} (estimate)" + (f". STOPPED: {self.stopped}" if self.stopped else ""))


def guarded(client: Any, budget: Budget) -> Any:
    """Something that is used like an OpenAI client, for chat completions only."""
    create = client.chat.completions.create
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **request: budget.send(create, **request))))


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
    lines = ["OpenAI test requests by OpenAI day (5:30 am to 5:30 am India time). Not Heer's own calls, scoring or reviews."]
    for day, (n, tokens, usd) in sorted(days.items()):
        about = "about " if day in estimated else ""
        money = "cost: see OpenAI's Costs page" if day in estimated and not usd else f"${usd:.3f} (estimate)"
        lines.append(f"  {day}: {about}{int(n):,} requests, {about}{int(tokens):,} tokens, {money}")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(report())
