"""Dashboard login (needed only for access from outside this computer)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from ..config import get_settings
from ..security import (COOKIE, LOCAL_HOSTS, SESSION_TTL, authorized, is_direct_local, login_allowed, make_session,
                        password_ok, revoke_session)

router = APIRouter(prefix="/api/auth", tags=["auth"])
settings = get_settings()


class Login(BaseModel):
    password: str


def _headers(request: Request) -> dict[str, str]:
    return {k.lower(): v for k, v in request.headers.items()}


@router.get("/status")
def status(request: Request):
    client = request.client.host if request.client else None
    return {
        "authenticated": authorized(client, _headers(request)),
        # "local" = this browser is exempt from login (direct use on this computer, unless
        # REQUIRE_LOGIN_LOCAL is on). The dashboard skips the login page when it is true.
        "local": is_direct_local(client, _headers(request)) and not settings.require_login_local,
        "password_set": bool(settings.dashboard_password),
    }


def client_ip(request: Request) -> str:
    """Who is trying to log in, for the attempt limit (SUPER S3-5). The peer's own address, unless the peer is this PC
    (the tunnel's agent): then the LAST X-Forwarded-For entry, the one the proxy appended. The first entry is written by
    the client itself, so keying on it let a new forged value per attempt guess without limit."""
    peer = request.client.host if request.client else "?"
    forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    return forwarded[-1] if peer in LOCAL_HOSTS and forwarded else peer


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    ip = client_ip(request)
    if not login_allowed(ip):
        raise HTTPException(429, "Too many attempts, wait a minute")
    if not settings.dashboard_password:
        raise HTTPException(400, "No DASHBOARD_PASSWORD is configured in backend/.env")
    if not password_ok(body.password):
        raise HTTPException(401, "Wrong password")
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(COOKIE, make_session(), max_age=SESSION_TTL, httponly=True, samesite="lax",
                        secure=secure, path="/")
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response):
    revoke_session(request.cookies.get(COOKIE))  # the cookie stops working on the server too (security S2)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}
