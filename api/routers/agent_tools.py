"""
Read-only, on-demand endpoints meant to be called by an EXTERNAL agent-
orchestration platform (n8n - see docker-compose.n8n.yaml at the repo root,
a deliberately SEPARATE docker-compose stack, not merged into this app's
own docker-compose.yaml/.prod.yaml) as tools inside a genuine multi-step
tool-calling loop - the "Query Investigator" agentic pilot (n8n/README.md).

This is NOT used by this app's own frontend. Every other router in this
package (queries.py, findings.py, etc.) reads Postgres only - this is the
first and only place the `api` process talks to the live SQL Server target
directly, which is why it's gated behind agent_tools.enabled (default
false) and why api/Dockerfile only installs pyodbc + the ODBC driver
because of this one file.

Tool design, deliberately kept simple for the pilot: every endpoint takes
plain caller-supplied identifiers (table name, database name, query_hash)
rather than trying to auto-resolve "which tables does this query touch"
server-side - the n8n agent already has the query's SQL text (from the
same context bundle /api/queries/{hash}/explain builds) and picking table
names out of a FROM/JOIN clause is exactly the kind of reasoning an LLM
handles fine without us building a SQL parser for it.
"""
from __future__ import annotations

import datetime as dt
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from shared.config import load_config
from shared.models import Finding, QuerySample

from engine.collectors.pain_points_immediate import SQL_MISSING_INDEXES
from engine.connectors import mssql

from api.deps import get_db

router = APIRouter(prefix="/api/agent-tools", tags=["agent-tools"])

logger = logging.getLogger(__name__)


def _require_agent_tools_access(x_agent_tools_key: str | None = Header(default=None)):
    """Every endpoint in this file depends on this. 404s (not 403) when the
    feature is off entirely, so a scan against a production deployment that
    never turned this on doesn't even learn the route exists - same
    reasoning as the samples-debug endpoint's eventual removal, just
    enforced instead of relied on. 401s on a wrong/missing key only once
    we've confirmed the feature is actually on."""
    cfg = load_config()
    if not cfg.agent_tools.enabled:
        raise HTTPException(status_code=404, detail="Not found")
    expected_key = cfg.agent_tools.api_key
    if expected_key and x_agent_tools_key != expected_key:
        raise HTTPException(status_code=401, detail="Missing or invalid X-Agent-Tools-Key header")


def _validate_database(cfg, database: str) -> None:
    """USE-ing into an arbitrary caller-supplied database name is the one
    place this file lets external input reach a live SQL statement -
    OBJECT_ID(?) below is parameterized, but `USE [database]` can't be
    (SQL Server doesn't allow USE as a parameterized statement), so this
    checks the name against the same resolved target-database list every
    other collector already trusts, instead of USE-ing into whatever a
    caller sends."""
    allowed = mssql.resolve_target_databases(cfg.sql_server)
    if database not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"'{database}' is not a monitored database for this SQL Server target",
        )


@router.get("/index-usage")
def index_usage(
    table: str = Query(..., description="Bare table name, e.g. 'Orders' (no schema/brackets)"),
    database: str = Query(..., description="Database this table lives in"),
    _: None = Depends(_require_agent_tools_access),
):
    """Current sys.dm_db_index_usage_stats for every index on ONE table -
    "is this table being scanned instead of sought, is an index unused,
    write-heavy" - the live counterpart to trend_engine.py's
    SQL_UNUSED_INDEXES check, scoped to a single table instead of a top-15
    instance-wide scan, since the agent already knows which table it cares
    about. Cumulative since the last SQL Server service restart or index
    rebuild, same caveat as everywhere else this DMV is used in this app."""
    cfg = load_config()
    _validate_database(cfg, database)

    sql = """
    SELECT
        i.name AS index_name,
        i.type_desc,
        i.is_primary_key,
        i.is_unique,
        s.user_seeks, s.user_scans, s.user_lookups, s.user_updates,
        s.last_user_seek, s.last_user_scan, s.last_user_lookup
    FROM sys.indexes i
    LEFT JOIN sys.dm_db_index_usage_stats s
        ON s.database_id = DB_ID() AND s.object_id = i.object_id AND s.index_id = i.index_id
    WHERE i.object_id = OBJECT_ID(?)
      AND i.name IS NOT NULL
    ORDER BY (ISNULL(s.user_seeks, 0) + ISNULL(s.user_scans, 0) + ISNULL(s.user_lookups, 0)) DESC
    """
    rows = mssql.query_in_database(
        cfg.sql_server, database, sql, params=(table,), context=f"agent_tools.index_usage:{database}.{table}"
    )
    if not rows:
        # Genuinely no indexes at all (rare - even a heap has none) and
        # "table doesn't exist" both land here. OBJECT_ID(?) with no schema
        # only resolves an UNQUALIFIED name, so also flag that ambiguity
        # rather than silently returning nothing for e.g. a two-schema
        # table name collision.
        return {"table": table, "database": database, "indexes": [], "note": "No indexes found - check the table name/schema and that it exists in this database"}
    return {"table": table, "database": database, "indexes": rows}


