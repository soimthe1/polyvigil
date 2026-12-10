"""
Collects a snapshot of "what is happening right now" and:
  1) writes numeric fields to InfluxDB (for trending + the Overview trend charts)
  2) upserts a single JSON snapshot row in Postgres (for the Overview page)
"""
from __future__ import annotations

import datetime as dt
import logging

from shared.config import AppConfig
from shared.db import session_scope
from shared.models import Snapshot

from engine.collectors.pain_points_immediate import SQL_DISK_FREE
from engine.connectors import influx, mssql
from shared.json_safe import json_safe

logger = logging.getLogger(__name__)


SQL_SYS_INFO = """
SELECT cpu_count, physical_memory_kb, sqlserver_start_time,
       DATEDIFF(SECOND, sqlserver_start_time, GETDATE()) AS uptime_seconds
FROM sys.dm_os_sys_info
"""

SQL_PERF_COUNTERS = """
SELECT counter_name, cntr_value, instance_name
FROM sys.dm_os_performance_counters
WHERE counter_name IN (
    'Batch Requests/sec', 'Page life expectancy', 'Buffer cache hit ratio',
    'User Connections', 'Processes blocked', 'Target Server Memory (KB)',
    'Total Server Memory (KB)'
)
"""

# Real CPU utilization % via the scheduler-monitor ring buffer - SQL Server
# refreshes this internally roughly once a minute. This is the standard,
# well-established technique for getting actual CPU% (not batch requests as
# a proxy) without needing an external OS-level metrics source.
SQL_CPU_UTILIZATION = """
SELECT TOP 1
    SQLProcessUtilization,
    SystemIdle,
    100 - SystemIdle - SQLProcessUtilization AS OtherProcessUtilization
FROM (
    SELECT TOP 1
        record.value('(./Record/@id)[1]', 'int') AS record_id,
        record.value('(./Record/SchedulerMonitorEvent/SystemHealth/SystemIdle)[1]', 'int') AS SystemIdle,
        record.value('(./Record/SchedulerMonitorEvent/SystemHealth/ProcessUtilization)[1]', 'int') AS SQLProcessUtilization
    FROM (
        SELECT CONVERT(XML, record) AS record
        FROM sys.dm_os_ring_buffers
        WHERE ring_buffer_type = N'RING_BUFFER_SCHEDULER_MONITOR'
          AND record LIKE '%<SystemHealth>%'
    ) AS x
    ORDER BY record_id DESC
) AS y
"""

SQL_SESSIONS = """
SELECT
    SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS running,
    SUM(CASE WHEN blocking_session_id <> 0 THEN 1 ELSE 0 END) AS blocked,
    COUNT(*) AS total
FROM sys.dm_exec_requests
"""

