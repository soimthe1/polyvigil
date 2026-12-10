"""
/api/meta now does a LIVE reachability check for LLM/Qdrant (short timeout,
15s cache) rather than just echoing config.yaml's `enabled` flags - config
says "enabled", but that says nothing about whether the service is actually
up right now. This is what drives the AI status banner in the web console.
"""
import time

import requests
from fastapi import APIRouter

from shared import ai_providers
from shared.config import load_config
from shared.notifications import email_client

router = APIRouter(prefix="/api/meta", tags=["meta"])

_cache: dict = {"data": None, "ts": 0.0}
_CACHE_TTL_SECONDS = 15


def _probe_ollama(base_url: str, model: str) -> tuple[bool, str]:
    try:
        resp = requests.get(f"{base_url}/api/tags", timeout=3)
        resp.raise_for_status()
        models = [m.get("name", "") for m in resp.json().get("models", [])]
        if any(model in m for m in models):
            return True, "ok"
        return False, "model_missing"
    except Exception:  # noqa: BLE001
        return False, "unreachable"


def _probe_qdrant(url: str) -> bool:
    try:
        resp = requests.get(f"{url}/collections", timeout=3)
        resp.raise_for_status()
        return True
    except Exception:  # noqa: BLE001
        return False


@router.get("")
def get_meta():
    now = time.time()
    if _cache["data"] is not None and (now - _cache["ts"]) < _CACHE_TTL_SECONDS:
        return _cache["data"]

    cfg = load_config()

    llm = ai_providers.profile("default")
    llm_reachable = False
    llm_status = "disabled"
    if cfg.llm.enabled:
        if llm["provider"] == "ollama":
            llm_reachable, llm_status = _probe_ollama(llm["base_url"], llm["model"])
        else:
            # No universal health endpoint for an arbitrary OpenAI-compatible
            # gateway - assume reachable; the per-finding narrative_source
            # tag remains the real source of truth for this provider type.
            llm_reachable = True
            llm_status = "assumed_ok"

    qdrant_reachable = _probe_qdrant(cfg.storage.qdrant.url) if cfg.storage.qdrant.enabled else False

    email_reachable, email_status = email_client.check_smtp_reachable(cfg.email)

    llm_model = llm["model"] if cfg.llm.enabled else None
    llm_endpoint = llm["base_url"] if cfg.llm.enabled else None

    data = {
        "server_name": cfg.sql_server.name,
        "server_type": cfg.sql_server.type,
        "default_language": cfg.language.default,
        "available_languages": cfg.language.available,
        "llm_enabled": cfg.llm.enabled,
        "llm_provider": llm["provider"] if cfg.llm.enabled else None,
        "llm_model": llm_model,
        "llm_endpoint": llm_endpoint,
        "llm_reachable": llm_reachable,
        "llm_status": llm_status,
        "qdrant_enabled": cfg.storage.qdrant.enabled,
        "qdrant_reachable": qdrant_reachable,
        "alerts_enabled": cfg.alerts.enabled,
        "alerts_email_channel": cfg.alerts.channels.email,
        "alerts_in_app_channel": cfg.alerts.channels.in_app,
        "alerts_min_severity": cfg.alerts.min_severity,
        "email_enabled": cfg.email.enabled,
        "email_reachable": email_reachable,
        "email_status": email_status,
    }
    _cache["data"] = data
    _cache["ts"] = now
    return data
