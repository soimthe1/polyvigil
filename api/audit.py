"""Audit log: who changed what, when, from where. Every change made through the API (databases,
users, settings, resolved findings) and every sign-in is recorded; reads are not. Admins see it on
System > Audit log (GET /api/admin/audit). Kept 30 days like everything else (retention job)."""
from __future__ import annotations

import logging
import re

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from api.deps import get_db
from shared.db import session_scope
from shared.models import AuditEntry, Node

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin/audit", tags=["audit"])

# (method, path pattern) -> action key; the console words the key (i18n audit.action.<key>).
_ACTIONS = [
    ("POST", r"^/api/nodes/test$", "database_tested"),
    ("POST", r"^/api/nodes$", "database_added"),
    ("PUT", r"^/api/nodes/(\d+)$", "database_changed"),
    ("DELETE", r"^/api/nodes/(\d+)$", "database_removed"),
    ("POST", r"^/api/nodes/(\d+)/pause$", "monitoring_paused_or_resumed"),
    ("POST", r"^/api/nodes/(\d+)/check-now$", "check_run"),
    ("POST", r"^/api/findings/(\d+)/resolve$", "finding_resolved"),
    ("POST", r"^/api/findings/(\d+)/acknowledge$", "alert_dismissed"),
    ("POST", r"^/api/findings/acknowledge-all$", "alerts_dismissed"),
    ("POST", r"^/api/admin/users$", "user_added"),
    ("PATCH", r"^/api/admin/users/([^/]+)$", "user_role_changed"),
    ("DELETE", r"^/api/admin/users/([^/]+)$", "user_removed"),
    ("PUT", r"^/api/settings/ai$", "ai_settings_changed"),
    ("DELETE", r"^/api/settings/ai$", "ai_settings_reset"),
    ("POST", r"^/api/settings/ai/test$", "ai_settings_tested"),
]
# Questions and explanations are POSTs but change nothing.
_NOT_CHANGES = (r"^/api/ask", r"^/api/queries/[^/]+/explain$", r"^/api/auth/", r"^/api/agent-tools/")


def _classify(method: str, path: str) -> tuple[str, str | None] | None:
    if method not in ("POST", "PUT", "PATCH", "DELETE") or not path.startswith("/api/"):
        return None
    if any(re.match(p, path) for p in _NOT_CHANGES):
        return None
    for m, pattern, key in _ACTIONS:
        hit = re.match(pattern, path) if m == method else None
        if hit:
            return key, (hit.group(1) if hit.groups() else None)
    return "other_change", None


def _ip(request: Request) -> str | None:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else None)


def record(username: str | None, action: str, *, target: str | None = None, request: Request | None = None,
           status: int | None = None) -> None:
    """Write one entry. Never raises: an audit hiccup must not break the action itself (it is logged)."""
    from api.auth import role_of

    try:
        with session_scope() as db:
            db.add(AuditEntry(username=username or "local", role=role_of(username), action=action, target=target,
                              method=request.method if request else None, path=request.url.path if request else None,
                              status=status, ip=_ip(request) if request else None))
    except Exception:  # noqa: BLE001
        logger.exception("audit: could not record %s by %s", action, username)


async def audit_middleware(request: Request, call_next):
    what = _classify(request.method, request.url.path)
    if what is None:
        return await call_next(request)
    action, ref = what
    target = ref
    if ref and request.url.path.startswith("/api/nodes/"):  # name the database (read before a delete removes it)
        try:
            with session_scope() as db:
                node = db.get(Node, int(ref))
                target = node.name if node else ref
        except Exception:  # noqa: BLE001
            pass
    response = await call_next(request)
    if response.status_code < 400 or response.status_code == 403:  # done, or refused for lack of rights
        record(getattr(request.state, "user", None), action if response.status_code < 400 else f"{action}_refused",
               target=target, request=request, status=response.status_code)
    return response


@router.get("")
def list_audit(request: Request, limit: int = 200, user: str | None = None, db: Session = Depends(get_db)):
    from api.auth import require_role

    require_role(request, "admin")
    q = db.query(AuditEntry).order_by(AuditEntry.at.desc())
    if user:
        q = q.filter(AuditEntry.username == user.lower())
    rows = q.limit(max(1, min(limit, 1000))).all()
    return {"entries": [{"id": e.id, "at": e.at.isoformat() if e.at else None, "user": e.username, "role": e.role,
                         "action": e.action, "target": e.target, "status": e.status, "ip": e.ip,
                         "path": e.path, "method": e.method} for e in rows]}


def _selftest() -> None:
    assert _classify("GET", "/api/fleet") is None
    assert _classify("POST", "/api/ask") is None
    assert _classify("POST", "/api/nodes") == ("database_added", None)
    assert _classify("DELETE", "/api/nodes/7") == ("database_removed", "7")
    assert _classify("PATCH", "/api/admin/users/bob") == ("user_role_changed", "bob")
    assert _classify("POST", "/api/something/new") == ("other_change", None)
    print("audit self-check ok")


if __name__ == "__main__":
    _selftest()