# Pulls a wider pool (30, not 10) of non-benign wait types by lifetime total,
# so that whichever ones are ACTUALLY GROWING right now still have a prior
# sample to diff against even if they're not in the lifetime top 10. The
# lifetime cumulative number itself is never shown to the user - see
# _compute_wait_deltas() for why, and what's actually displayed instead.
SQL_TOP_WAITS = """
SELECT TOP 30 wait_type, wait_time_ms, waiting_tasks_count
FROM sys.dm_os_wait_stats
WHERE wait_type NOT IN (
    -- Standard benign/background wait exclusion list (matches common
    -- community-maintained lists, e.g. Glenn Berry's diagnostic queries) -
    -- these accumulate constantly by design and are never actionable.
    'SLEEP_TASK','BROKER_TASK_STOP','SQLTRACE_BUFFER_FLUSH','CLR_AUTO_EVENT','CLR_MANUAL_EVENT',
    'LAZYWRITER_SLEEP','XE_TIMER_EVENT','XE_DISPATCHER_WAIT','XE_DISPATCHER_JOIN','XE_LIVE_TARGET_TVF',
    'REQUEST_FOR_DEADLOCK_SEARCH','LOGMGR_QUEUE','CHECKPOINT_QUEUE','DIRTY_PAGE_POLL',
    'HADR_FILESTREAM_IOMGR_IOCOMPLETION','HADR_WORK_QUEUE','BROKER_TRANSMITTER','BROKER_EVENTHANDLER',
    'BROKER_RECEIVE_WAITFOR','BROKER_TO_FLUSH','FT_IFTS_SCHEDULER_IDLE_WAIT','SOS_WORK_DISPATCHER',
    'SQLTRACE_INCREMENTAL_FLUSH_SLEEP','ONDEMAND_TASK_QUEUE','SP_SERVER_DIAGNOSTICS_SLEEP',
    'QDS_ASYNC_QUEUE','QDS_SHUTDOWN_QUEUE','QDS_PERSIST_TASK_MAIN_LOOP_SLEEP','QDS_CLEANUP_STALE_QUERIES_TASK_MAIN_LOOP_SLEEP','DBMIRROR_EVENTS_QUEUE','DBMIRROR_WORKER_QUEUE','DBMIRRORING_CMD',
    'SLEEP_MASTERDBREADY','SLEEP_BPOOL_FLUSH','SLEEP_SYSTEMTASK','WAIT_FOR_RESULTS','RESOURCE_QUEUE',
    'SERVER_IDLE_CHECK','PWAIT_ALL_COMPONENTS_INITIALIZED','SLEEP_DCOMSTARTUP','SLEEP_MSDBSTARTUP',
    'SLEEP_TEMPDBSTARTUP','DIAGNOSTIC_HEARTBEAT','WAITFOR'
)
ORDER BY wait_time_ms DESC
"""

SQL_DB_SIZES = """
SELECT
    DB_NAME(database_id) AS database_name,
    type_desc,
    SUM(size) * 8.0 / 1024 AS size_mb
FROM sys.master_files
GROUP BY database_id, type_desc
"""

SQL_IO_LATENCY = """
SELECT TOP 10
    DB_NAME(vfs.database_id) AS database_name,
    mf.physical_name,
    vfs.io_stall_read_ms, vfs.num_of_reads,
    vfs.io_stall_write_ms, vfs.num_of_writes
FROM sys.dm_io_virtual_file_stats(NULL, NULL) vfs
JOIN sys.master_files mf ON vfs.database_id = mf.database_id AND vfs.file_id = mf.file_id
ORDER BY (vfs.io_stall_read_ms + vfs.io_stall_write_ms) DESC
"""

SQL_TEMPDB_USAGE = """
SELECT
    SUM(user_object_reserved_page_count) * 8.0 / 1024 AS user_objects_mb,
    SUM(internal_object_reserved_page_count) * 8.0 / 1024 AS internal_objects_mb,
    SUM(version_store_reserved_page_count) * 8.0 / 1024 AS version_store_mb
FROM sys.dm_db_file_space_usage
"""

SQL_AG_HEALTH = """
SELECT
    ar.replica_server_name,
    ars.role_desc,
    adc.synchronization_state_desc,
    adc.is_suspended,
    adc.log_send_queue_size,
    adc.redo_queue_size
FROM sys.dm_hadr_availability_replica_states ars
JOIN sys.availability_replicas ar ON ars.replica_id = ar.replica_id
JOIN sys.dm_hadr_database_replica_states adc ON ars.replica_id = adc.replica_id
"""


def _build_counters(perf_counters: list[dict]) -> dict:
    """Most of the counters we query are single-instance (empty instance_name),
    but Page Life Expectancy is split per NUMA/buffer-node on servers with
    soft-NUMA enabled - there's no single 'aggregate' row to filter for in
    that case. Take the worst (lowest) value across all instances for PLE,
    since that's the one that actually matters for "is there memory
    pressure right now" - everything else keeps the simple empty-instance
    filter, which is reliable for those counters."""
    counters: dict = {}
    for row in perf_counters:
        name = row["counter_name"].strip()
        if name == "Page life expectancy":
            current = counters.get(name)
            counters[name] = row["cntr_value"] if current is None else min(current, row["cntr_value"])
        # instance_name is nchar(128): "empty" arrives as 128 spaces, so strip before testing.
        # (Testing the raw value silently dropped every single-instance counter for months.)
        elif not (row["instance_name"] or "").strip():
            counters[name] = row["cntr_value"]
    return counters


