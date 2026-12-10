"""
Without this, two tables grow forever:
  - findings: resolved rows are never deleted, just marked 'resolved'
  - query_samples: a fresh batch of ~25 rows is inserted every collection
    cycle (every 5 min by default) with no dedup and no cleanup at all -
    roughly 2.6 million rows/year, unbounded

Both are indexed on their timestamp columns so query *speed* stays fine even
as they grow, but disk usage, backup size, and vacuum overhead don't - this
keeps that bounded, matching "only show what's relevant today."
"""
from __future__ import annotations

import datetime as dt
import logging

from shared.config import MAX_RETENTION_DAYS, AppConfig
from shared.db import session_scope
from shared.models import AuditEntry, Finding, NodeSample, QuerySample

logger = logging.getLogger(__name__)


def run(app_cfg: AppConfig) -> None:
    sql_cfg = app_cfg.sql_server
    m = app_cfg.maintenance
    now = dt.datetime.utcnow()

    with session_scope() as db:
        findings_cutoff = now - dt.timedelta(days=m.resolved_findings_retention_days)
        deleted_findings = (
            db.query(Finding)
            .filter(
                Finding.status == "resolved",
                Finding.resolved_at.isnot(None),
                Finding.resolved_at < findings_cutoff,
            )
            .delete(synchronize_session=False)
        )

        # Policy cap: a finding nobody has seen for 30 days goes too, whatever its status.
        stale_cutoff = now - dt.timedelta(days=MAX_RETENTION_DAYS)
        deleted_findings += (
            db.query(Finding).filter(Finding.last_seen_at < stale_cutoff).delete(synchronize_session=False)
        )

        samples_cutoff = now - dt.timedelta(days=m.query_samples_retention_days)
        deleted_samples = (
            db.query(QuerySample)
            .filter(QuerySample.server_name == sql_cfg.name, QuerySample.captured_at < samples_cutoff)
            .delete(synchronize_session=False)
        )

        db.query(AuditEntry).filter(AuditEntry.at < now - dt.timedelta(days=MAX_RETENTION_DAYS)).delete(
            synchronize_session=False)  # audit log: same 30-day limit as everything else

        node_cutoff = now - dt.timedelta(hours=m.node_samples_retention_hours)
        deleted_node_samples = (
            db.query(NodeSample).filter(NodeSample.captured_at < node_cutoff).delete(synchronize_session=False)
        )
        if deleted_node_samples:
            logger.info("Retention: removed %d node sample(s) older than %dh", deleted_node_samples,
                        m.node_samples_retention_hours)

    if deleted_findings or deleted_samples:
        logger.info(
            "Retention cleanup for %s: removed %d resolved finding(s) older than %dd, "
            "%d query sample(s) older than %dd",
            sql_cfg.name, deleted_findings, m.resolved_findings_retention_days,
            deleted_samples, m.query_samples_retention_days,
        )
