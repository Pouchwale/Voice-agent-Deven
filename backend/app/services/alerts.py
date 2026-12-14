"""Alerts: tell a person when something needs them (audit 2026-12-02, P-4; WS3 of the P0 plan).

Until now every outage was found by somebody looking at the dashboard: the backend was down for about three quarters of
the calling hours between 24 Nov and 2 Dec, both AI and voice credit ran out on 30 Nov, and on 2 Dec the backend stopped
at about 14:52 and stayed down until a person noticed.

What is sent, each subject (the key) at most once per `alert_repeat_min`:
  * OpenAI or Sarvam out of credit, or a key rejected (calls are held or end at once until a person acts)
  * 3 calls ending in a provider error within 10 minutes, on any line (campaign, manual, inbound)
  * a campaign paused by a breaker or a pre-dial refusal (its list is waiting)
  * the ngrok tunnel offline when a call was about to be dialed
  * the backend starting again after it stopped without a clean shutdown (terminal closed, crash, PC switched off)

Channels, from backend/.env: email over SMTP (the standard library's smtplib) and/or a team chat's incoming webhook
(httpx, already a dependency). With neither, an alert is only logged and kept in the alerts table. Delivery runs in the
background with a time limit, so a channel that is down never touches a call. Alert texts carry no customer details
(no names, numbers or words they said): only providers, campaigns, times and what to do. ALERTS_ENABLED=false switches
sending off (the rollback): alerts are then only logged.
"""
from __future__ import annotations

import asyncio
import logging
import smtplib
import socket
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

import httpx

from ..config import get_settings
from ..db import SessionLocal
from ..models import Alert
from .events import spawn
from .repo import run_db
from . import redact

log = logging.getLogger("alerts")
settings = get_settings()

DELIVERY_TIMEOUT_SEC = 10.0  # per channel: a mail server or chat that hangs is given up on after this
IST = timezone(timedelta(hours=5, minutes=30))
_last_sent: dict[str, float] = {}  # key -> when it was last sent (monotonic), for alert_repeat_min


def channels() -> list[str]:
    """The channels set up in backend/.env, in sending order."""
    out = []
    if settings.smtp_host and _recipients():
        out.append("email")
    if settings.alert_webhook_url:
        out.append("webhook")
    if settings.alert_telegram_token and settings.alert_telegram_chat_id:  # roadmap A3: any channel the team reads
        out.append("telegram")
    if settings.alert_ntfy_url:
        out.append("ntfy")
    if settings.alert_whatsapp_token and settings.alert_whatsapp_phone_id and _whatsapp_to():
        out.append("whatsapp")
    return out


def _whatsapp_to() -> list[str]:
    return ["".join(c for c in a if c.isdigit()) for a in (settings.alert_whatsapp_to or "").split(",") if a.strip()]


def _recipients() -> list[str]:
    return [a.strip() for a in (settings.alert_email_to or "").split(",") if a.strip()]


def reset() -> None:
    """Forget which alerts were sent (tests)."""
    _last_sent.clear()


def alert(kind: str, text: str, *, key: str | None = None, severity: str = "error") -> bool:
    """Send an alert without waiting for it. False when nothing is sent: the same key was alerted within the repeat
    window, or alerts are switched off. Never raises: safe to call from a call's own code path."""
    try:
        if not settings.alerts_enabled:
            log.warning("ALERT (not sent: ALERTS_ENABLED is off) %s: %s", kind, text)
            return False
        key = key or kind
        now = time.monotonic()
        last = _last_sent.get(key)
        if last is not None and now - last < max(0, settings.alert_repeat_min) * 60:
            log.info("alert %s not repeated (%.0f s since the last): %s", key, now - last, text)
            return False
        log.warning("ALERT %s: %s", kind, text)
        try:
            asyncio.get_running_loop()
        except RuntimeError:  # no event loop in this thread (a worker thread): deliver from a thread of its own
            threading.Thread(target=lambda: asyncio.run(_deliver(kind, severity, text, hold=(key, now))), daemon=True).start()
        else:
            spawn(_deliver(kind, severity, text, hold=(key, now)))
        _last_sent[key] = now  # only once it is on its way: an alert that could not be queued is not held back
        return True
    except Exception:  # noqa: BLE001
        log.exception("alert %s could not be queued", kind)
        return False


async def send_test() -> dict[str, str]:
    """A test alert through every channel, waited for (Settings / API: check the set-up)."""
    return await _deliver("test", "info", "Test alert from Tara: if you can read this, alerts reach you here.")


async def send_now(kind: str, text: str, severity: str = "error") -> dict[str, str] | None:
    """Deliver at once and wait: for another process (backend/tools/send_alert.py, run by the supervisor when the backend
    itself can't send anything because it does not start). None when alerts are switched off."""
    if not settings.alerts_enabled:
        log.warning("ALERT (not sent: ALERTS_ENABLED is off) %s: %s", kind, text)
        return None
    log.warning("ALERT %s: %s", kind, text)
    return await _deliver(kind, severity, text)


