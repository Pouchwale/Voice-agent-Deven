"""Access control for the dashboard API and WebSockets.

Rules (phone webhooks under /plivo/* and /vobiz/* are NOT covered here; they carry per-call HMAC tokens):
  * Direct local use (browser on this machine -> localhost, no proxy headers) needs no login,
    so the normal desktop setup keeps working with zero friction.
  * Anything else (through the ngrok tunnel, another PC, a server deployment) needs a session
    cookie (POST /api/auth/login with DASHBOARD_PASSWORD) or `Authorization: Bearer <password>`.
    With no DASHBOARD_PASSWORD set, remote access is refused outright.
  * Browser requests from foreign origins are refused (CSRF / cross-site WebSocket protection).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlsplit

from .config import get_settings

settings = get_settings()
COOKIE = "va_session"
SESSION_TTL = 7 * 24 * 3600
PUBLIC_PATHS = ("/api/health", "/api/auth/")
PROTECTED_PREFIXES = ("/api/", "/ws/")
PROTECTED_EXACT = ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host")


def _data_dir() -> Path:
    return settings.recordings_dir.parent  # backend/data (tests: their temp folder)


def _random_key() -> bytes:
    """A random key kept in the data folder (made once). Security S2: the session key used to be derived from the
    password alone, so one copied cookie allowed a fast offline guess of the password."""
    path = _data_dir() / "session.key"
    try:
        key = path.read_bytes()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_bytes(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(key)
    except OSError:
        pass  # this process still uses it; a restart makes a new one (everyone logs in again)
    return key


_KEY: list[bytes] = []


def _secret() -> bytes:
    """The random key plus the password: changing DASHBOARD_PASSWORD still ends every session."""
    if not _KEY:
        _KEY.append(_random_key())
    return hashlib.sha256(_KEY[0] + b"va-session:" + settings.dashboard_password.encode()).digest()


# ------------------------------------------------------------------ logout ends a session on the server too
_REVOKED_FILE = "sessions-revoked.json"


def _revoked() -> dict[str, float]:
    try:
        data = json.loads((_data_dir() / _REVOKED_FILE).read_text(encoding="utf-8"))
        now = time.time()
        return {k: float(v) for k, v in data.items() if float(v) > now}
    except (OSError, ValueError, AttributeError):
        return {}


def revoke_session(value: str | None) -> None:
    """Logout: this cookie stops working at once, even if a copy of it is kept somewhere."""
    if not value or "." not in value:
        return
    issued = value.split(".", 1)[0]
    if not issued.isdigit():
        return
    data = _revoked()
    data[hashlib.sha256(value.encode()).hexdigest()] = int(issued) + SESSION_TTL
    try:
        (_data_dir() / _REVOKED_FILE).write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def make_session() -> str:
    """"<issued>.<random>.<signature>": the random part makes every session its own (so a logout ends only that one)."""
    head = f"{int(time.time())}.{secrets.token_hex(8)}"
    sig = hmac.new(_secret(), head.encode(), hashlib.sha256).hexdigest()
    return f"{head}.{sig}"


def valid_session(value: str | None) -> bool:
    if not value or not settings.dashboard_password or value.count(".") != 2:
        return False
    issued, nonce, sig = value.split(".")
    if not issued.isdigit() or time.time() - int(issued) > SESSION_TTL:
        return False
    expected = hmac.new(_secret(), f"{issued}.{nonce}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected) and hashlib.sha256(value.encode()).hexdigest() not in _revoked()


def password_ok(candidate: str | None) -> bool:
    return bool(settings.dashboard_password) and hmac.compare_digest(
        (candidate or "").encode(), settings.dashboard_password.encode())


def is_direct_local(client_host: str | None, headers: dict[str, str]) -> bool:
    """Loopback peer with no proxy headers. ngrok always adds X-Forwarded-For, so tunnel
    traffic (which also arrives from 127.0.0.1) is never treated as local."""
    return (client_host or "") in LOCAL_HOSTS and not any(h in headers for h in PROXY_HEADERS)


def _cookies(headers: dict[str, str]) -> dict[str, str]:
    out = {}
    for part in headers.get("cookie", "").split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            out[k] = v
    return out


def authorized(client_host: str | None, headers: dict[str, str]) -> bool:
    if is_direct_local(client_host, headers) and not settings.require_login_local:
        return True
    if valid_session(_cookies(headers).get(COOKIE)):
        return True
    auth = headers.get("authorization", "")
    return auth.lower().startswith("bearer ") and password_ok(auth[7:].strip())


def needs_auth(path: str) -> bool:
    if path.startswith(PUBLIC_PATHS):
        return False
    return path.startswith(PROTECTED_PREFIXES) or path in PROTECTED_EXACT


# ------------------------------------------------------------------ which host names may be asked for
def allowed_hosts() -> set[str]:
    """This PC's own names, the public tunnel's host (PUBLIC_BASE_URL), and ALLOWED_HOSTS (comma-separated)."""
    hosts = {"localhost", "127.0.0.1", "::1"}
    for url in (settings.public_base_url,):
        host = urlsplit(url).hostname
        if host:
            hosts.add(host.lower())
    hosts.update(h.strip().lower() for h in settings.allowed_hosts.split(",") if h.strip())
    return hosts


def host_allowed(host_header: str) -> bool:
    host = (host_header or "").strip().lower()
    if host.startswith("["):  # [::1]:8100
        host = host[1:host.find("]")] if "]" in host else host
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return bool(host) and host in allowed_hosts()


def guess_ip(client: str | None, headers: dict[str, str]) -> str:
    """The peer, or behind the tunnel the LAST X-Forwarded-For entry (the one the proxy appended)."""
    forwarded = [p.strip() for p in headers.get("x-forwarded-for", "").split(",") if p.strip()]
    return forwarded[-1] if (client or "") in LOCAL_HOSTS and forwarded else (client or "?")


# ------------------------------------------------------------------ login rate limit
_attempts: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))


def login_allowed(ip: str) -> bool:
    """At most 5 attempts per minute per client."""
    now = time.time()
    q = _attempts[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= 5:
        return False
    q.append(now)
    return True


class AccessGuard:
    """Pure ASGI middleware covering both HTTP and WebSocket scopes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if settings.host_check and not host_allowed(headers.get("host", "")):
            # Security S2: DNS rebinding. A web page whose name is pointed at 127.0.0.1 arrives here as a local,
            # header-less request; its Host header still names the page's own site, so it is refused here.
            return await self._deny(scope, receive, send, 421, "Unknown host name")
        if not needs_auth(scope.get("path", "")):
            return await self.app(scope, receive, send)
        client = (scope.get("client") or (None, None))[0]
        is_ws = scope["type"] == "websocket"
        origin = headers.get("origin")
        if origin and origin not in settings.cors_origin_list and (is_ws or scope.get("method") not in SAFE_METHODS):
            return await self._deny(scope, receive, send, 403, "Request from an unknown website was blocked")
        if scope.get("method") == "OPTIONS" or authorized(client, headers):
            return await self.app(scope, receive, send)
        if headers.get("authorization", "").lower().startswith("bearer ") and not login_allowed(guess_ip(client, headers)):
            # a wrong password in the header counts like a wrong login: 5 a minute per client (security S2)
            return await self._deny(scope, receive, send, 429, "Too many attempts, wait a minute")
        detail = ("Login required" if settings.dashboard_password
                  else "Remote access is disabled: set DASHBOARD_PASSWORD in backend/.env")
        return await self._deny(scope, receive, send, 401, detail)

    @staticmethod
    async def _deny(scope, receive, send, status: int, detail: str) -> None:
        if scope["type"] == "websocket":
            # Accept, then close with 1008 (policy violation): a handshake rejection only reaches
            # browsers as an opaque 1006, and the dashboard needs 1008 to know it must log in.
            # Nothing is ever sent between accept and close.
            message = await receive()
            if message.get("type") == "websocket.connect":
                await send({"type": "websocket.accept"})
                await send({"type": "websocket.close", "code": 1008, "reason": detail[:120]})
            return
        body = json.dumps({"detail": detail}).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


