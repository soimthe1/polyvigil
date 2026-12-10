"""
Two kinds of forward-looking findings, deliberately kept simple:

1) TREND PROJECTIONS (needs InfluxDB history): fit a straight line through
   recent history of a metric we're already collecting, and project when it
   crosses a threshold. No ML model - a linear fit is honest, explainable,
   and good enough for "should someone plan for this in 1-3 months".

2) ACCUMULATING-DEBT CHECKS (point-in-time DMVs): things like unused indexes
   or ad-hoc plan churn are inherently "not urgent today, expensive later"
   even from a single snapshot - SQL Server's own usage-stats DMVs already
   encode the accumulation. These don't need a time series to be meaningful.
"""
from __future__ import annotations

import datetime as dt
import logging
import re

import numpy as np

from shared.config import AppConfig
from shared.db import session_scope

from engine.connectors import influx, mssql
from shared.narrative import generator
from shared.narrative.fix_sql import build_fix_sql

from .common import auto_resolve_stale, upsert_finding

logger = logging.getLogger(__name__)

CAT_1_3 = "1_3_months"
CAT_3_6 = "3_6_months"

SQL_UNUSED_INDEXES = """
SELECT TOP 15
    OBJECT_NAME(s.object_id) AS table_name,
    i.name AS index_name,
    s.user_seeks + s.user_scans + s.user_lookups AS reads,
    s.user_updates AS writes
FROM sys.dm_db_index_usage_stats s
JOIN sys.indexes i ON s.object_id = i.object_id AND s.index_id = i.index_id
WHERE s.database_id = DB_ID()
  AND i.is_primary_key = 0 AND i.is_unique_constraint = 0
  AND s.user_updates > 500
  AND (s.user_seeks + s.user_scans + s.user_lookups) < 10
ORDER BY s.user_updates DESC
"""

SQL_PLAN_CACHE_CHURN = """
SELECT
    SUM(CASE WHEN usecounts = 1 THEN 1 ELSE 0 END) AS single_use,
    COUNT(*) AS total
FROM sys.dm_exec_cached_plans
WHERE cacheobjtype = 'Compiled Plan'
"""

# --- Schema-hygiene additions (duplication checks + orphaned users) --------
# "Schema-level" duplication - structural metadata (index/procedure
# definitions in the system catalog), not duplicate ROWS of business data.
# The latter needs table-specific knowledge of what makes two rows the same
# customer/order/etc, which a generic monitor can't infer - out of scope
# here on purpose.

# A database user with no matching server login by SID - the classic
# "orphaned user" pattern after a login was dropped and recreated, or a
# database was restored/migrated from another server. Pure metadata
# comparison, zero ambiguity about what counts as orphaned. The LEFT JOIN
# on NAME (not SID) separately tells us whether a same-named login exists,
# which is what makes a safe ALTER USER ... WITH LOGIN remap possible -
# see shared/narrative/fix_sql.py.
SQL_ORPHANED_USERS = """
SELECT
    dp.name AS user_name,
    sl.name AS matching_login_name
FROM sys.database_principals dp
LEFT JOIN sys.server_principals sl ON sl.name = dp.name AND sl.type IN ('S', 'U')
WHERE dp.type IN ('S', 'U')
  AND dp.authentication_type_desc = 'INSTANCE'
  AND dp.name NOT IN ('dbo', 'guest', 'INFORMATION_SCHEMA', 'sys')
  AND dp.sid IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM sys.server_principals sp WHERE sp.sid = dp.sid)
"""