async def _deliver(kind: str, severity: str, text: str, hold: tuple[str, float] | None = None) -> dict[str, str]:
    """Every channel in turn. hold: the repeat hold alert() started for it, lifted again when no channel delivered
    (SUPER S3-4: an alert nobody received must not silence the next one)."""
    results: dict[str, str] = {}
    subject, body = _compose(kind, text)
    for channel in channels():
        try:
            if channel == "email":
                await asyncio.wait_for(asyncio.to_thread(_send_email, subject, body), DELIVERY_TIMEOUT_SEC)
            else:
                await asyncio.wait_for(SENDERS[channel](f"{subject}\n{body}"), DELIVERY_TIMEOUT_SEC)
            results[channel] = "sent"
        except Exception as e:  # noqa: BLE001  (a channel that is down must never reach a caller)
            # the error's own text can quote the channel's URL, which holds its token (a Telegram bot token, a
            # webhook key): it is stored and shown on the dashboard, so only its kind and status, secrets hidden
            results[channel] = f"failed: {redact.error_text(e, 160)}"
            log.error("alert %s not delivered by %s: %s", kind, channel, results[channel])
    delivered = any(r == "sent" for r in results.values())
    if hold is not None and results and not delivered and _last_sent.get(hold[0]) == hold[1]:
        _last_sent.pop(hold[0], None)
    try:
        await run_db(_record, kind, severity, text, results)
    except Exception:  # noqa: BLE001
        log.exception("alert %s could not be recorded", kind)
    return results


def _compose(kind: str, text: str) -> tuple[str, str]:
    title = text.split(". ")[0].strip().rstrip(".")
    subject = f"[Tara] {title if len(title) <= 90 else title[:89] + '…'}"
    when = datetime.now(IST).strftime("%d %b %Y, %H:%M IST")
    body = f"{text}\n\nWhen: {when}\nKind: {kind}\nFrom: Tara backend on {socket.gethostname()}"
    return subject, body


def _send_email(subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.alert_email_from or settings.smtp_user or _recipients()[0]
    msg["To"] = ", ".join(_recipients())
    msg.set_content(body)
    if settings.smtp_port == 465:  # implicit TLS
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=DELIVERY_TIMEOUT_SEC,
                              context=ssl.create_default_context()) as smtp:
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
        return
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=DELIVERY_TIMEOUT_SEC) as smtp:
        if settings.smtp_starttls:
            smtp.starttls(context=ssl.create_default_context())
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=DELIVERY_TIMEOUT_SEC)


async def _send_webhook(text: str) -> None:
    """Google Chat and Slack incoming webhooks both take {"text": ...}."""
    async with _http() as client:
        resp = await client.post(settings.alert_webhook_url, json={"text": text})
        resp.raise_for_status()


async def _send_telegram(text: str) -> None:
    async with _http() as client:
        resp = await client.post(f"https://api.telegram.org/bot{settings.alert_telegram_token}/sendMessage",
                                 json={"chat_id": settings.alert_telegram_chat_id, "text": text[:4000]})
        resp.raise_for_status()


async def _send_ntfy(text: str) -> None:
    title, _, body = text.partition("\n")
    async with _http() as client:
        resp = await client.post(settings.alert_ntfy_url, content=(body or title).encode("utf-8"),
                                 headers={"Title": title.encode("ascii", "ignore").decode()[:200] or "Tara"})
        resp.raise_for_status()


async def _send_whatsapp(text: str) -> None:
    """WhatsApp Business Cloud API, a plain text message to each number (it arrives inside the 24 hours after that
    number last wrote to the business number, or with an approved template)."""
    async with _http() as client:
        for to in _whatsapp_to():
            resp = await client.post(
                f"https://graph.facebook.com/v21.0/{settings.alert_whatsapp_phone_id}/messages",
                headers={"Authorization": f"Bearer {settings.alert_whatsapp_token}"},
                json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text[:4000]}})
            resp.raise_for_status()


SENDERS = {"webhook": lambda text: _send_webhook(text), "telegram": lambda text: _send_telegram(text),
           "ntfy": lambda text: _send_ntfy(text), "whatsapp": lambda text: _send_whatsapp(text)}


# ---------------------------------------------------------------------- the outside check (roadmap A3)
TUNNEL_FAILS_TO_ALERT = 2  # checks in a row, a minute apart: an alert within about 2 minutes
_heartbeat: dict = {"fails": 0, "task": None}


