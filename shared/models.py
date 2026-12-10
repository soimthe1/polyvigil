import datetime as dt

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import declarative_base

Base = declarative_base()


def utcnow():
    return dt.datetime.utcnow()


class Finding(Base):
    """A single detected issue, at any of the 4 timeframes the app reports on."""

    __tablename__ = "findings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    server_name = Column(String(128), index=True, nullable=False)

    # current_state | immediate | 1_3_months | 3_6_months | query_analysis
    category = Column(String(32), index=True, nullable=False)

    # info | warning | critical
    severity = Column(String(16), index=True, nullable=False)

    finding_key = Column(String(128), index=True, nullable=False)  # stable id for de-duping, e.g. "disk_free_low:C:"
    title_en = Column(String(256), nullable=False)
    title_ar = Column(String(256), nullable=False)
    description_en = Column(Text, nullable=False)
    description_ar = Column(Text, nullable=False)
    recommendation_en = Column(Text, nullable=True)
    recommendation_ar = Column(Text, nullable=True)

    metric_value = Column(Float, nullable=True)
    metric_unit = Column(String(32), nullable=True)
    raw_data = Column(JSON, nullable=True)  # anything extra: query text, plan warnings, projections, etc.

    # A concrete, safe, ready-to-run T-SQL command for this specific finding
    # - ONLY populated for finding types where we can construct one from
    # real, complete data with zero ambiguity (fragmentation, stale stats,
    # config settings, missing index). Deliberately NOT LLM-generated - the
    # risk of a subtly-wrong identifier in something presented as "safe to
    # copy-paste and run" is too high. NULL for anything requiring human
    # judgment (killing sessions, investigating root causes, etc.) - the
    # UI simply shows no fix block for those, rather than fabricating one.
    fix_sql = Column(Text, nullable=True)

    narrative_source = Column(String(16), default="template")  # template | llm

    status = Column(String(16), default="open", index=True)  # open | resolved
    detected_at = Column(DateTime, default=utcnow, index=True)
    last_seen_at = Column(DateTime, default=utcnow)
    resolved_at = Column(DateTime, nullable=True)

    # --- alerting (added alongside the email/in-app alert feature) ---
    # Two independent, nullable timestamps - NOT the same concept:
    #   alerted_at:      set once an alert EMAIL has actually been sent for
    #                    this finding. NULL means "never emailed yet" - see
    #                    shared/notifications/alert_dispatch.py.
    #   acknowledged_at: set when a user dismisses this finding from the
    #                    in-app alert banner. A finding can be acknowledged
    #                    without ever being emailed (email channel off) and
    #                    vice versa - the two channels don't share state.
    # NOTE (historical): when these two columns were added, shared/db.py's
    # init_db() only CREATEd missing tables and never ALTERed an existing
    # one, so scripts/add_alert_columns.sql had to be run by hand. Schema
    # changes now go through an
    # Alembic migration instead and init_db() applies it automatically.
    alerted_at = Column(DateTime, nullable=True)
    acknowledged_at = Column(DateTime, nullable=True)

    # --- fix verification / regression detection ---
    # baseline_metric_value: this finding's OWN metric_value, snapshotted the
    # moment this row was first created, and never touched again afterwards
    # (upsert_finding()'s refresh path only updates the CURRENT metric_value,
    # not this column) - a fixed reference point so the frontend can show
    # "when this was first flagged, the number was X" even as metric_value
    # keeps moving on every refresh of an open finding. Deliberately NOT a
    # snapshot of the metric at resolution time - there's no separate
    # resolved_metric_value column - "did the fix actually help" is answered
    # live by comparing THIS baseline against the query/metric's CURRENT
    # value, not by trusting a second stored number that could itself go
    # stale.
    baseline_metric_value = Column(Float, nullable=True)

    # is_regression / previous_resolution_at: set ONLY at creation, by
    # looking up the most recent PRIOR row (any status) sharing this exact
    # finding_key. If that prior row was already resolved, this is the same
    # underlying issue coming back after someone thought it was fixed -
    # exactly the case a DBA needs surfaced loudly, since "resolved" easily
    # reads as "handled" to anyone glancing at history. previous_resolution_at
    # carries the prior row's resolved_at forward so the UI can say
    # "previously resolved {time} - this is a recurrence" without a second
    # query. Both stay False/NULL for a finding_key seen for the first time.
    is_regression = Column(Boolean, default=False, nullable=False)
    previous_resolution_at = Column(DateTime, nullable=True)