# Every non-PK/non-unique-constraint index's key-column list (INCLUDE
# columns deliberately excluded from the comparison - two indexes with the
# same KEY but different INCLUDE lists still serve different covering
# queries, so they're not really duplicates). Usage numbers are joined in
# so the fix builder can pick the less-used one of an exact-duplicate pair
# with real evidence instead of guessing.
SQL_INDEX_KEY_COLUMNS = """
SELECT
    OBJECT_NAME(i.object_id) AS table_name,
    i.index_id,
    i.name AS index_name,
    (
        SELECT STRING_AGG(c.name, ',') WITHIN GROUP (ORDER BY ic.key_ordinal)
        FROM sys.index_columns ic
        JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id
        WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0
    ) AS key_columns,
    ISNULL(s.user_seeks, 0) + ISNULL(s.user_scans, 0) + ISNULL(s.user_lookups, 0) AS reads
FROM sys.indexes i
LEFT JOIN sys.dm_db_index_usage_stats s
    ON s.database_id = DB_ID() AND s.object_id = i.object_id AND s.index_id = i.index_id
WHERE i.type IN (1, 2)          -- clustered / nonclustered rowstore only
  AND i.is_primary_key = 0
  AND i.is_unique_constraint = 0
  AND i.is_disabled = 0
  AND i.name IS NOT NULL
"""

# Body text of every user-defined proc/function - used both for the
# duplicate-object check (hash the normalized body, group by hash) and, in
# a later query, to know which procs exist at all per database.
SQL_STORED_OBJECT_DEFINITIONS = """
SELECT o.name AS object_name, o.type_desc, m.definition
FROM sys.sql_modules m
JOIN sys.objects o ON m.object_id = o.object_id
WHERE o.type IN ('P', 'FN', 'IF', 'TF') AND o.is_ms_shipped = 0
"""

SQL_PROCEDURES_IN_DB = """
SELECT p.object_id, p.name AS proc_name
FROM sys.procedures p
WHERE p.is_ms_shipped = 0
"""

# Instance-wide (NOT per-database context) - unlike the catalog views
# above, this DMV already carries its own database_id column, so it's one
# query for every monitored database rather than a per-db loop.
SQL_PROCEDURE_STATS = """
SELECT database_id, object_id, execution_count, last_execution_time
FROM sys.dm_exec_procedure_stats
"""

SQL_SERVER_UPTIME = """
SELECT DATEDIFF(SECOND, sqlserver_start_time, GETDATE()) AS uptime_seconds
FROM sys.dm_os_sys_info
"""

# Below this uptime, "never executed since startup" is too likely to just
# mean "hasn't had a reason to run yet" (e.g. right after a maintenance
# restart) to be worth reporting at all.
_UNUSED_PROCEDURE_MIN_UPTIME_DAYS = 7

# A table with no clustered index at all (SQL Server calls this a "heap").
# Rows have no natural storage order, so any query that isn't a pure
# single-row lookup by a nonclustered index tends toward a full scan, and
# heaps are also more prone to forwarded-record overhead after updates.
# Choosing what to cluster ON needs to know the table's real access
# pattern, so this stays detection-only - it just flags the candidates.
SQL_HEAPS = """
SELECT
    t.object_id,
    OBJECT_NAME(t.object_id) AS table_name,
    (SELECT SUM(p2.rows) FROM sys.partitions p2 WHERE p2.object_id = t.object_id AND p2.index_id = 0) AS row_count
FROM sys.tables t
JOIN sys.indexes i ON t.object_id = i.object_id AND i.index_id = 0   -- index_id 0 = heap
WHERE t.is_ms_shipped = 0
"""

# A worthwhile heap-detection floor - flagging every tiny staging/lookup
# table as a "problem" would just be noise.
_HEAP_MIN_ROWS = 1000

# Foreign key or check constraints added with WITH NOCHECK (or left
# untrusted after a bulk load) - SQL Server can't use them for plan
# simplification, AND their presence hints that rows violating the
# constraint may already be sitting in the table from before it was added.
SQL_UNTRUSTED_CONSTRAINTS = """
SELECT OBJECT_NAME(fk.parent_object_id) AS table_name, fk.name AS constraint_name, 'FK' AS constraint_type
FROM sys.foreign_keys fk
WHERE fk.is_not_trusted = 1 AND fk.is_disabled = 0
UNION ALL
SELECT OBJECT_NAME(cc.parent_object_id) AS table_name, cc.name AS constraint_name, 'CHECK' AS constraint_type
FROM sys.check_constraints cc
WHERE cc.is_not_trusted = 1 AND cc.is_disabled = 0
"""

