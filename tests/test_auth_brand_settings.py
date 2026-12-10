"""Sign-in gate, session tokens, brand endpoint, console AI settings (no database needed)."""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import auth
from api.routers import brand as brand_router
from shared import runtime_settings
from shared.config import load_config


@pytest.fixture(autouse=True)
def no_audit_writes(monkeypatch):
    """Sign-in tests must never write to a real database (api/audit.py records every sign-in)."""
    from api import audit
    monkeypatch.setattr(audit, "record", lambda *a, **kw: None)


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.middleware("http")(auth.auth_middleware)
    app.include_router(auth.router)
    app.include_router(brand_router.router)

    @app.get("/api/private")
    def private():
        return {"ok": True}

    return TestClient(app)


def set_auth(monkeypatch, enabled: bool):
    monkeypatch.setattr(load_config().auth, "enabled", enabled)
    monkeypatch.setattr(load_config().auth, "admin_users", ["root-admin"])
    monkeypatch.setattr(load_config().auth.ldap, "url", "ldap://directory.invalid")


def test_auth_off_lets_everything_through(client, monkeypatch):
    set_auth(monkeypatch, False)
    assert client.get("/api/private").status_code == 200
    assert client.get("/api/auth/status").json() == {"enabled": False, "user": None, "role": "admin"}