@router.get("/missing-indexes")
def missing_indexes(
    table: str = Query(..., description="Bare table name to check"),
    database: str = Query(..., description="Database this table lives in"),
    _: None = Depends(_require_agent_tools_access),
):
    """Whether SQL Server's own missing-index DMVs already have a suggestion
    open for this table - reuses the EXACT SAME query as
    engine/collectors/pain_points_immediate.py's SQL_MISSING_INDEXES (single
    source of truth, imported rather than re-typed, so the two queries
    can never drift out of sync) filtered down to one table. Instance-wide TOP 15 by impact_score,
    so a real suggestion for this table that isn't in the current top 15
    correctly comes back empty, not as a false "no suggestion exists"."""
    cfg = load_config()
    _validate_database(cfg, database)

    rows = mssql.query_safe(cfg.sql_server, SQL_MISSING_INDEXES, context="agent_tools.missing_indexes")
    matched = [
        r for r in rows
        if (r.get("table_name") or "").lower() == table.lower()
        and (r.get("database_name") or "").lower() == database.lower()
    ]
    return {
        "table": table,
        "database": database,
        "suggestions": matched,
        "note": "Only reflects SQL Server's current TOP 15 instance-wide missing-index suggestions by impact score - a real suggestion for this table can be absent here if it isn't currently in that top 15",
    }


@router.get("/plan-instability/{query_hash}")
def plan_instability(query_hash: str, _: None = Depends(_require_agent_tools_access), db: Session = Depends(get_db)):
    """QuerySample history for this query_hash, over the same lookback
    window engine/analyzers/query_analyzer.py's _detect_plan_instability()
    uses (analysis.plan_instability_lookback_days), plus whether that
    detector currently has an open finding for it - Postgres-only, no live
    SQL Server round trip (unlike the two endpoints above), since this is
    exactly the history query_analyzer.py already computes from data this
    app has already captured."""
    cfg = load_config()
    lookback_days = cfg.analysis.plan_instability_lookback_days
    since = dt.datetime.utcnow() - dt.timedelta(days=lookback_days)

    samples = (
        db.query(QuerySample)
        .filter(QuerySample.query_hash == query_hash, QuerySample.captured_at >= since)
        .order_by(QuerySample.captured_at.asc())
        .all()
    )
    history = [
        {"captured_at": s.captured_at.isoformat() if s.captured_at else None, "avg_duration_ms": s.avg_duration_ms}
        for s in samples
    ]
    durations = [s.avg_duration_ms for s in samples if s.avg_duration_ms is not None]
    ratio = (max(durations) / min(durations)) if durations and min(durations) > 0 else None

    finding = (
        db.query(Finding)
        .filter(Finding.finding_key == f"plan_instability:{query_hash}", Finding.status == "open")
        .first()
    )

    return {
        "query_hash": query_hash,
        "lookback_days": lookback_days,
        "sample_count": len(samples),
        "duration_history": history,
        "max_min_ratio": ratio,
        "ratio_threshold": cfg.analysis.plan_instability_ratio_threshold,
        "has_open_instability_finding": finding is not None,
        "finding_detected_at": finding.detected_at.isoformat() if finding and finding.detected_at else None,
    }


# Which raw_data shapes this endpoint currently knows how to pull a table
# name out of - see _finding_table_names() below. A new analyzer finding
# type that stores a table name in some other shape simply won't match
# here until it's added to this list - same kind of gap correlation.py's
# _pattern_key_of()/_query_hash_of() helpers already document for their own
# category of finding_key parsing.
def _finding_table_names(f: Finding) -> set[str]:
    raw = f.raw_data or {}
    names: set[str] = set()

    if raw.get("table_name"):
        names.add(raw["table_name"])
    for key in ("tables", "procedures"):
        for item in raw.get(key, []) or []:
            if isinstance(item, str):
                names.add(item)
    for key in ("groups", "resolved_groups", "indexes", "foreign_keys", "constraints"):
        for item in raw.get(key, []) or []:
            if isinstance(item, dict) and item.get("table_name"):
                names.add(item["table_name"])
    return names


@router.get("/related-findings")
def related_findings(
    table: str = Query(..., description="Bare table name to check"),
    database: str = Query(..., description="Database this table lives in"),
    _: None = Depends(_require_agent_tools_access),
    db: Session = Depends(get_db),
):
    """Other currently-open findings, of ANY category, that mention this
    table - best-effort: only matches the raw_data shapes _finding_table_names()
    above knows about today (trend_engine.py's index/table/FK/constraint
    checks), so a category that doesn't record a table name at all (most of
    query_analysis - a query_hash isn't a table) simply won't show up here
    even if it genuinely concerns this table. Scoped to `database` because
    table names aren't unique across databases on the same instance."""
    findings = db.query(Finding).filter(Finding.status == "open").all()
    matched = [
        f for f in findings
        if ((f.raw_data or {}).get("database_name") or "").lower() == database.lower()
        and table.lower() in {n.lower() for n in _finding_table_names(f)}
    ]
    return {
        "table": table,
        "database": database,
        "findings": [
            {
                "category": f.category,
                "severity": f.severity,
                "finding_key": f.finding_key,
                "title_en": f.title_en,
                "detected_at": f.detected_at.isoformat() if f.detected_at else None,
            }
            for f in matched
        ],
    }