# Ordered FK column lists, to compare against each table's indexes (see
# SQL_INDEX_KEY_COLUMNS above) for a supporting index. An FK with no
# index covering its referencing columns forces a full table scan of the
# CHILD table every time a row is deleted/updated on the PARENT side
# (SQL Server has to check for dependents) - a well-known cause of
# surprising blocking on an otherwise-unrelated-looking delete.
SQL_FOREIGN_KEY_COLUMNS = """
SELECT
    OBJECT_NAME(fk.parent_object_id) AS table_name,
    fk.name AS fk_name,
    fkc.constraint_column_id AS ordinal,
    c.name AS column_name
FROM sys.foreign_keys fk
JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
JOIN sys.columns c ON fkc.parent_object_id = c.object_id AND fkc.parent_column_id = c.column_id
ORDER BY fk.parent_object_id, fk.name, fkc.constraint_column_id
"""

# Server-wide (not per-database) - who currently holds full sysadmin.
# Deliberately just a visibility report, not a judgment: 'sa' or a couple
# of DBA logins here is normal, a long unreviewed list is the actual risk.
SQL_SYSADMIN_MEMBERS = """
SELECT sp.name AS login_name
FROM sys.server_role_members srm
JOIN sys.server_principals sp ON srm.member_principal_id = sp.principal_id
JOIN sys.server_principals r ON srm.role_principal_id = r.principal_id
WHERE r.name = 'sysadmin' AND sp.type IN ('S', 'U', 'G') AND sp.name NOT LIKE '##%'
"""

# More than this many sysadmin members bumps the finding from informational
# to worth actively reviewing - an arbitrary but reasonable line, not a
# hard security rule.
_SYSADMIN_WARNING_THRESHOLD = 3


def _linear_projection(records: list[dict]) -> tuple[float, float] | None:
    """Fits value = a*t + b over the series (t in days since first point).
    Returns (slope_per_day, current_value) or None if there's not enough data."""
    if len(records) < 5:
        return None
    t0 = records[0]["time"]
    xs = np.array([(r["time"] - t0).total_seconds() / 86400.0 for r in records])
    ys = np.array([r["value"] for r in records if r["value"] is not None])
    if len(ys) < 5 or np.all(ys == ys[0]):
        return None
    slope, intercept = np.polyfit(xs[: len(ys)], ys, 1)
    current_value = ys[-1]
    return slope, current_value


def run(app_cfg: AppConfig) -> None:
    sql_cfg = app_cfg.sql_server
    influx_cfg = app_cfg.storage.influxdb
    lookback = app_cfg.analysis.trend_lookback_days
    active_1_3: set[str] = set()
    active_3_6: set[str] = set()

    with session_scope() as db:
        _check_disk_growth(db, app_cfg, influx_cfg, lookback, active_1_3)
        _check_fragmentation_trend(db, app_cfg, influx_cfg, lookback, active_3_6)
        _check_plan_cache_churn(db, app_cfg, active_1_3)
        _check_unused_indexes(db, app_cfg, active_3_6)
        _check_orphaned_users(db, app_cfg, active_1_3)
        _check_duplicate_indexes(db, app_cfg, active_3_6)
        _check_duplicate_stored_objects(db, app_cfg, active_3_6)
        _check_unused_procedures(db, app_cfg, active_3_6)
        _check_heap_tables(db, app_cfg, active_3_6)
        _check_untrusted_constraints(db, app_cfg, active_1_3)
        _check_unindexed_foreign_keys(db, app_cfg, active_3_6)
        _check_sysadmin_membership(db, app_cfg, active_1_3)

        auto_resolve_stale(db, server_name=sql_cfg.name, category=CAT_1_3, active_keys=active_1_3)
        auto_resolve_stale(db, server_name=sql_cfg.name, category=CAT_3_6, active_keys=active_3_6)


