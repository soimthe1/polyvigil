"""
One-time connectivity probes at engine startup, purely informational -
never blocks startup, just logs clearly whether each optional integration
is actually reachable. Without this, a silently-failing LLM or Qdrant just
falls back quietly with no obvious signal that anything's wrong.
"""
from __future__ import annotations

import logging

import requests

from shared import ai_providers
from shared.config import AppConfig
from shared.notifications import email_client

logger = logging.getLogger(__name__)


def run_startup_checks(app_cfg: AppConfig) -> None:
    _check_llm(app_cfg)
    _check_qdrant(app_cfg)
    _check_email(app_cfg)


def _check_llm(app_cfg: AppConfig) -> None:
    if not app_cfg.llm.enabled:
        logger.info("LLM narrative enhancement: DISABLED in config - findings will use template narrative only")
        return

    llm = ai_providers.profile("default")
    if llm["provider"] == "ollama":
        url = f"{llm['base_url']}/api/tags"
        try:
            resp = requests.get(url, timeout=5)
            resp.raise_for_status()
            models = [m.get("name", "") for m in resp.json().get("models", [])]
            if any(llm["model"] in m for m in models):
                logger.info(
                    "LLM check OK: Ollama reachable at %s, model '%s' available",
                    llm["base_url"], llm["model"],
                )
            else:
                logger.warning(
                    "LLM check WARNING: Ollama reachable at %s, but model '%s' not found "
                    "(available: %s) - findings will fall back to templates until you run "
                    "`ollama pull %s`",
                    llm["base_url"], llm["model"], models, llm["model"],
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "LLM check FAILED: cannot reach Ollama at %s (%s) - findings will silently "
                "fall back to templates until this is reachable",
                llm["base_url"], exc,
            )
    else:
        logger.info(
            "LLM narrative enhancement: configured for OpenAI-compatible provider at %s "
            "(not actively probed at startup - no universal health endpoint to check; "
            "watch the 'narrative_source' tag on findings to confirm it's actually firing)",
            llm["base_url"],
        )


def _check_qdrant(app_cfg: AppConfig) -> None:
    qdrant_cfg = app_cfg.storage.qdrant
    if not qdrant_cfg.enabled:
        logger.info("Qdrant anti-pattern lookup: DISABLED in config")
        return
    try:
        resp = requests.get(f"{qdrant_cfg.url}/collections", timeout=5)
        resp.raise_for_status()
        logger.info("Qdrant check OK: reachable at %s", qdrant_cfg.url)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Qdrant check FAILED: cannot reach %s (%s) - the query analyzer's similarity-search "
            "fallback for unmatched slow queries will silently do nothing until this is reachable",
            qdrant_cfg.url, exc,
        )


def _check_email(app_cfg: AppConfig) -> None:
    email_cfg = app_cfg.email
    alerts_cfg = app_cfg.alerts

    if not email_cfg.enabled:
        logger.info("Email service: DISABLED in config - alert emails and any future mail feature will no-op")
        return
    if not alerts_cfg.enabled:
        logger.info(
            "Email service: configured (%s) but alerts.enabled is false - no alert emails will be sent "
            "until alerts.enabled is turned on",
            email_cfg.smtp.host if email_cfg.smtp else "no smtp block",
        )

    ok, detail = email_client.check_smtp_reachable(email_cfg)
    if ok:
        logger.info("Email check OK: SMTP server %s reachable", email_cfg.smtp.host)
    else:
        logger.warning(
            "Email check FAILED: cannot reach/authenticate to SMTP server (%s) - alert emails will "
            "silently fail to send (in-app alerts, if enabled, are unaffected) until this is fixed",
            detail,
        )