def test_auth_on_requires_token(client, monkeypatch):
    set_auth(monkeypatch, True)
    monkeypatch.setattr(auth, "role_of", lambda user: "viewer")  # role lookup needs the database
    assert client.get("/api/private").status_code == 401
    assert client.get("/api/brand").status_code == 200          # login page needs it
    token = auth.make_token("alice", hours=1)
    ok = client.get("/api/private", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200
    status = client.get("/api/auth/status", headers={"Authorization": f"Bearer {token}"}).json()
    assert status == {"enabled": True, "user": "alice", "role": "viewer"}


def test_tampered_and_expired_tokens_fail(monkeypatch):
    token = auth.make_token("alice", hours=1)
    body, sig = token.split(".")
    forged = auth.make_token("mallory", hours=1).split(".")[0] + "." + sig
    assert auth.read_token(token) == "alice"
    assert auth.read_token(forged) is None
    assert auth.read_token("garbage") is None
    assert auth.read_token(auth.make_token("alice", hours=-1)) is None


def test_login_uses_ldap_bind(client, monkeypatch):
    set_auth(monkeypatch, True)
    monkeypatch.setattr(auth, "ldap_bind", lambda u, p: (u, p) == ("alice", "right"))
    monkeypatch.setattr(auth, "role_of", lambda user: "viewer")
    monkeypatch.setattr(auth, "_touch_login", lambda u: None)
    assert client.post("/api/auth/login", json={"username": "alice", "password": "wrong"}).status_code == 401
    res = client.post("/api/auth/login", json={"username": "alice", "password": "right"})
    assert res.status_code == 200 and auth.read_token(res.json()["token"]) == "alice"


def test_empty_password_never_binds(monkeypatch):
    set_auth(monkeypatch, True)
    assert auth.ldap_bind("alice", "") is False   # an unauthenticated bind must not log anyone in


def test_ldap_dn_is_escaped(monkeypatch):
    """A user name cannot inject extra DN components."""
    set_auth(monkeypatch, True)
    monkeypatch.setattr(load_config().auth.ldap, "user_dn_template", "uid={username},ou=people,dc=example,dc=com")
    seen = {}

    class FakeConn:
        def __init__(self, server, user, password, **kw):
            seen["dn"] = user

        def bind(self):
            return False

        def unbind(self):
            pass

    import ldap3

    monkeypatch.setattr(ldap3, "Connection", FakeConn)
    auth.ldap_bind("x,ou=admins", "pw")
    assert seen["dn"] == "uid=x\\,ou\\=admins,ou=people,dc=example,dc=com"


def test_brand_endpoint(client):
    data = client.get("/api/brand").json()
    assert data["name"]
    assert client.get("/api/brand/logo").status_code == 200


def test_runtime_ai_override_merges(monkeypatch):
    runtime_settings.set_file_ai({"default": {"provider": "ollama", "enabled": False,
                                              "base_url": "http://a:1", "model": "m"}}, base_dir=".")
    merged = runtime_settings.merged_ai({"enabled": True, "base_url": "http://b:2", "nonsense": 1})
    assert merged["default"] == {"provider": "ollama", "enabled": True, "base_url": "http://b:2", "model": "m"}
    merged = runtime_settings.merged_ai({"provider": "openai", "api_key": "k"})
    assert merged["default"]["api_key_env"] == "POLYVIGIL_UI_LLM_API_KEY"


def test_ai_test_reports_missing_fields():
    assert runtime_settings.test_ai({"provider": "ollama", "base_url": "", "model": ""})["ok"] is False
    started = time.monotonic()
    res = runtime_settings.test_ai({"provider": "ollama", "base_url": "http://127.0.0.1:9", "model": "m"})
    assert res["ok"] is False and res["error"] and time.monotonic() - started < 15


def test_roles(monkeypatch):
    """Sign-in on: config admins are admins; Users-page entries get their role; every other
    authenticated user is a viewer (also on a fresh install). Sign-in off: everyone is admin."""
    import contextlib
    from types import SimpleNamespace

    import shared.db as shared_db

    table = {"bob": SimpleNamespace(role="operator")}

    class FakeDb:
        def get(self, _model, key):
            return table.get(key)

        def query(self, _model):
            return SimpleNamespace(count=lambda: len(table))

    monkeypatch.setattr(shared_db, "session_scope", contextlib.contextmanager(lambda: (yield FakeDb())))
    set_auth(monkeypatch, True)
    cfg = auth.load_config().auth
    monkeypatch.setattr(cfg, "admin_users", ["Alice"])
    assert auth.role_of("alice") == "admin"
    assert auth.role_of("BOB") == "operator"
    assert auth.role_of("carol") == "viewer"
    monkeypatch.setattr(cfg, "admin_users", [])
    table.clear()
    assert auth.role_of("carol") == "viewer"  # no bootstrap admin: the knob plus admin_users decide
    set_auth(monkeypatch, False)
    assert auth.role_of(None) == "admin"


def test_canonical_username():
    for raw in (r"EXAMPLE\Alice", "Alice@example.com", " alice "):
        assert auth.canonical_username(raw) == "alice"


def test_login_sets_httponly_cookie_and_logout_clears_it(client, monkeypatch):
    set_auth(monkeypatch, True)
    monkeypatch.setattr(auth, "ldap_bind", lambda u, p: (u, p) == ("alice", "right"))
    monkeypatch.setattr(auth, "role_of", lambda user: "viewer")
    monkeypatch.setattr(auth, "_touch_login", lambda u: None)
    res = client.post("/api/auth/login", json={"username": r"EXAMPLE\Alice", "password": "right"})
    cookie = res.headers["set-cookie"].lower()
    assert res.status_code == 200 and "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/private").status_code == 200          # cookie carried by the client
    client.post("/api/auth/logout")
    assert client.get("/api/private").status_code == 401


def test_audit_classifies_changes_only():
    from api import audit
    audit._selftest()


def test_failed_and_good_sign_ins_are_audited(client, monkeypatch):
    from api import audit
    seen = []
    monkeypatch.setattr(audit, "record", lambda user, action, **kw: seen.append((user, action)))
    set_auth(monkeypatch, True)
    monkeypatch.setattr(auth, "ldap_bind", lambda u, p: p == "right")
    monkeypatch.setattr(auth, "role_of", lambda user: "viewer")
    monkeypatch.setattr(auth, "_touch_login", lambda u: None)
    client.post("/api/auth/login", json={"username": "alice", "password": "wrong"})
    client.post("/api/auth/login", json={"username": "alice", "password": "right"})
    client.post("/api/auth/logout")
    assert seen == [("alice", "sign_in_failed"), ("alice", "signed_in"), ("alice", "signed_out")]