def _check_disk_growth(db, app_cfg, influx_cfg, lookback, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    query = f"""
        SELECT date_bin(INTERVAL '1 hour', time) AS time, volume, avg(available_gb) AS value
        FROM sql_disk_free
        WHERE server = '{sql_cfg.name}' AND time >= now() - INTERVAL '{lookback} days'
        GROUP BY 1, 2
        ORDER BY 1
    """
    by_volume = influx.query_series(influx_cfg, query, group_by_tag="volume")

    for volume, records in by_volume.items():
        fit = _linear_projection(records)
        if not fit:
            continue
        slope_per_day, current_gb = fit
        if slope_per_day >= 0:
            continue  # not shrinking
        days_to_zero = current_gb / abs(slope_per_day)
        if days_to_zero > 120:
            continue  # not within the 1-3 month horizon worth flagging

        key = f"disk_growth_projection:{volume}"
        active_keys.add(key)
        baseline = generator.render_baseline("disk_growth_projection", volume=volume, days_to_full=days_to_zero)
        texts, source = generator.enhance(app_cfg.llm, "disk_growth_projection", baseline, context={"days_to_full": days_to_zero, "volume": volume})
        upsert_finding(
            db, server_name=sql_cfg.name, category=CAT_1_3, severity="warning", finding_key=key,
            title_en=baseline["title_en"], title_ar=baseline["title_ar"],
            description_en=texts["description_en"], description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
            metric_value=days_to_zero, metric_unit="days", narrative_source=source,
        )


def _check_fragmentation_trend(db, app_cfg, influx_cfg, lookback, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    query = f"""
        SELECT date_bin(INTERVAL '1 hour', time) AS time, avg(avg_pct) AS value
        FROM sql_fragmentation_avg
        WHERE server = '{sql_cfg.name}' AND time >= now() - INTERVAL '{lookback} days'
        GROUP BY 1
        ORDER BY 1
    """
    records = influx.query_series(influx_cfg, query).get("", [])
    fit = _linear_projection(records)
    if not fit:
        return
    slope_per_day, current_pct = fit
    total_increase = slope_per_day * lookback
    if total_increase < 5:  # less than 5 percentage points over the window - not worth flagging
        return

    key = "fragmentation_trend"
    active_keys.add(key)
    baseline = generator.render_baseline(key, pct_increase=total_increase)
    texts, source = generator.enhance(app_cfg.llm, key, baseline, context={"pct_increase": total_increase})
    upsert_finding(
        db, server_name=sql_cfg.name, category=CAT_3_6, severity="info", finding_key=key,
        title_en=baseline["title_en"], title_ar=baseline["title_ar"],
        description_en=texts["description_en"], description_ar=texts["description_ar"],
        recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
        metric_value=total_increase, metric_unit="%", narrative_source=source,
    )


def _check_plan_cache_churn(db, app_cfg, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    rows = mssql.query_safe(sql_cfg, SQL_PLAN_CACHE_CHURN, context="plan_cache_churn")
    if not rows or not rows[0].get("total"):
        return
    single_use_pct = 100.0 * rows[0]["single_use"] / rows[0]["total"]
    if single_use_pct < 50:
        return

    key = "adhoc_plan_churn"
    active_keys.add(key)
    baseline = generator.render_baseline(key, single_use_pct=single_use_pct)
    texts, source = generator.enhance(app_cfg.llm, key, baseline, context={"single_use_pct": single_use_pct})
    upsert_finding(
        db, server_name=sql_cfg.name, category=CAT_1_3, severity="info", finding_key=key,
        title_en=baseline["title_en"], title_ar=baseline["title_ar"],
        description_en=texts["description_en"], description_ar=texts["description_ar"],
        recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
        metric_value=single_use_pct, metric_unit="%", narrative_source=source,
    )


def _check_unused_indexes(db, app_cfg, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    # Previously ran via query_safe(), which connects using sql_server.database
    # (config.yaml's login default, typically 'master') and never switches
    # database - so s.database_id = DB_ID() only ever matched 'master',
    # meaning this check silently never looked at any real target database.
    # Fixed by looping over the actual monitored databases like the other
    # per-database checks (fragmentation, stale stats, log health) already do.
    rows: list[dict] = []
    for target_db in mssql.resolve_target_databases(sql_cfg):
        for r in mssql.query_in_database(sql_cfg, target_db, SQL_UNUSED_INDEXES, context=f"unused_indexes:{target_db}"):
            r["database_name"] = target_db
            rows.append(r)
    if not rows:
        return

    key = "unused_index_debt"
    active_keys.add(key)
    baseline = generator.render_baseline(key, unused_count=len(rows))
    texts, source = generator.enhance(app_cfg.llm, key, baseline, context={"count": len(rows), "sample": rows[:5]})
    upsert_finding(
        db, server_name=sql_cfg.name, category=CAT_3_6, severity="info", finding_key=key,
        title_en=baseline["title_en"], title_ar=baseline["title_ar"],
        description_en=texts["description_en"], description_ar=texts["description_ar"],
        recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
        metric_value=len(rows), metric_unit="indexes", raw_data={"indexes": rows}, narrative_source=source,
    )


def _check_orphaned_users(db, app_cfg, active_keys) -> None:
    """One finding PER orphaned user (not aggregated) - each gets its own
    independently actionable fix when a same-named login exists to remap
    to, so bundling them into one finding would bury individually-safe
    fixes behind a single generic one."""
    sql_cfg = app_cfg.sql_server
    for target_db in mssql.resolve_target_databases(sql_cfg):
        rows = mssql.query_in_database(sql_cfg, target_db, SQL_ORPHANED_USERS, context=f"orphaned_users:{target_db}")
        for row in rows:
            user_name = row["user_name"]
            has_matching_login = bool(row.get("matching_login_name"))
            key = f"orphaned_db_user:{target_db}:{user_name}"
            active_keys.add(key)
            baseline = generator.render_baseline(
                "orphaned_db_user", database_name=target_db, user_name=user_name, has_matching_login=has_matching_login,
            )
            texts, source = generator.enhance(
                app_cfg.llm, "orphaned_db_user", baseline,
                context={"database_name": target_db, "user_name": user_name, "has_matching_login": has_matching_login},
            )
            fix_sql = build_fix_sql(
                "orphaned_db_user", {"has_matching_login": has_matching_login},
                database_name=target_db, user_name=user_name,
            )
            upsert_finding(
                db, server_name=sql_cfg.name, category=CAT_1_3, severity="warning", finding_key=key,
                title_en=baseline["title_en"], title_ar=baseline["title_ar"],
                description_en=texts["description_en"], description_ar=texts["description_ar"],
                recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
                raw_data={"database_name": target_db, "user_name": user_name, "has_matching_login": has_matching_login},
                fix_sql=fix_sql, narrative_source=source,
            )


def _check_duplicate_indexes(db, app_cfg, active_keys) -> None:
    """Aggregated ONE finding per database (like unused_index_debt) rather
    than one per duplicate group - schema hygiene debt reads better as a
    single running total than as N near-identical findings. The fix script,
    when generated, still disables every resolvable group in one go."""
    sql_cfg = app_cfg.sql_server
    for target_db in mssql.resolve_target_databases(sql_cfg):
        rows = mssql.query_in_database(sql_cfg, target_db, SQL_INDEX_KEY_COLUMNS, context=f"index_key_columns:{target_db}")
        by_table_and_keys: dict[tuple[str, str], list[dict]] = {}
        for r in rows:
            if not r.get("key_columns"):
                continue
            by_table_and_keys.setdefault((r["table_name"], r["key_columns"]), []).append(r)

        groups = [g for g in by_table_and_keys.values() if len(g) > 1]
        if not groups:
            continue

        resolved_groups = []
        ambiguous_count = 0
        for g in groups:
            # Only the lowest-vs-highest-read pair gets an auto-generated
            # DISABLE line; a rare 3+-way duplicate group still gets counted
            # correctly in total_count/description, but its middle member(s)
            # are left for a manual look rather than guessing further pairs.
            g_sorted = sorted(g, key=lambda x: x["reads"])
            if g_sorted[0]["reads"] < g_sorted[-1]["reads"]:
                resolved_groups.append({
                    "table_name": g_sorted[0]["table_name"],
                    "disable_index": g_sorted[0]["index_name"],
                    "disable_reads": g_sorted[0]["reads"],
                    "keep_index": g_sorted[-1]["index_name"],
                    "keep_reads": g_sorted[-1]["reads"],
                })
            else:
                ambiguous_count += 1  # tied reads - genuinely needs a human look, not a guess

        key = f"duplicate_index_debt:{target_db}"
        active_keys.add(key)
        baseline = generator.render_baseline(
            "duplicate_index_debt", database_name=target_db, total_count=len(groups),
            resolved_count=len(resolved_groups), ambiguous_count=ambiguous_count,
        )
        texts, source = generator.enhance(
            app_cfg.llm, "duplicate_index_debt", baseline,
            context={"database_name": target_db, "groups": groups[:10]},
        )
        fix_sql = build_fix_sql(
            "duplicate_index_debt", {"resolved_groups": resolved_groups}, database_name=target_db,
        )
        upsert_finding(
            db, server_name=sql_cfg.name, category=CAT_3_6, severity="info", finding_key=key,
            title_en=baseline["title_en"], title_ar=baseline["title_ar"],
            description_en=texts["description_en"], description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
            metric_value=len(groups), metric_unit="groups",
            raw_data={"database_name": target_db, "groups": groups, "resolved_groups": resolved_groups},
            fix_sql=fix_sql, narrative_source=source,
        )


def _normalize_definition(text: str) -> str:
    """Collapses whitespace and strips line comments so two procs that are
    functionally identical but differ only in formatting/comments still
    hash the same. Deliberately simple (not a real T-SQL parser) - good
    enough to catch copy-pasted code, which is the actual target here."""
    no_comments = re.sub(r"--[^\n]*", "", text)
    no_comments = re.sub(r"/\*.*?\*/", "", no_comments, flags=re.DOTALL)
    return re.sub(r"\s+", " ", no_comments).strip().lower()


def _check_duplicate_stored_objects(db, app_cfg, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    for target_db in mssql.resolve_target_databases(sql_cfg):
        rows = mssql.query_in_database(
            sql_cfg, target_db, SQL_STORED_OBJECT_DEFINITIONS, context=f"stored_object_defs:{target_db}",
        )
        by_hash: dict[str, list[str]] = {}
        for r in rows:
            if not r.get("definition"):
                continue
            normalized = _normalize_definition(r["definition"])
            by_hash.setdefault(normalized, []).append(r["object_name"])

        dup_groups = [names for names in by_hash.values() if len(names) > 1]
        if not dup_groups:
            continue

        key = f"duplicate_stored_object_debt:{target_db}"
        active_keys.add(key)
        baseline = generator.render_baseline(
            "duplicate_stored_object_debt", database_name=target_db, group_count=len(dup_groups),
        )
        texts, source = generator.enhance(
            app_cfg.llm, "duplicate_stored_object_debt", baseline,
            context={"database_name": target_db, "groups": dup_groups[:10]},
        )
        # No fix_sql - which of two identical procs is "the real one" (and
        # what else references it) always needs a human to check call sites.
        upsert_finding(
            db, server_name=sql_cfg.name, category=CAT_3_6, severity="info", finding_key=key,
            title_en=baseline["title_en"], title_ar=baseline["title_ar"],
            description_en=texts["description_en"], description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
            metric_value=len(dup_groups), metric_unit="groups",
            raw_data={"database_name": target_db, "groups": dup_groups}, narrative_source=source,
        )


def _check_unused_procedures(db, app_cfg, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    uptime_rows = mssql.query_safe(sql_cfg, SQL_SERVER_UPTIME, context="server_uptime")
    if not uptime_rows or uptime_rows[0].get("uptime_seconds") is None:
        return
    uptime_days = uptime_rows[0]["uptime_seconds"] / 86400.0
    if uptime_days < _UNUSED_PROCEDURE_MIN_UPTIME_DAYS:
        return  # too soon after a restart for "never executed" to mean much

    stats_rows = mssql.query_safe(sql_cfg, SQL_PROCEDURE_STATS, context="procedure_stats")
    executed_object_ids: set[tuple[int, int]] = {
        (r["database_id"], r["object_id"]) for r in stats_rows if r.get("execution_count")
    }

    for target_db in mssql.resolve_target_databases(sql_cfg):
        db_id_rows = mssql.query_in_database(sql_cfg, target_db, "SELECT DB_ID() AS database_id", context=f"db_id:{target_db}")
        if not db_id_rows:
            continue
        db_id = db_id_rows[0]["database_id"]

        procs = mssql.query_in_database(sql_cfg, target_db, SQL_PROCEDURES_IN_DB, context=f"procedures:{target_db}")
        unused = [p["proc_name"] for p in procs if (db_id, p["object_id"]) not in executed_object_ids]
        if not unused:
            continue

        key = f"unused_procedure_debt:{target_db}"
        active_keys.add(key)
        baseline = generator.render_baseline(
            "unused_procedure_debt", database_name=target_db, unused_count=len(unused), uptime_days=uptime_days,
        )
        texts, source = generator.enhance(
            app_cfg.llm, "unused_procedure_debt", baseline,
            context={"database_name": target_db, "uptime_days": uptime_days, "sample": unused[:15]},
        )
        # No fix_sql - dropping a procedure that turns out to be called from
        # application code or an external job would be a real outage, and
        # "not in the plan cache" can never fully rule that out.
        upsert_finding(
            db, server_name=sql_cfg.name, category=CAT_3_6, severity="info", finding_key=key,
            title_en=baseline["title_en"], title_ar=baseline["title_ar"],
            description_en=texts["description_en"], description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
            metric_value=len(unused), metric_unit="procedures",
            raw_data={"database_name": target_db, "procedures": unused, "uptime_days": uptime_days},
            narrative_source=source,
        )


def _check_heap_tables(db, app_cfg, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    for target_db in mssql.resolve_target_databases(sql_cfg):
        rows = mssql.query_in_database(sql_cfg, target_db, SQL_HEAPS, context=f"heaps:{target_db}")
        heaps = [r for r in rows if (r.get("row_count") or 0) >= _HEAP_MIN_ROWS]
        if not heaps:
            continue

        key = f"heap_table_debt:{target_db}"
        active_keys.add(key)
        baseline = generator.render_baseline("heap_table_debt", database_name=target_db, heap_count=len(heaps))
        texts, source = generator.enhance(
            app_cfg.llm, "heap_table_debt", baseline,
            context={"database_name": target_db, "tables": [h["table_name"] for h in heaps][:10]},
        )
        # No fix_sql - picking a clustering key needs to know the table's
        # real access pattern (what it's most commonly filtered/joined on),
        # which is a judgment call, not something derivable from metadata.
        upsert_finding(
            db, server_name=sql_cfg.name, category=CAT_3_6, severity="info", finding_key=key,
            title_en=baseline["title_en"], title_ar=baseline["title_ar"],
            description_en=texts["description_en"], description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
            metric_value=len(heaps), metric_unit="tables",
            raw_data={"database_name": target_db, "tables": [h["table_name"] for h in heaps]},
            narrative_source=source,
        )


def _check_untrusted_constraints(db, app_cfg, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    for target_db in mssql.resolve_target_databases(sql_cfg):
        rows = mssql.query_in_database(
            sql_cfg, target_db, SQL_UNTRUSTED_CONSTRAINTS, context=f"untrusted_constraints:{target_db}",
        )
        if not rows:
            continue

        key = f"untrusted_constraint_debt:{target_db}"
        active_keys.add(key)
        baseline = generator.render_baseline("untrusted_constraint_debt", database_name=target_db, constraint_count=len(rows))
        texts, source = generator.enhance(
            app_cfg.llm, "untrusted_constraint_debt", baseline,
            context={"database_name": target_db, "constraints": rows[:10]},
        )
        fix_sql = build_fix_sql("untrusted_constraint_debt", {"constraints": rows}, database_name=target_db)
        upsert_finding(
            db, server_name=sql_cfg.name, category=CAT_1_3, severity="warning", finding_key=key,
            title_en=baseline["title_en"], title_ar=baseline["title_ar"],
            description_en=texts["description_en"], description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
            metric_value=len(rows), metric_unit="constraints",
            raw_data={"database_name": target_db, "constraints": rows},
            fix_sql=fix_sql, narrative_source=source,
        )


def _check_unindexed_foreign_keys(db, app_cfg, active_keys) -> None:
    sql_cfg = app_cfg.sql_server
    for target_db in mssql.resolve_target_databases(sql_cfg):
        fk_rows = mssql.query_in_database(
            sql_cfg, target_db, SQL_FOREIGN_KEY_COLUMNS, context=f"fk_columns:{target_db}",
        )
        fks: dict[tuple[str, str], list[str]] = {}
        for r in fk_rows:
            fks.setdefault((r["table_name"], r["fk_name"]), []).append(r["column_name"])

        index_rows = mssql.query_in_database(
            sql_cfg, target_db, SQL_INDEX_KEY_COLUMNS, context=f"index_key_columns_for_fk:{target_db}",
        )
        indexes_by_table: dict[str, list[list[str]]] = {}
        for r in index_rows:
            if r.get("key_columns"):
                indexes_by_table.setdefault(r["table_name"], []).append(r["key_columns"].split(","))

        unindexed = []
        for (table_name, fk_name), fk_columns in fks.items():
            table_indexes = indexes_by_table.get(table_name, [])
            covered = any(idx_cols[: len(fk_columns)] == fk_columns for idx_cols in table_indexes)
            if not covered:
                unindexed.append({"table_name": table_name, "fk_name": fk_name, "columns": fk_columns})
        if not unindexed:
            continue

        key = f"unindexed_foreign_key_debt:{target_db}"
        active_keys.add(key)
        baseline = generator.render_baseline(
            "unindexed_foreign_key_debt", database_name=target_db, fk_count=len(unindexed),
        )
        texts, source = generator.enhance(
            app_cfg.llm, "unindexed_foreign_key_debt", baseline,
            context={"database_name": target_db, "foreign_keys": unindexed[:10]},
        )
        fix_sql = build_fix_sql("unindexed_foreign_key_debt", {"foreign_keys": unindexed}, database_name=target_db)
        upsert_finding(
            db, server_name=sql_cfg.name, category=CAT_3_6, severity="warning", finding_key=key,
            title_en=baseline["title_en"], title_ar=baseline["title_ar"],
            description_en=texts["description_en"], description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
            metric_value=len(unindexed), metric_unit="foreign keys",
            raw_data={"database_name": target_db, "foreign_keys": unindexed},
            fix_sql=fix_sql, narrative_source=source,
        )


def _check_sysadmin_membership(db, app_cfg, active_keys) -> None:
    """Server-wide, not per-database - sysadmin membership is an instance-
    level concept, so this runs once, not once per monitored database."""
    sql_cfg = app_cfg.sql_server
    rows = mssql.query_safe(sql_cfg, SQL_SYSADMIN_MEMBERS, context="sysadmin_members")
    if not rows:
        return
    names = [r["login_name"] for r in rows]

    key = "sysadmin_membership_audit"
    active_keys.add(key)
    severity = "warning" if len(names) > _SYSADMIN_WARNING_THRESHOLD else "info"
    baseline = generator.render_baseline("sysadmin_membership_audit", login_count=len(names), login_names=names)
    texts, source = generator.enhance(
        app_cfg.llm, "sysadmin_membership_audit", baseline, context={"login_names": names},
    )
    # No fix_sql - removing sysadmin from a login is exactly the kind of
    # irreversible-if-wrong action this app never auto-suggests a script for.
    upsert_finding(
        db, server_name=sql_cfg.name, category=CAT_1_3, severity=severity, finding_key=key,
        title_en=baseline["title_en"], title_ar=baseline["title_ar"],
        description_en=texts["description_en"], description_ar=texts["description_ar"],
        recommendation_en=texts["recommendation_en"], recommendation_ar=texts["recommendation_ar"],
        metric_value=len(names), metric_unit="logins",
        raw_data={"login_names": names}, narrative_source=source,
    )
