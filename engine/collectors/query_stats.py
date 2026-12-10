from __future__ import annotations

import datetime as dt
import logging

from shared.config import AppConfig
from shared.db import session_scope
from shared.models import QuerySample

from engine.connectors import mssql

logger = logging.getLogger(__name__)

_QUERY_STATS_COLUMNS = """
    CONVERT(VARCHAR(64), qs.query_hash, 1) AS query_hash,
    DB_NAME(t.dbid) AS database_name,
    t.text AS sql_text,
    qs.execution_count,
    qs.total_worker_time / 1000.0 / NULLIF(qs.execution_count, 0) AS avg_cpu_ms,
    qs.total_elapsed_time / 1000.0 / NULLIF(qs.execution_count, 0) AS avg_duration_ms,
    qs.total_logical_reads * 1.0 / NULLIF(qs.execution_count, 0) AS avg_logical_reads,
    qs.total_worker_time / 1000.0 AS total_cpu_ms,
    CAST(qp.query_plan AS NVARCHAR(MAX)) AS plan_xml
"""

# Ranked by TOTAL cumulative CPU time since the plan was cached - surfaces
# the queries costing the SERVER the most overall, which is dominated by
# high-FREQUENCY queries (a 2ms query run 5 million times easily outranks
# a 20-second query run twice). Good for capacity/load analysis, but on a
# busy production instance it can bury the one genuinely slow, rarely-run
# query that a DBA actually cares about - see SQL_TOP_QUERIES_BY_AVG_DURATION
# below, which exists specifically to catch what this one misses.
SQL_TOP_QUERIES_BY_TOTAL_CPU = f"""
SELECT TOP (?)
    {_QUERY_STATS_COLUMNS}
FROM sys.dm_exec_query_stats qs
CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) t
OUTER APPLY sys.dm_exec_query_plan(qs.plan_handle) qp
WHERE t.text IS NOT NULL
ORDER BY qs.total_worker_time DESC
"""

# Ranked by AVERAGE duration PER EXECUTION instead of total load - this is
# what actually catches "this one query takes 20 seconds" regardless of how
# rarely it runs. Without this second ranking, a low-frequency slow query on
# a busy production server (lots of trivial high-frequency traffic driving
# up everyone else's total_worker_time) would never appear in the
# total-CPU-ranked list above at all - "zero critical queries found" would
# just mean "the DMV never returned it," not "nothing is slow."
SQL_TOP_QUERIES_BY_AVG_DURATION = f"""
SELECT TOP (?)
    {_QUERY_STATS_COLUMNS}
FROM sys.dm_exec_query_stats qs
CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) t
OUTER APPLY sys.dm_exec_query_plan(qs.plan_handle) qp
WHERE t.text IS NOT NULL
ORDER BY (qs.total_elapsed_time * 1.0 / NULLIF(qs.execution_count, 0)) DESC
"""


def collect(app_cfg: AppConfig) -> list[dict]:
    sql_cfg = app_cfg.sql_server
    # Split the configured top_n_queries budget across both rankings rather
    # than doubling the total row count - each ranking gets half (min 5), so
    # this stays cheap while covering both "costs the server the most
    # overall" and "individually the slowest," which are genuinely different
    # queries on any server busy enough to have both patterns.
    half = max(5, app_cfg.collection.top_n_queries // 2)
    by_total_cpu = mssql.query_safe(sql_cfg, SQL_TOP_QUERIES_BY_TOTAL_CPU, params=(half,), context="top_queries_total_cpu")
    by_avg_duration = mssql.query_safe(sql_cfg, SQL_TOP_QUERIES_BY_AVG_DURATION, params=(half,), context="top_queries_avg_duration")

    rows: list[dict] = []
    seen_hashes: set[str] = set()
    for row in by_total_cpu + by_avg_duration:
        query_hash = row.get("query_hash")
        if query_hash in seen_hashes:
            continue
        seen_hashes.add(query_hash)
        rows.append(row)

    with session_scope() as db:
        for row in rows:
            db.add(QuerySample(
                server_name=sql_cfg.name,
                query_hash=row.get("query_hash") or "unknown",
                sql_text=(row.get("sql_text") or "")[:8000],
                database_name=row.get("database_name"),
                execution_count=row.get("execution_count"),
                avg_cpu_ms=row.get("avg_cpu_ms"),
                avg_duration_ms=row.get("avg_duration_ms"),
                avg_logical_reads=row.get("avg_logical_reads"),
                total_cpu_ms=row.get("total_cpu_ms"),
                plan_xml=row.get("plan_xml"),
                captured_at=dt.datetime.utcnow(),
            ))

    logger.info("Captured %d query samples for %s", len(rows), sql_cfg.name)
    return rows