def _load_previous_wait_snapshot(server_name: str) -> tuple[dict, dict, dt.datetime | None]:
    """Reads the PREVIOUS snapshot's raw wait totals AND raw cumulative
    counters (e.g. Batch Requests/sec), before this cycle overwrites them -
    this is the baseline the new sample gets diffed against. Returns
    ({}, {}, None) on the very first run for a server."""
    with session_scope() as db:
        row = db.get(Snapshot, server_name)
        if row is None:
            return {}, {}, None
        raw_waits = row.data.get("_wait_stats_raw", {})
        raw_counters = row.data.get("_counters_raw", {})
        captured_at = row.data.get("captured_at")
        captured_dt = dt.datetime.fromisoformat(captured_at) if captured_at else None
        return raw_waits, raw_counters, captured_dt


# Counters from sys.dm_os_performance_counters that are CUMULATIVE
# (PERF_COUNTER_BULK_COUNT) rather than instantaneous, despite the "/sec"
# name SQL Server gives them. cntr_value for these is a running total since
# the SQL Server service last started - Perfmon (and every other real
# monitoring tool) never shows that raw number; it samples twice and divides
# the delta by the elapsed time to get an actual per-second rate. Displaying
# the raw cumulative value instead (as this app used to) is why the Overview
# "live signal" and its "Batch Requests/sec" chart never looked like
# they were updating in real time - the number is real, it's just the wrong
# number (a multi-billion lifetime total barely moves visually cycle to
# cycle, and the y-axis has to accommodate that huge value instead of the
# tiny, meaningful variation).
CUMULATIVE_RATE_COUNTERS = ("Batch Requests/sec",)


def _compute_counter_rate(
    name: str, current: float | None, previous: float | None, previous_time: dt.datetime | None, now: dt.datetime
) -> float | None:
    """Mirrors _compute_wait_deltas' delta-over-time approach, but for a
    single scalar cumulative counter instead of a list of wait types.
    Returns None (rather than 0 or the raw number) when there's no valid
    baseline yet - first run ever, or SQL Server restarted between samples -
    since a rate genuinely can't be computed in either case, and showing a
    wrong number is worse than showing nothing for one cycle.

    Every None path logs WHY - this used to fail silently, which made a
    persistent (not just first-cycle) "Batch Requests/sec never shows up"
    report impossible to diagnose from logs alone. If it's still empty
    after 2+ collection cycles, these log lines say exactly which branch
    is being hit every single time."""
    if current is None:
        logger.warning("%s: not present in this cycle's DMV result at all - check the SQL_PERF_COUNTERS query/permissions", name)
        return None
    if previous is None or not previous_time:
        logger.info("%s: no previous sample yet (first run, or no baseline stored) - will compute starting next cycle", name)
        return None
    elapsed_seconds = (now - previous_time).total_seconds()
    if elapsed_seconds <= 0:
        logger.warning(
            "%s: non-positive elapsed time since previous sample (%.1fs, previous_time=%s, now=%s) - "
            "check for clock skew or multiple engine processes writing the same server_name",
            name, elapsed_seconds, previous_time.isoformat(), now.isoformat(),
        )
        return None
    delta = current - previous
    if delta < 0:
        logger.warning(
            "%s: counter went backwards (current=%s < previous=%s) - SQL Server restarted between samples, "
            "or two engine processes are both writing this server_name and racing each other",
            name, current, previous,
        )
        return None  # counter reset - SQL Server restarted between samples
    return delta / elapsed_seconds


