"""Failure handling helpers (SUPER S3-4).

Every log line written inside a call names it: "[call <uuid>]" (and "line <n>" once the session says which customer
line it is on). The call is set once, when call_manager.register() takes the session, and every task the call starts
afterwards (its speech and voice sockets, the readers, the analysis) inherits it through a context variable, so code
that never passes the uuid by hand (sarvam.py, the readers, llm.py) is tagged too. Lines outside a call are unchanged.
"""
from __future__ import annotations

import logging
from contextvars import ContextVar

_CALL: ContextVar[str | None] = ContextVar("heer_call", default=None)
_LINE: ContextVar[int | None] = ContextVar("heer_line", default=None)
FORMAT = "%(asctime)s %(levelname)s %(name)s:%(call)s %(message)s"


def in_call(uuid: str | None) -> None:
    """This task (and every task it starts from now on) works for this call."""
    _CALL.set(uuid)
    _LINE.set(None)


def on_line(n: int | None) -> None:
    """The customer line (B1's message id) this task is working on: for the session (a request to CHAT_1 / CHAT_2)."""
    _LINE.set(n)


def current() -> tuple[str | None, int | None]:
    return _CALL.get(), _LINE.get()


class CallTag(logging.Filter):
    """Adds record.call: " [call <uuid>]", " [call <uuid> line <n>]" or "" outside a call. Never drops a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        call, line = _CALL.get(), _LINE.get()
        record.call = "" if not call else f" [call {call}{f' line {line}' if line else ''}]"
        return True


def tag_handler(handler: logging.Handler) -> None:
    if not any(isinstance(f, CallTag) for f in handler.filters):
        handler.addFilter(CallTag())
    handler.setFormatter(logging.Formatter(FORMAT))


def install_log_tags() -> None:
    """At start-up: the console and the log file (main._log_to_file) show the call on each line."""
    for handler in logging.getLogger().handlers:
        tag_handler(handler)