async def tunnel_answers() -> str | None:
    """None when this backend answers through its public URL (the tunnel), else why not. It asks for the phone
    provider's /ping (routers/telephony.py, the same check preflight.py makes before a call): the tunnel's policy
    (ngrok-policy.yml) lets only /plivo/* and /vobiz/* through, so /api/health got the edge's 404 every time
    (SUPER S3-4). The reply must be this backend's "ok", not just any 200."""
    base = (settings.public_base_url or "").rstrip("/")
    if not base.startswith("https://"):
        return f"PUBLIC_BASE_URL is not a public https address ({base or 'empty'})"
    try:
        async with _http() as client:
            resp = await client.get(f"{base}/{settings.provider}/ping")
        if resp.status_code == 200 and resp.text.strip() == "ok":
            return None
        return f"the tunnel answered {resp.status_code}"
    except Exception as e:  # noqa: BLE001
        return f"the tunnel didn't answer ({type(e).__name__})"


async def heartbeat_once() -> str | None:
    """One outside check: the tunnel answers -> ping the dead-man service; it doesn't TUNNEL_FAILS_TO_ALERT times in a
    row -> alert (and no ping, so the outside service alerts as well). Returns the problem, or None."""
    problem = await tunnel_answers()
    if problem is None:
        _heartbeat["fails"] = 0
        if settings.alert_heartbeat_url:
            try:
                async with _http() as client:
                    await client.get(settings.alert_heartbeat_url)
            except Exception as e:  # noqa: BLE001  (the outside service notices the missing ping)
                log.warning("heartbeat ping failed: %s", e)
        return None
    _heartbeat["fails"] += 1
    log.warning("outside check %d failed: %s", _heartbeat["fails"], problem)
    if _heartbeat["fails"] == TUNNEL_FAILS_TO_ALERT:
        alert("tunnel_down", f"Tara can't be reached from outside: {problem}. Customers' calls can't reach it. Check "
              "that the PC is awake and the tunnel runs (ops/RUNBOOK-restart.md).", key="tunnel_down")
    return problem


async def heartbeat_loop() -> None:
    while True:
        try:
            await heartbeat_once()
        except Exception:  # noqa: BLE001
            log.exception("outside check failed")
        await asyncio.sleep(max(15, int(settings.alert_heartbeat_sec or 60)))


def start_heartbeat() -> bool:
    """Start the outside check (once), only for a public backend: a dev backend on localhost has no tunnel to check."""
    if (_heartbeat["task"] is not None or not settings.alert_outside_check
            or not (settings.public_base_url or "").startswith("https://")):
        return False
    _heartbeat["task"] = spawn(heartbeat_loop())
    return True


def _record(kind: str, severity: str, text: str, results: dict[str, str]) -> None:
    failures = [f"{ch}: {r}" for ch, r in results.items() if r != "sent"]
    with SessionLocal() as db:
        db.add(Alert(kind=kind[:40], severity=severity[:10], text=text, channels=",".join(results)[:60],
                     delivered=any(r == "sent" for r in results.values()),
                     error="; ".join(failures) if failures else (None if results else "no alert channel is set")))
        db.commit()


# ---------------------------------------------------------------------- a stop without a clean shutdown
def running_flag() -> Path:
    """Written when the backend starts and removed when it shuts down cleanly: still there at the next start means the
    last run ended some other way. (No flag at all is also the very first start: no alert for that.)"""
    return settings.recordings_dir.parent / "backend_running.flag"


def last_log_time(log_file: Path) -> str | None:
    """The time on the log's last line (the previous run's last sign of life), read before this run writes to it."""
    try:
        with open(log_file, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 4096))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if len(line) >= 19 and line[:4].isdigit() and line[4] == "-":
            return line[:19]
    return None


def previous_stop_was_clean() -> bool:
    """Read at start-up, before mark_running(): False when the previous run never reached a clean shutdown."""
    return not running_flag().exists()


def mark_running() -> None:
    try:
        running_flag().write_text(datetime.now(IST).isoformat(timespec="seconds"), encoding="utf-8")
    except OSError as e:
        log.warning("running flag not written (the next start can't tell a crash from a clean stop): %s", e)


def supervisor_note_path() -> Path:
    """Written by ops/heer-supervisor.ps1 just before it starts the backend again: why it had to (WS4a)."""
    return settings.recordings_dir.parent / "supervisor_note.txt"


def planned_restart_path() -> Path:
    """Written by POST /api/admin/restart just before a clean stop for an update: the supervisor then starts the
    backend again at once, with nothing to report (WS4b)."""
    return settings.recordings_dir.parent / "planned_restart.txt"


def take_supervisor_note() -> str | None:
    """The supervisor's note about the last restart, read once (the file is removed either way)."""
    path = supervisor_note_path()
    try:
        note = " ".join(path.read_text(encoding="utf-8-sig", errors="replace").split())[:300]
    except OSError:
        return None
    try:
        path.unlink()
    except OSError as e:
        log.warning("supervisor note not removed: %s", e)
    if note and not note.endswith("."):
        note += "."
    return note or None


def mark_clean_shutdown() -> None:
    try:
        running_flag().unlink(missing_ok=True)
    except OSError as e:
        log.warning("running flag not removed (the next start will report a stop without a clean shutdown): %s", e)