class Snapshot(Base):
    """Latest current-state snapshot per server - one row, upserted every
    collection cycle, so the Overview page loads instantly without hitting
    InfluxDB or SQL Server directly."""

    __tablename__ = "snapshots"

    server_name = Column(String(128), primary_key=True)
    captured_at = Column(DateTime, default=utcnow)
    data = Column(JSON, nullable=False)


class QuerySample(Base):
    """Top queries captured on each query_stats collection cycle."""

    __tablename__ = "query_samples"

    id = Column(Integer, primary_key=True, autoincrement=True)
    server_name = Column(String(128), index=True, nullable=False)
    query_hash = Column(String(64), index=True, nullable=False)
    sql_text = Column(Text, nullable=False)
    database_name = Column(String(128), nullable=True)

    execution_count = Column(Integer, nullable=True)
    avg_cpu_ms = Column(Float, nullable=True)
    avg_duration_ms = Column(Float, nullable=True)
    avg_logical_reads = Column(Float, nullable=True)
    total_cpu_ms = Column(Float, nullable=True)

    plan_xml = Column(Text, nullable=True)

    # Simplified operator graph parsed out of plan_xml by
    # engine/analyzers/plan_analysis.py's build_graph() - a flat list of
    # {node_id, parent_node_id, physical_op, logical_op, object_label,
    # estimated_rows, estimated_cost} dicts under {"nodes": [...], "source":
    # "cached_compiled_plan"} - powers the web UI's Execution Plan Hotspot
    # View (api/routers/queries.py's GET /api/queries/{query_hash}/plan)
    # without re-parsing the raw XML on every request. NULL whenever
    # plan_xml is NULL, or whenever it parsed but had nothing worth
    # graphing. Populated once per sample by query_analyzer.py, NOT by
    # query_stats.collect(). This is the
    # column that prompted adopting Alembic - it's added by
    # migrations/versions/628960a4fbc4_add_plan_graph_to_query_samples.py
    # and applied automatically by shared/db.py's init_db(), no manual SQL.
    #
    # none_as_null=True is NOT the SQLAlchemy JSON type's default, and that
    # default is a real footgun here: without it, explicitly assigning
    # Python None to a JSON column (e.g. `sample.plan_graph = None`) stores
    # the literal 4-character JSON text "null", NOT SQL NULL - so a filter
    # like `QuerySample.plan_graph.isnot(None)` (api/routers/queries.py's
    # get_query_plan() - see its IMPORTANT #2 comment - uses exactly this,
    # to find the most recent ANALYZED sample of a query_hash) would
    # silently match rows nothing has ever actually analyzed, the moment
    # any code path assigns None explicitly instead of just never touching
    # the column. No code currently does that (query_analyzer.py only ever
    # WRITES a dict, never None - see _analyze_sample()), so this is a
    # preventive hardening, not a fix for an observed bad row - but it's a
    # one-line guarantee against a very easy future mistake, with no
    # migration needed (this only changes Python-side None-handling, not
    # the column's actual DB type).
    plan_graph = Column(JSON(none_as_null=True), nullable=True)

    captured_at = Column(DateTime, default=utcnow, index=True)


class HealthSummary(Base):
    """The single plain-language verdict shown at the top of Overview -
    'everything normal' / 'needs attention' / 'fix now' - generated from the
    current set of open findings, not a raw metric dump. One row per server,
    upserted each time the health_summary analyzer runs."""

    __tablename__ = "health_summary"

    server_name = Column(String(128), primary_key=True)

    # healthy | warning | critical
    status = Column(String(16), nullable=False)

    summary_en = Column(Text, nullable=False)
    summary_ar = Column(Text, nullable=False)

    critical_count = Column(Integer, default=0)
    warning_count = Column(Integer, default=0)
    info_count = Column(Integer, default=0)

    narrative_source = Column(String(16), default="template")  # template | llm
    generated_at = Column(DateTime, default=utcnow)


class WaitTypeExplanation(Base):
    """Cache of wait-type explanations, keyed by wait_type name alone (NOT
    per-server) - what a wait type MEANS is universal, so this only ever
    needs generating once per unique wait type across the whole app, not
    once per server or once per request."""

    __tablename__ = "wait_type_explanations"

    wait_type = Column(String(128), primary_key=True)
    explanation_en = Column(Text, nullable=False)
    explanation_ar = Column(Text, nullable=False)
    guidance_en = Column(Text, nullable=False)
    guidance_ar = Column(Text, nullable=False)
    narrative_source = Column(String(16), default="template")  # template | llm
    generated_at = Column(DateTime, default=utcnow)