def _compute_wait_deltas(raw_waits: list[dict], previous_map: dict, previous_time: dt.datetime | None, now: dt.datetime) -> list[dict]:
    """sys.dm_os_wait_stats is CUMULATIVE SINCE SQL SERVER LAST RESTARTED -
    a raw total like '6,810,481s' is meaningless without knowing how long
    the instance has been up, and doesn't tell you whether that wait is
    still happening or was all racked up months ago. What's actually
    useful is the DELTA since the last sample - "how much of this wait
    accumulated in roughly the last minute" - which is what gets shown.

    Returns the top waits BY DELTA (not by lifetime total), so a wait type
    that's spiking right now surfaces even if some other wait type has a
    bigger lifetime total from something long past."""
    window_seconds = (now - previous_time).total_seconds() if previous_time else None
    if not window_seconds or window_seconds <= 0:
        return []  # first run ever for this server - no baseline yet to diff against

    deltas = []
    for row in raw_waits:
        wait_type = row["wait_type"]
        current_ms = row["wait_time_ms"] or 0
        prev_ms = previous_map.get(wait_type)
        if prev_ms is None:
            continue  # wasn't in the previous sample's top 30 - no baseline for it yet
        delta_ms = current_ms - prev_ms
        if delta_ms < 0:
            continue  # counter reset - SQL Server restarted between samples, skip this cycle
        if delta_ms == 0:
            continue  # nothing accumulated in this window - not worth showing
        deltas.append({"wait_type": wait_type, "delta_ms": delta_ms, "window_seconds": window_seconds})

    deltas.sort(key=lambda d: d["delta_ms"], reverse=True)
    return deltas[:6]


def collect(app_cfg: AppConfig) -> dict:
    sql_cfg = app_cfg.sql_server
    now = dt.datetime.utcnow()

    previous_wait_map, previous_counters_raw, previous_wait_time = _load_previous_wait_snapshot(sql_cfg.name)

    sys_info = mssql.query_safe(sql_cfg, SQL_SYS_INFO, context="sys_info")
    perf_counters = mssql.query_safe(sql_cfg, SQL_PERF_COUNTERS, context="perf_counters")
    cpu_util = mssql.query_safe(sql_cfg, SQL_CPU_UTILIZATION, context="cpu_utilization")
    sessions = mssql.query_safe(sql_cfg, SQL_SESSIONS, context="sessions")
    raw_waits = mssql.query_safe(sql_cfg, SQL_TOP_WAITS, context="top_waits")
    db_sizes = mssql.query_safe(sql_cfg, SQL_DB_SIZES, context="db_sizes")
    io_latency = mssql.query_safe(sql_cfg, SQL_IO_LATENCY, context="io_latency")
    tempdb = mssql.query_in_database(sql_cfg, "tempdb", SQL_TEMPDB_USAGE, context="tempdb_usage")
    ag_health = mssql.query_safe(sql_cfg, SQL_AG_HEALTH, context="ag_health") if sql_cfg.type == "ag_listener" else []
    disk_free = mssql.query_safe(sql_cfg, SQL_DISK_FREE, context="disk_free")

    counters = _build_counters(perf_counters)
    top_waits = _compute_wait_deltas(raw_waits, previous_wait_map, previous_wait_time, now)

    # Raw cumulative counter values, captured BEFORE we overwrite them below -
    # this cycle's baseline for next cycle's rate computation.
    raw_cumulative_counters = {name: counters[name] for name in CUMULATIVE_RATE_COUNTERS if name in counters}

    for name in CUMULATIVE_RATE_COUNTERS:
        rate = _compute_counter_rate(name, raw_cumulative_counters.get(name), previous_counters_raw.get(name), previous_wait_time, now)
        if rate is None:
            # No baseline yet (first run) or a restart just happened - drop it
            # rather than show the raw cumulative number mislabeled as a rate.
            # See _compute_counter_rate's log line above for exactly why.
            counters.pop(name, None)
        else:
            logger.info("%s: computed rate = %.2f/sec", name, rate)
            counters[name] = rate

    snapshot = {
        "captured_at": now.isoformat(),
        "sys_info": sys_info[0] if sys_info else {},
        "counters": counters,
        "cpu_utilization": cpu_util[0] if cpu_util else {},
        "sessions": sessions[0] if sessions else {},
        "top_waits": top_waits,
        # Raw cumulative totals kept only so NEXT cycle can diff against them -
        # never shown to the user directly (see _compute_wait_deltas docstring
        # and _compute_counter_rate above).
        "_wait_stats_raw": {row["wait_type"]: row["wait_time_ms"] for row in raw_waits},
        "_counters_raw": raw_cumulative_counters,
        "db_sizes": db_sizes,
        "io_latency": io_latency,
        "tempdb": tempdb[0] if tempdb else {},
        "ag_health": ag_health,
        "disk_free": disk_free,
    }

    _write_to_influx(app_cfg, sql_cfg.name, snapshot)
    _upsert_snapshot(sql_cfg.name, snapshot)
    return snapshot


