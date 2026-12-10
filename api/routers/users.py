"""Users and roles (admin only). People sign in with their directory account; this only decides
what each one may do: viewer (read), operator (also run checks, pause monitoring, resolve findings),
admin (also add / change / remove databases, users and the System pages). Every sign-in adds the
person here as a viewer (api/auth.py _touch_login); auth.admin_users are always admins."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.auth import ROLES, active, canonical_username, require_role, role_of
from api.deps import get_db
from shared.config import load_config
from shared.models import User

router = APIRouter(prefix="/api/admin/users", tags=["users"])
_NAME = re.compile(r"^[\w.@\\-]{1,128}$")


class UserIn(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    role: str = "viewer"
    display_name: str | None = None


class RoleIn(BaseModel):
    role: str


def _out(u: User, fixed: bool) -> dict:
    return {"username": u.username, "display_name": u.display_name, "role": u.role, "added_by": u.added_by,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None, "fixed": fixed}


def _check_role(role: str) -> None:
    if role not in ROLES:
        raise HTTPException(422, f"Role must be one of {', '.join(ROLES)}")


@router.get("")
def list_users(request: Request, db: Session = Depends(get_db)):
    me = require_role(request, "admin")
    cfg = load_config().auth
    config_admins = sorted({a.lower() for a in cfg.admin_users})
    rows = {u.username: u for u in db.query(User).all()}
    out = [_out(rows.pop(a), True) if a in rows else
           {"username": a, "display_name": None, "role": "admin", "added_by": "config", "created_at": None,
            "last_login_at": None, "fixed": True} for a in config_admins]
    out += [_out(u, False) for u in sorted(rows.values(), key=lambda u: (ROLES.index(u.role) * -1, u.username))]
    return {"users": out, "me": (me or "").lower() or None, "my_role": role_of(me), "auth_enabled": active(),
            "roles": list(ROLES), "everyone_admin": not active()}


@router.post("")
def add_user(body: UserIn, request: Request, db: Session = Depends(get_db)):
    me = require_role(request, "admin")
    name = canonical_username(body.username)  # DOMAIN\\name and name@domain sign in as plain name
    if not _NAME.match(name):
        raise HTTPException(422, "User name: letters, digits and . _ - @ \\ only")
    _check_role(body.role)
    if db.get(User, name):
        raise HTTPException(409, f"{name} is already listed")
    db.add(User(username=name, role=body.role, display_name=(body.display_name or "").strip() or None, added_by=me))
    db.commit()
    return _out(db.get(User, name), False)


@router.patch("/{username}")
def change_role(username: str, body: RoleIn, request: Request, db: Session = Depends(get_db)):
    me = (require_role(request, "admin") or "").lower()
    _check_role(body.role)
    row = db.get(User, username.lower())
    if row is None:
        raise HTTPException(404, "Not listed")
    if row.username == me:
        raise HTTPException(409, "You cannot change your own role")
    row.role = body.role
    db.commit()
    return _out(row, False)


@router.delete("/{username}")
def remove_user(username: str, request: Request, db: Session = Depends(get_db)):
    me = (require_role(request, "admin") or "").lower()
    row = db.get(User, username.lower())
    if row is None:
        raise HTTPException(404, "Not listed")
    if row.username == me:
        raise HTTPException(409, "You cannot remove yourself")
    db.delete(row)
    db.commit()
    return {"removed": row.username}