class FindingCorrelation(Base):
    """A group of currently-open findings that a deterministic rule has
    identified as likely sharing one root cause, with an LLM-written (or
    template-fallback) narrative explaining the connection. Fully replaced
    every rule_engine cycle (old rows deleted, current matches re-inserted)
    rather than tracked/resolved individually like Finding rows - a
    correlation is a property of the CURRENT set of open findings, not a
    persistent thing with its own lifecycle."""

    __tablename__ = "finding_correlations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    server_name = Column(String(128), index=True, nullable=False)
    rule_key = Column(String(64), nullable=False)  # which correlation rule matched

    severity = Column(String(16), nullable=False)  # worst severity among related findings
    title_en = Column(String(256), nullable=False)
    title_ar = Column(String(256), nullable=False)
    narrative_en = Column(Text, nullable=False)
    narrative_ar = Column(Text, nullable=False)

    related_finding_ids = Column(JSON, nullable=False)  # list[int]
    narrative_source = Column(String(16), default="template")  # template | llm
    generated_at = Column(DateTime, default=utcnow)


class AppSetting(Base):
    """Settings changed in the console (Settings page). Override config.yaml at run time,
    survive restarts, and are read by both the api and the engine (shared/runtime_settings.py).
    Key example: "ai.default" -> {"enabled": true, "base_url": ..., "model": ...}."""

    __tablename__ = "app_settings"

    key = Column(String(64), primary_key=True)
    value = Column(JSON, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by = Column(String(128), nullable=True)


class Node(Base):
    """A monitored database server, added in the console (Fleet page). kind picks the probe
    (engine/telemetry/kinds.py). The one kind="sqlserver" node, when present, replaces
    config.yaml's sql_server block for the deep SQL Server analysis (shared/runtime_settings.py)."""

    __tablename__ = "nodes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(128), unique=True, nullable=False)
    kind = Column(String(32), index=True, nullable=False)
    host = Column(String(255), nullable=False)
    port = Column(Integer, nullable=True)
    username = Column(String(255), nullable=True)
    password_encrypted = Column(Text, nullable=True)  # shared/secrets.py; never returned by the API
    options = Column(JSON, nullable=False, default=dict)
    enabled = Column(Boolean, nullable=False, default=True)
    interval_seconds = Column(Integer, nullable=False, default=60)
    tags = Column(JSON, nullable=False, default=list)

    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by = Column(String(128), nullable=True)

    # Latest check, so the fleet page needs no history query.
    last_status = Column(String(16), nullable=True)  # ok | warning | critical | down
    last_error = Column(Text, nullable=True)
    last_checked_at = Column(DateTime, nullable=True)
    last_latency_ms = Column(Float, nullable=True)
    last_metrics = Column(JSON, nullable=True)
    next_check_at = Column(DateTime, nullable=True, index=True)


class NodeSample(Base):
    """One probe result per check: the history behind the node page's charts.
    Purged after maintenance.node_samples_retention_hours."""

    __tablename__ = "node_samples"

    id = Column(Integer, primary_key=True, autoincrement=True)
    node_id = Column(Integer, index=True, nullable=False)
    captured_at = Column(DateTime, default=utcnow, index=True)
    status = Column(String(16), nullable=False)
    latency_ms = Column(Float, nullable=True)
    metrics = Column(JSON, nullable=True)


class AuditEntry(Base):
    """Who changed what (api/audit.py). Sign-ins and every change through the API; reads are not logged."""

    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    at = Column(DateTime, default=utcnow, index=True)
    username = Column(String(128), nullable=False, index=True)
    role = Column(String(16), nullable=True)
    action = Column(String(64), nullable=False)
    target = Column(String(255), nullable=True)
    method = Column(String(8), nullable=True)
    path = Column(String(255), nullable=True)
    status = Column(Integer, nullable=True)
    ip = Column(String(64), nullable=True)


class User(Base):
    """A person's role in the console. Passwords are never stored: sign-in is an LDAP bind
    (api/auth.py); this table only says what each directory user may do."""

    __tablename__ = "users"

    username = Column(String(128), primary_key=True)  # stored lower-case
    display_name = Column(String(255), nullable=True)
    role = Column(String(16), nullable=False, default="viewer")  # viewer | operator | admin
    added_by = Column(String(128), nullable=True)
    created_at = Column(DateTime, default=utcnow)
    last_login_at = Column(DateTime, nullable=True)
