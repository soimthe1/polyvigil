"""
AI settings edited in the console (Settings > AI). Stored in Postgres (app_settings, key
"ai.default"), merged over the `ai.default` profile from config.yaml, and re-applied by every
process (api and engine) within REFRESH_SECONDS, so a change needs no restart and survives
one. "Reset" deletes the row and config.yaml applies again.

An API key typed in the console is kept in the same row and handed to ai_providers through a
process-local environment variable, because ai_providers only reads keys from the environment.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from shared import ai_providers

logger = logging.getLogger(__name__)

KEY = "ai.default"
REFRESH_SECONDS = 10
EDITABLE = ("enabled", "provider", "base_url", "model", "suppress_thinking", "timeout_seconds")
_UI_KEY_ENV = "POLYVIGIL_UI_LLM_API_KEY"

_lock = threading.Lock()
_file_ai: dict = {}
_base_dir: Path = Path(".")
_checked_at = 0.0
_applied: dict | None = None


def set_file_ai(ai_section: dict, base_dir: Path) -> None:
    """Remember the config-file `ai:` section; overrides are merged over it."""
    global _file_ai, _base_dir, _checked_at, _applied
    _file_ai, _base_dir, _checked_at, _applied = dict(ai_section or {}), base_dir, 0.0, None


def merged_ai(override: dict | None) -> dict:
    """The `ai:` section with an override applied to `default`. Raises AIError if invalid."""
    ai = {k: dict(v or {}) for k, v in _file_ai.items()}
    if override:
        default = {**ai.get("default", {}), **{k: v for k, v in override.items() if k in EDITABLE}}
        if override.get("api_key"):
            os.environ[_UI_KEY_ENV] = override["api_key"]
            default["api_key_env"] = _UI_KEY_ENV
        if default.get("provider") != "openai":
            default.pop("api_key_env", None)
        ai["default"] = default
    return ai


def _read_override() -> dict | None:
    from shared.db import get_session_factory
    from shared.models import AppSetting

    session = get_session_factory()()
    try:
        row = session.get(AppSetting, KEY)
        return dict(row.value) if row else None
    finally:
        session.close()


def refresh_ai(force: bool = False) -> None:
    """Apply the stored override if it changed. Cheap: hits the DB at most every REFRESH_SECONDS.
    Never raises: a DB or validation problem keeps the last good profile."""
    global _checked_at, _applied
    if not _file_ai or (not force and time.monotonic() - _checked_at < REFRESH_SECONDS):
        return
    with _lock:
        _checked_at = time.monotonic()
        try:
            override = _read_override()
        except Exception as exc:  # noqa: BLE001 - no DB yet (startup, tests): keep config.yaml
            logger.debug("runtime settings not read: %s", exc)
            return
        if override == _applied:
            return
        try:
            ai_providers.configure(merged_ai(override), base_dir=_base_dir)
            _applied = override
            logger.info("AI settings applied from %s", "the console" if override else "config.yaml")
        except ai_providers.AIError as exc:
            logger.warning("Stored AI settings ignored (%s); using config.yaml", exc)
            ai_providers.configure(merged_ai(None), base_dir=_base_dir)


def save_ai(values: dict, user: str | None) -> None:
    from shared.db import session_scope
    from shared.models import AppSetting

    with session_scope() as session:
        row = session.get(AppSetting, KEY)
        stored = dict(row.value) if row else {}
        new = {k: values[k] for k in EDITABLE if k in values}
        # Keep a previously saved key unless a new one is typed; "" clears it.
        if "api_key" in values and values["api_key"] is not None:
            new["api_key"] = values["api_key"]
        elif stored.get("api_key"):
            new["api_key"] = stored["api_key"]
        if row:
            row.value, row.updated_by = new, user
        else:
            session.add(AppSetting(key=KEY, value=new, updated_by=user))
    refresh_ai(force=True)


def reset_ai() -> None:
    from shared.db import session_scope
    from shared.models import AppSetting

    with session_scope() as session:
        row = session.get(AppSetting, KEY)
        if row:
            session.delete(row)
    refresh_ai(force=True)


def stored_ai() -> dict | None:
    try:
        override = _read_override()
    except Exception:  # noqa: BLE001
        return None
    if override and override.get("api_key"):
        override = {**override, "api_key": None, "api_key_set": True}
    return override


def test_ai(values: dict) -> dict:
    """Try a candidate profile without saving it: is the server reachable, does it have the model."""
    base_url = str(values.get("base_url") or "").rstrip("/")
    model = str(values.get("model") or "")
    provider = values.get("provider") or "ollama"
    if not base_url or not model:
        return {"ok": False, "error": "base_url and model are required"}
    key = values.get("api_key")
    if key is None and provider == "openai":
        key = (_read_override_safe() or {}).get("api_key") or ""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        if provider == "ollama":
            body = ai_providers._request(f"{base_url}/api/tags", headers=headers, timeout=10)  # noqa: SLF001
            models = [m.get("name", "") for m in (body or {}).get("models", [])]
        else:
            body = ai_providers._request(f"{base_url}/models", headers=headers, timeout=10)  # noqa: SLF001
            models = [m.get("id", "") for m in (body or {}).get("data", [])]
    except ai_providers.AIError as exc:
        return {"ok": False, "error": str(exc)}
    found = model in models or any(m.split(":")[0] == model for m in models)
    return {"ok": found, "models": models[:50],
            "error": None if found else f"Server reachable, but model '{model}' is not on it"}


def _read_override_safe() -> dict | None:
    try:
        return _read_override()
    except Exception:  # noqa: BLE001
        return None


# ----------------------------------------------------------------- SQL Server node
# The deep SQL Server analysis reads app_cfg.sql_server everywhere. When the console holds a
# kind="sqlserver" node, its connection replaces those fields IN PLACE (same object), so every
# reader sees it on its next call: no restart, no change to the collectors. Deleting or disabling
# the node restores config.yaml's values.
_SQL_FIELDS = ("name", "host", "port", "database", "databases_to_monitor", "type", "username", "driver",
               "encrypt", "trust_server_certificate")
_sql_original: dict | None = None
_sql_checked_at = 0.0
_sql_applied: tuple | None = None


def sql_node_values(node) -> dict:
    opts = node.options or {}
    return {
        "name": node.name, "host": node.host, "port": node.port or 1433,
        "database": opts.get("database") or "master",
        "databases_to_monitor": list(opts.get("databases_to_monitor") or []),
        "type": opts.get("type") or "standalone", "username": node.username,
        "driver": opts.get("driver") or "ODBC Driver 17 for SQL Server",
        "encrypt": bool(opts.get("encrypt", False)),
        "trust_server_certificate": bool(opts.get("trust_server_certificate", True)),
    }


def refresh_sql(sql_cfg, force: bool = False) -> None:
    """Apply the console's SQL Server node to sql_cfg (a SqlServerConfig). Never raises."""
    global _sql_original, _sql_checked_at, _sql_applied
    if not force and time.monotonic() - _sql_checked_at < REFRESH_SECONDS:
        return
    with _lock:
        _sql_checked_at = time.monotonic()
        if _sql_original is None:
            _sql_original = {f: getattr(sql_cfg, f) for f in _SQL_FIELDS}
        try:
            from shared import secrets
            from shared.db import get_session_factory
            from shared.models import Node

            session = get_session_factory()()
            try:
                node = (session.query(Node).filter(Node.kind == "sqlserver", Node.enabled.is_(True))
                        .order_by(Node.id).first())
                values = sql_node_values(node) if node else None
                token = node.password_encrypted if node else None
                stamp = (node.id, node.updated_at) if node else None
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001 - no DB yet: keep what we have
            logger.debug("SQL Server node not read: %s", exc)
            return
        if stamp == _sql_applied:
            return
        if values is None:
            for f, v in _sql_original.items():
                setattr(sql_cfg, f, v)
            sql_cfg._password_override = None
        else:
            for f, v in values.items():
                setattr(sql_cfg, f, v)
            try:
                # No password stored: keep using config.yaml's password_env.
                sql_cfg._password_override = secrets.decrypt(token) if token else None
            except secrets.SecretKeyMissing as exc:
                logger.warning("SQL Server node password unreadable (%s); using password_env", exc)
                sql_cfg._password_override = None
        _sql_applied = stamp
        logger.info("SQL Server target: %s (%s)", sql_cfg.name, "console" if values else "config.yaml")
