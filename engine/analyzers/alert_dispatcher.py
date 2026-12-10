"""
Thin scheduler entry point for the alert-email feature. Deliberately its
own independent job (not bolted onto rule_engine/query_analyzer/trend_engine)
so it uniformly picks up alert-worthy findings regardless of which
collector/analyzer wrote them, on its own schedule
(alerts.check_interval_seconds), without touching the internals of the
three existing analysis jobs at all.

All the actual logic (which findings qualify, batching, marking
alerted_at) lives in shared/notifications/alert_dispatch.py, which is also
reachable from api/ if a future feature ever needs to trigger a dispatch
outside the engine's own schedule.
"""
from __future__ import annotations

from shared.config import AppConfig
from shared.db import session_scope
from shared.notifications.alert_dispatch import dispatch_new_alerts


def run(app_cfg: AppConfig) -> None:
    with session_scope() as db:
        dispatch_new_alerts(app_cfg, db)
