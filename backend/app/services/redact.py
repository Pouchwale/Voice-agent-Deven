"""Secrets and phone numbers never leave in a log line or a stored error text (security release S1, 14 Dec 2026).

Two layers:
  * the exact value of every configured secret (keys, tokens, passwords, alert URLs: from the settings and from the
    keys file itself, so a key the code doesn't use yet, such as ElevenLabs, is covered too) is replaced by
    "<hidden:NAME>";
  * shapes that carry a secret whatever its value: a Telegram bot token, a Slack/Google Chat webhook path, key= or
    token= in a query string, a Bearer header, the 32-character per-call token in our own webhook paths.

Phone numbers (Indian mobiles) keep only their last two digits in the log: "+91 xxxxxxxx12". Stored call data
(the leads, the transcripts) is not touched: this is for logs and error texts only.

`LogRedactor` is installed on the console and file handlers at start-up (main.py), and on uvicorn's own handlers, so a
line is cleaned whichever library wrote it.
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

from ..config import get_settings

MIN_SECRET_LEN = 8
_SECRET_NAME = re.compile(r"(?i)(key|token|secret|password|auth_id)(?!.*keyterms)")
_URL_SECRET_FIELDS = ("alert_webhook_url", "alert_ntfy_url", "alert_heartbeat_url")
_NOT_SECRET = {"sarvam_stt_keyterms", "inbound_token_salt"}

_SHAPES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"bot\d{5,}:[A-Za-z0-9_\-]{20,}"), "bot<hidden>"),  # api.telegram.org/bot<id>:<token>/...
    (re.compile(r"(hooks\.slack\.com/services/)[^\s'\"]+"), r"\1<hidden>"),
    (re.compile(r"(?i)\b((?:api_?)?key|token|sig|signature|secret|password|access_token)=[^&\s'\"]+"), r"\1=<hidden>"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{8,}"), r"\1 <hidden>"),
    (re.compile(r"(?<=/)[0-9a-f]{32}(?=[/?\s'\"]|$)"), "<token>"),  # per-call / inbound webhook tokens (plivo.url_token)
    (re.compile(r"\bsk[-_][A-Za-z0-9_\-]{16,}"), "sk-<hidden>"),  # any OpenAI/ElevenLabs-style key
]
_PHONE = re.compile(r"(?<![\d])(\+?91[\s\-]?)?([6-9]\d{7})(\d{2})(?![\d])")


def _env_file_secrets(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return out
    for line in text.splitlines():
        m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if not m:
            continue
        name, value = m.group(1), m.group(2).strip().strip("'\"")
        if name.lower() in _NOT_SECRET:
            continue
        if (_SECRET_NAME.search(name) or name.lower() in _URL_SECRET_FIELDS) and len(value) >= MIN_SECRET_LEN:
            out[name.upper()] = value
    return out


@lru_cache(maxsize=1)
def _secrets() -> tuple[tuple[str, str], ...]:
    """(value, NAME) pairs, longest value first (a value that contains another is replaced whole)."""
    s = get_settings()
    found: dict[str, str] = {}
    for name, value in s.model_dump().items():
        if not isinstance(value, str) or name in _NOT_SECRET or len(value.strip()) < MIN_SECRET_LEN:
            continue
        if _SECRET_NAME.search(name) or name in _URL_SECRET_FIELDS:
            found[name.upper()] = value.strip()
    from ..config import ENV_FILE  # noqa: PLC0415

    found.update({k: v for k, v in _env_file_secrets(Path(ENV_FILE)).items() if k not in found})
    pairs = {(v, k) for k, v in found.items()}
    return tuple(sorted(pairs, key=lambda p: -len(p[0])))


def reset_cache() -> None:
    """Tests that change a secret setting call this."""
    _secrets.cache_clear()


def mask_phone(text: str) -> str:
    return _PHONE.sub(lambda m: "+91 xxxxxxxx" + m.group(3), text)


def redact(text: object, *, phones: bool = True) -> str:
    """The text with every configured secret, secret-carrying shape and (by default) phone number hidden."""
    out = str(text)
    for value, name in _secrets():
        if value in out:
            out = out.replace(value, f"<hidden:{name}>")
    for rx, repl in _SHAPES:
        out = rx.sub(repl, out)
    return mask_phone(out) if phones else out


def error_text(e: BaseException, limit: int = 200) -> str:
    """A failure as it may be stored or shown: its kind and HTTP status, plus its message with secrets hidden."""
    code = getattr(e, "status_code", None)
    resp = getattr(e, "response", None)
    if code is None and resp is not None:
        code = getattr(resp, "status_code", None)
    head = f"{type(e).__name__}{f' {code}' if isinstance(code, int) else ''}"
    msg = redact(e)
    return (f"{head}: {msg}" if msg else head)[:limit]


class LogRedactor(logging.Filter):
    """Cleans each record once, before any handler formats it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_redacted", False):
            return True
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001  (a broken format string: leave it to logging's own error report)
            return True
        clean = redact(message)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        record.msg, record.args = clean, None
        record._redacted = True
        return True


def install(logger_names: tuple[str, ...] = ("", "uvicorn", "uvicorn.error", "uvicorn.access")) -> None:
    """Put the redactor on every handler of these loggers (idempotent), and quiet the HTTP client's request log
    (it writes each full URL, tokens included, at INFO)."""
    redactor = LogRedactor()
    for name in logger_names:
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(f, LogRedactor) for f in handler.filters):
                handler.addFilter(redactor)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
