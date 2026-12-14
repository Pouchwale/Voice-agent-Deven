"""Plivo's own request signature on its webhooks (security S2, 14 Dec 2026).

Our webhook URLs already carry a secret token, but the inbound one never changes: whoever learns it could fake
inbound calls. Plivo signs every request it sends (X-Plivo-Signature-V3 + X-Plivo-Signature-V3-Nonce: HMAC-SHA256
with our auth token over the URL it called, its POST parameters and the nonce), which a forger can't produce.

PLIVO_SIGNATURE (config.plivo_signature):
  "log"     (default) every Plivo webhook is checked and the result logged ("plivo signature: ok / MISMATCH /
            missing"); nothing is refused. Our reconstruction of the URL Plivo called (PUBLIC_BASE_URL + path +
            query) must first be seen to agree with Plivo on real calls;
  "enforce" a missing or wrong signature is refused (403);
  "off"     no check.
The counts since start-up are in `stats()`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
from collections import Counter
from typing import Mapping
from urllib.parse import parse_qsl, urlsplit

from ..config import get_settings

log = logging.getLogger("webhook_signature")
settings = get_settings()
_STATS: Counter = Counter()


def _sorted_params(params: Mapping[str, str], post: bool) -> str:
    keys = sorted(params)
    if post:  # POST: key and value glued together, in key order
        return "".join(f"{k}{params[k]}" for k in keys)
    return "&".join(f"{k}={params[k]}" for k in keys)


def base_string(method: str, url: str, params: Mapping[str, str]) -> str:
    """What Plivo signs (its SDK's signature_v3): the URL without its query, then its query parameters sorted,
    then for a POST its body parameters sorted."""
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}{parts.path}"
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    if method.upper() == "GET":
        query.update({k: str(v) for k, v in params.items()})
        q = _sorted_params(query, post=False)
        return f"{base}?{q}" if q else base
    q = _sorted_params(query, post=False)
    body = _sorted_params({k: str(v) for k, v in params.items()}, post=True)
    if q:
        base = f"{base}?{q}"
        if body:
            base += "."
    elif body:
        base += "?"  # Plivo's SDK marks the start of the body parameters the same way with no query
    return base + body


def expected(auth_token: str, method: str, url: str, params: Mapping[str, str], nonce: str) -> str:
    msg = f"{base_string(method, url, params)}.{nonce}".encode()
    return base64.b64encode(hmac.new(auth_token.encode(), msg, hashlib.sha256).digest()).decode()


def public_url(path: str, query: str) -> str:
    """The URL Plivo called: our public base (the tunnel) + the path it reached + its query string."""
    base = settings.public_base_url.rstrip("/")
    return f"{base}{path}" + (f"?{query}" if query else "")


def check(method: str, path: str, query: str, headers: Mapping[str, str], params: Mapping[str, str]) -> bool:
    """True when the request may go on. In "log" mode always True (the result is only recorded)."""
    mode = (settings.plivo_signature or "log").lower()
    if mode == "off" or not settings.plivo_auth_token:
        return True
    sig = headers.get("x-plivo-signature-v3", "")
    nonce = headers.get("x-plivo-signature-v3-nonce", "")
    if not sig or not nonce:
        result = "missing"
    else:
        want = expected(settings.plivo_auth_token, method, public_url(path, query), params, nonce)
        result = "ok" if any(hmac.compare_digest(want, s.strip()) for s in sig.split(",")) else "MISMATCH"
    _STATS[result] += 1
    log.info("plivo signature: %s (%s %s; mode %s)", result, method, path.split("/")[2] if path.count("/") > 1 else path, mode)
    return result == "ok" or mode != "enforce"


def stats() -> dict[str, int]:
    return dict(_STATS)
