"""Which provider failed, and how: what the customer hears, whether dialing stops and what the dashboard says depend on it
(audit 2026-12-02, N-8 and T-2; WS2 of the P0 plan).

Failures used to be told apart by searching the error's text for words such as "credit" or "quota". An OpenAI quota
error then read as the voice provider (Sarvam) out of credit: every call ended after the customer's first line, the
pre-dial check asked Sarvam (which answered fine) and the dialer rang the next lead into the same failure.

Here the provider is the place the failure happened, which the caller knows and names (the AI's reply stream, the voice
request, the speech-recognition socket, the phone provider's API); the kind comes from the exception's type and status,
and only a provider's own reply text is read for that provider's own codes ("Sarvam TTS 402", "No credits available").
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

NAMES = {"openai": "OpenAI (the AI model)", "sarvam_tts": "Sarvam (the voice)",
         "sarvam_stt": "Sarvam (speech recognition)", "plivo": "Plivo", "vobiz": "Vobiz", "internal": "Tara's own code"}
_WHAT = {"quota": "is out of credit", "auth": "rejected our API key", "rate_limit": "is limiting our requests",
         "timeout": "did not answer in time", "server": "had a server error", "network": "could not be reached",
         "refused": "refused the request", "unknown": "failed"}
_HINTS = {"quota": "Add credit in its dashboard, then press Test providers in Settings.",
          "auth": "Check its key in backend/.env, then press Test providers in Settings."}
RETRYABLE = frozenset({"rate_limit", "timeout", "server", "network"})

_SARVAM_STATUS = re.compile(r"\bSarvam (?:TTS|STT)\s+(\d{3})\b")
_SARVAM_NO_CREDIT = re.compile(r"no credits available|credits exhausted", re.I)


@dataclass(frozen=True)
class Failure:
    provider: str   # openai | sarvam_tts | sarvam_stt | plivo | vobiz | internal
    kind: str       # quota | auth | rate_limit | timeout | server | network | refused | unknown
    retryable: bool
    detail: str

    @property
    def stops_the_provider(self) -> bool:
        """No request to this provider can work until a person acts: top up the account or fix the key."""
        return self.kind in ("quota", "auth")

    @property
    def message(self) -> str:
        """One line for the dashboard and the call page."""
        hint = _HINTS.get(self.kind, "")
        return f"{NAMES.get(self.provider, self.provider)} {_WHAT.get(self.kind, 'failed')}." + (f" {hint}" if hint else "")


class ProviderFailure(Exception):
    """A failure tagged where it happened, so nothing downstream has to guess the provider from the text."""

    def __init__(self, failure: Failure):
        super().__init__(f"{failure.message} ({failure.detail})")
        self.failure = failure


def _detail(err: BaseException | str | dict) -> str:
    if isinstance(err, dict):
        return str(err.get("message") or err)[:300]
    text = str(err) or type(err).__name__
    return text[:300] if isinstance(err, str) else f"{type(err).__name__}: {text}"[:300]


def classify(err: BaseException | str | dict, provider: str) -> Failure:
    """What failed and how. `provider` is where the failure happened (the caller knows it; never read from the text)."""
    if isinstance(err, ProviderFailure):
        return err.failure
    detail = _detail(err)
    if provider == "openai":
        kind = _openai_kind(err)
    elif provider in ("sarvam_tts", "sarvam_stt"):
        kind = _sarvam_kind(err, detail)
    elif provider in ("plivo", "vobiz"):
        kind = _phone_kind(err)
    else:
        kind = "timeout" if isinstance(err, TimeoutError) else "unknown"
    return Failure(provider, kind, kind in RETRYABLE, detail)


def _openai_kind(err) -> str:
    import openai  # (the app's AI client; imported here so this module stays cheap to import)

    if isinstance(err, (openai.APITimeoutError, TimeoutError)):  # (asyncio.TimeoutError is TimeoutError)
        return "timeout"
    if isinstance(err, openai.APIConnectionError):
        return "network"
    if isinstance(err, openai.RateLimitError):
        return "quota" if "insufficient_quota" in (getattr(err, "code", None), getattr(err, "type", None)) else "rate_limit"
    if isinstance(err, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return "auth"
    if isinstance(err, openai.APIStatusError):
        status = getattr(err, "status_code", 0) or 0
        return "quota" if status == 402 else "server" if status >= 500 else "refused"
    if isinstance(err, httpx.TransportError):
        return "network"
    return "unknown"  # e.g. both requests of a reply ended without a word


def _sarvam_kind(err, detail: str) -> str:
    status = getattr(err, "status_code", None)
    if status is None and (m := _SARVAM_STATUS.search(detail)):
        status = int(m.group(1))
    if status == 402 or _SARVAM_NO_CREDIT.search(detail):
        return "quota"
    if status in (401, 403):
        return "auth"
    if status == 429:
        return "rate_limit"
    if status and status >= 500:
        return "server"
    if isinstance(err, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(err, (httpx.TransportError, ConnectionError)):
        return "network"
    return "refused" if status else "unknown"


def _transport_error(err) -> httpx.TransportError | None:
    """The httpx transport error behind a provider error, however many times it was wrapped (make_call wraps api's)."""
    seen = 0
    while err is not None and seen < 6:
        if isinstance(err, httpx.TransportError):
            return err
        err, seen = err.__cause__ or err.__context__, seen + 1
    return None


def _phone_kind(err) -> str:
    cause = _transport_error(err)
    if cause is not None or getattr(err, "transport", False):
        return "timeout" if isinstance(cause, httpx.TimeoutException) else "network"
    status = getattr(err, "status", None)
    if status == 429:
        return "rate_limit"
    if status and status >= 500:
        return "server"
    if status == 401:  # our key: both providers answer 401 to a wrong auth id or token
        return "auth"
    if status == 402:
        return "quota"
    # 403 and any other 4xx refuse this one call (plivo.py reads Plivo's 403 as "not allowed for this account", e.g. a
    # trial account calling a number it has not verified): the call's own failure, not a stopped account (roadmap R24)
    return "refused" if status else "unknown"