def _write_to_influx(app_cfg: AppConfig, server_name: str, snapshot: dict) -> None:
    tags = {"server": server_name}
    counters = snapshot["counters"]
    cpu = snapshot["cpu_utilization"]
    influx.write_metrics(app_cfg.storage.influxdb, "sql_counters", tags, {
        "batch_requests_per_sec": counters.get("Batch Requests/sec"),
        "page_life_expectancy": counters.get("Page life expectancy"),
        "user_connections": counters.get("User Connections"),
        "processes_blocked": counters.get("Processes blocked"),
        "total_server_memory_kb": counters.get("Total Server Memory (KB)"),
        "target_server_memory_kb": counters.get("Target Server Memory (KB)"),
        "cpu_percent": cpu.get("SQLProcessUtilization"),
        "other_process_cpu_percent": cpu.get("OtherProcessUtilization"),
    })

    sessions = snapshot["sessions"]
    influx.write_metrics(app_cfg.storage.influxdb, "sql_sessions", tags, {
        "running": sessions.get("running"),
        "blocked": sessions.get("blocked"),
        "total": sessions.get("total"),
    })

    tempdb = snapshot["tempdb"]
    influx.write_metrics(app_cfg.storage.influxdb, "sql_tempdb", tags, {
        "user_objects_mb": tempdb.get("user_objects_mb"),
        "internal_objects_mb": tempdb.get("internal_objects_mb"),
        "version_store_mb": tempdb.get("version_store_mb"),
    })

    for row in snapshot["db_sizes"]:
        influx.write_metrics(
            app_cfg.storage.influxdb, "sql_db_size",
            {**tags, "database": row["database_name"], "file_type": row["type_desc"]},
            {"size_mb": row["size_mb"]},
        )

    for row in snapshot["top_waits"]:
        influx.write_metrics(
            app_cfg.storage.influxdb, "sql_wait_stats",
            {**tags, "wait_type": row["wait_type"]},
            {"delta_ms": row["delta_ms"], "window_seconds": row["window_seconds"]},
        )

    for row in snapshot["disk_free"]:
        if row.get("pct_free") is None:
            continue
        influx.write_metrics(
            app_cfg.storage.influxdb, "sql_disk_free",
            {**tags, "volume": row["volume_mount_point"]},
            {"pct_free": row["pct_free"], "available_gb": row["available_gb"], "total_gb": row["total_gb"]},
        )


def _upsert_snapshot(server_name: str, snapshot: dict) -> None:
    safe_snapshot = json_safe(snapshot)
    with session_scope() as db:
        row = db.get(Snapshot, server_name)
        if row is None:
            row = Snapshot(server_name=server_name, data=safe_snapshot, captured_at=dt.datetime.utcnow())
            db.add(row)
        else:
            row.data = safe_snapshot
            row.captured_at = dt.datetime.utcnow()