# ------------------------------------------------------------------ request size (security S2)
WEBHOOK_PREFIXES = ("/plivo/", "/vobiz/")
WEBHOOK_MAX_BYTES = 256 * 1024          # a provider's webhook is a few hundred bytes
REQUEST_MAX_BYTES = 25 * 1024 * 1024    # the largest upload (a lead list) is capped at 20 MB after receipt


class BodyLimit:
    """Refuses a request body over the limit before it is read into memory or spooled to disk: the webhooks are public
    through the tunnel, so a stranger could otherwise send gigabytes to the PC that runs the calls."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = WEBHOOK_MAX_BYTES if scope.get("path", "").startswith(WEBHOOK_PREFIXES) else REQUEST_MAX_BYTES
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    if int(v) > limit:
                        return await _too_large(send)
                except ValueError:
                    return await _too_large(send)
        seen = 0

        async def counted():
            nonlocal seen
            message = await receive()
            if message.get("type") == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise _TooLarge()
            return message

        try:
            await self.app(scope, counted, send)
        except _TooLarge:
            await _too_large(send)


class _TooLarge(Exception):
    pass


async def _too_large(send) -> None:
    body = b'{"detail": "Request too large"}'
    try:
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
    except Exception:  # noqa: BLE001  (a response already started: nothing more can be said)
        pass
