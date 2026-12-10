"""
Sign-in is one knob, auth.enabled. False: the console opens straight to home with full rights (no sign-in
page). True: any directory user who authenticates gets in as a viewer (or the role the Users page gives
them); auth.admin_users are admins; only admins add or remove databases and users.
On: POST /api/auth/login checks the password with an LDAP simple bind and sets the session as an
HttpOnly cookie (script never sees it); scripts may send `Authorization: Bearer <token>` instead.

The token is stdlib HMAC-SHA256 over {"u": user, "exp", "jti"}, keyed by the secret in auth.secret_env.
It carries identity only: the role is read from the users table on every request, so a change applies
at once. Login writes nothing but last_login_at.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from shared.config import load_config

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])

# Reachable without a session: the login itself, health checks, the brand for the login page,
# and agent-tools (own X-Agent-Tools-Key check, called by machines, not people).
PUBLIC_PREFIXES = ("/api/auth/", "/api/health", "/api/brand", "/api/agent-tools/")

_generated_secret = secrets.token_bytes(32)


def _secret() -> bytes:
    value = os.environ.get(load_config().auth.secret_env)
    if not value:
        return _generated_secret  # per process: sessions end on restart
    return value.encode("utf-8")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


COOKIE = "polyvigil_session"
# One message for wrong name, wrong password, unknown user: anything finer lets the form enumerate accounts.
FAILED = "Sign-in failed. Check your user name and password."


def canonical_username(raw: str) -> str:
    """DOMAIN\\Name, name@domain and Name are one person: the directory ignores case, Postgres keys do not."""
    name = (raw or "").strip()
    if "\\" in name:
        name = name.rsplit("\\", 1)[-1]
    if "@" in name:
        name = name.split("@", 1)[0]
    return name.strip().lower()


def make_token(user: str, hours: float) -> str:
    body = _b64(json.dumps({"u": user, "exp": int(time.time() + hours * 3600),
                            "jti": secrets.token_hex(8)}).encode("utf-8"))
    sig = _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_token(token: str) -> str | None:
    """User name for a valid, unexpired token; None otherwise."""
    try:
        body, sig = token.split(".", 1)
        expected = _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(_unb64(body))
        return data["u"] if data["exp"] > time.time() else None
    except (ValueError, KeyError, TypeError):
        return None


def current_user(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return read_token(header[7:])
    return read_token(request.cookies.get(COOKIE, ""))


async def auth_middleware(request: Request, call_next):
    cfg = load_config().auth
    path = request.url.path
    if (not active() or request.method == "OPTIONS" or not path.startswith("/api/")
            or path.startswith(PUBLIC_PREFIXES)):
        return await call_next(request)
    user = current_user(request)
    if not user:
        return JSONResponse({"detail": "Sign-in required"}, status_code=401)
    request.state.user = user
    return await call_next(request)


def ldap_bind(username: str, password: str) -> bool:
    """True when the directory accepts this user name and password."""
    import ldap3
    from ldap3.core.exceptions import LDAPException
    from ldap3.utils.dn import escape_rdn

    ldap_cfg = load_config().auth.ldap
    if not ldap_cfg.url:
        raise HTTPException(503, "auth.enabled is true but auth.ldap.url is empty")
    # An empty password is an "unauthenticated bind" that many servers accept: refuse it.
    if not username or not password:
        return False
    template = ldap_cfg.user_dn_template
    # DN templates need RDN escaping; UPN / DOMAIN\\user templates take the name as typed.
    name = escape_rdn(username) if "=" in template else username
    bind_dn = template.replace("{username}", name)
    server = ldap3.Server(ldap_cfg.url, connect_timeout=ldap_cfg.timeout_seconds)
    try:
        conn = ldap3.Connection(server, user=bind_dn, password=password,
                                receive_timeout=ldap_cfg.timeout_seconds, raise_exceptions=False)
        if ldap_cfg.start_tls:
            conn.open()
            conn.start_tls()
        ok = conn.bind()
        conn.unbind()
        return bool(ok)
    except LDAPException as exc:
        logger.warning("LDAP bind error for %s: %s", bind_dn, exc)
        raise HTTPException(503, "Directory server not reachable") from exc


ROLES = ("viewer", "operator", "admin")


def active() -> bool:
    """The knob: auth.enabled."""
    return load_config().auth.enabled


def role_of(user: str | None) -> str:
    """viewer < operator < admin. Sign-in not active: everyone is admin. auth.admin_users are always
    admins; users on the Users page get their role; any other directory user is a viewer."""
    from shared.db import session_scope
    from shared.models import User

    cfg = load_config().auth
    if not active():
        return "admin"
    name = (user or "").lower()
    if name and name in {u.lower() for u in cfg.admin_users}:
        return "admin"
    with session_scope() as db:
        row = db.get(User, name) if name else None
        if row:
            return row.role
    return "viewer"


def require_role(request: Request, needed: str) -> str | None:
    """403 unless the signed-in user's role reaches `needed`. Returns the user name."""
    user = getattr(request.state, "user", None)
    if ROLES.index(role_of(user)) < ROLES.index(needed):
        raise HTTPException(403, f"This needs the {needed} role")
    return user


class LoginBody(BaseModel):
    username: str
    password: str


@router.get("/status")
def status(request: Request):
    on = active()
    user = current_user(request) if on else None
    return {"enabled": on, "user": user, "role": role_of(user) if (user or not on) else None}


@router.post("/login")
def login(body: LoginBody, request: Request):
    cfg = load_config().auth
    if not active():
        raise HTTPException(400, "Sign-in is switched off (auth.enabled: false)")
    username = canonical_username(body.username)
    if not username or not ldap_bind(username, body.password):
        logger.info("Sign-in rejected for %r", username)
        from api.audit import record
        record(username or "(empty)", "sign_in_failed", request=request, status=401)
        raise HTTPException(401, FAILED)
    _touch_login(username)
    from api.audit import record
    record(username, "signed_in", request=request, status=200)
    token = make_token(username, cfg.session_hours)
    resp = JSONResponse({"token": token, "user": username, "role": role_of(username)})
    secure = cfg.cookie_secure if cfg.cookie_secure is not None else request.url.scheme == "https"
    resp.set_cookie(COOKIE, token, max_age=cfg.session_hours * 3600, httponly=True, secure=secure,
                    samesite="strict", path="/")
    return resp


@router.post("/logout")
def logout(request: Request):
    user = current_user(request)
    if user:
        from api.audit import record
        record(user, "signed_out", request=request, status=200)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


def _touch_login(username: str) -> None:
    """Every directory sign-in is recorded, so the Users page lists everyone who has signed in: a new
    person starts as viewer (admin when auth.admin_users names them); a config admin's row is kept admin.
    Roles an admin set on the Users page are never touched here."""
    import datetime as dt

    from shared.db import session_scope
    from shared.models import User

    name = username.lower()
    config_admin = name in {u.lower() for u in load_config().auth.admin_users}
    with session_scope() as db:
        row = db.get(User, name)
        if row is None:
            row = User(username=name, role="admin" if config_admin else "viewer", added_by="directory")
            db.add(row)
        elif config_admin and row.role != "admin":
            row.role = "admin"
        row.last_login_at = dt.datetime.utcnow()
