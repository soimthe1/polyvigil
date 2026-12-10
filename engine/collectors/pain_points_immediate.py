from __future__ import annotations

from shared.config import SqlServerConfig

from engine.connectors import mssql

SQL_BLOCKING = """
SELECT
    r.session_id, r.blocking_session_id, r.wait_type, r.wait_time,
    r.status, DB_NAME(r.database_id) AS database_name,
    t.text AS sql_text
FROM sys.dm_exec_requests r
CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t
WHERE r.blocking_session_id <> 0
"""

SQL_MISSING_INDEXES = """
SELECT TOP 15
    DB_NAME(mid.database_id) AS database_name,
    OBJECT_NAME(mid.object_id, mid.database_id) AS table_name,
    mid.equality_columns, mid.inequality_columns, mid.included_columns,
    migs.avg_total_user_cost * migs.avg_user_impact * (migs.user_seeks + migs.user_scans) AS impact_score,
    migs.user_seeks, migs.user_scans
FROM sys.dm_db_missing_index_details mid
JOIN sys.dm_db_missing_index_groups mig ON mid.index_handle = mig.index_handle
JOIN sys.dm_db_missing_index_group_stats migs ON mig.index_group_handle = migs.group_handle
ORDER BY impact_score DESC
"""

SQL_FRAGMENTATION = """
SELECT TOP 20
    DB_NAME() AS database_name,
    OBJECT_NAME(ips.object_id) AS table_name,
    i.name AS index_name,
    ips.avg_fragmentation_in_percent,
    ips.page_count
FROM sys.dm_db_index_physical_stats(DB_ID(), NULL, NULL, NULL, 'LIMITED') ips
JOIN sys.indexes i ON ips.object_id = i.object_id AND ips.index_id = i.index_id
WHERE ips.page_count > 500 AND ips.avg_fragmentation_in_percent > 10
ORDER BY ips.avg_fragmentation_in_percent DESC
"""

SQL_STALE_STATS = """
SELECT TOP 20
    DB_NAME() AS database_name,
    OBJECT_NAME(s.object_id) AS table_name,
    s.name AS stats_name,
    sp.last_updated,
    sp.rows,
    sp.modification_counter
FROM sys.stats s
CROSS APPLY sys.dm_db_stats_properties(s.object_id, s.stats_id) sp
WHERE sp.modification_counter > 0
ORDER BY sp.last_updated ASC
"""

# Per-database transaction log health - VLF count via sys.dm_db_log_info
# (SQL 2017+ - fine, target is 2019) and used% via sys.dm_db_log_space_usage.
# Both are current-database-context views, hence part of the per-db loop
# alongside fragmentation/stale stats.
SQL_LOG_HEALTH = """
SELECT
    DB_NAME() AS database_name,
    (SELECT COUNT(*) FROM sys.dm_db_log_info(DB_ID())) AS vlf_count,
    lsu.total_log_size_in_bytes / 1048576.0 AS log_size_mb,
    lsu.used_log_space_in_percent AS log_used_percent,
    -- Logical name of the log file, so a real DBCC SHRINKFILE / ALTER
    -- DATABASE ... MODIFY FILE fix can be generated for log_vlf_high
    -- (see shared/narrative/fix_sql.py) instead of just reporting the count.
    (SELECT TOP 1 name FROM sys.database_files WHERE type_desc = 'LOG') AS log_logical_name
FROM sys.dm_db_log_space_usage lsu
"""

SQL_DISK_FREE = """
SELECT DISTINCT
    vs.volume_mount_point,
    vs.total_bytes / 1073741824.0 AS total_gb,
    vs.available_bytes / 1073741824.0 AS available_gb,
    (vs.available_bytes * 100.0 / NULLIF(vs.total_bytes, 0)) AS pct_free
FROM sys.master_files mf
CROSS APPLY sys.dm_os_volume_stats(mf.database_id, mf.file_id) vs
"""

SQL_FAILED_JOBS = """
SELECT TOP 20
    j.name AS job_name,
    h.run_date, h.run_time, h.run_duration, h.message
FROM msdb.dbo.sysjobhistory h
JOIN msdb.dbo.sysjobs j ON h.job_id = j.job_id
WHERE h.run_status = 0 AND h.step_id = 0
ORDER BY h.run_date DESC, h.run_time DESC
"""

# --- Tier 1/2 additions -----------------------------------------------------

SQL_DATABASE_STATE = """
SELECT name AS database_name, state_desc
FROM sys.databases
WHERE state_desc <> 'ONLINE'
"""

SQL_TEMPDB_FILE_COUNT = """
SELECT
    COUNT(*) AS file_count,
    -- One existing data file's physical path, so a real ALTER DATABASE
    -- tempdb ADD FILE fix can be generated (matching folder + naming
    -- convention) instead of just reporting the count vs. recommendation.
    MAX(physical_name) AS sample_physical_name
FROM tempdb.sys.database_files
WHERE type_desc = 'ROWS'
"""

SQL_LONG_RUNNING_TRANSACTIONS = """
SELECT
    st.session_id,
    DATEDIFF(SECOND, at.transaction_begin_time, GETDATE()) AS duration_seconds,
    DB_NAME(s.database_id) AS database_name,
    s.login_name,
    s.host_name,
    s.program_name
FROM sys.dm_tran_active_transactions at
JOIN sys.dm_tran_session_transactions st ON at.transaction_id = st.transaction_id
JOIN sys.dm_exec_sessions s ON st.session_id = s.session_id
WHERE at.transaction_begin_time IS NOT NULL
ORDER BY at.transaction_begin_time ASC
"""

SQL_CONFIG_SETTINGS = """
SELECT name, CAST(value AS BIGINT) AS value, CAST(value_in_use AS BIGINT) AS value_in_use
FROM sys.configurations
WHERE name IN ('max degree of parallelism', 'cost threshold for parallelism', 'max server memory (MB)')
"""

# Deadlock presence/count/recency from the always-on system_health XE session -
# deliberately NOT parsing the full deadlock graph (victim/blocker query text)
# for v1: count + timestamp is enough to tell a DBA "go look in SSMS/XEProfiler",
# and avoids a much more complex XML-shredding implementation for now.
SQL_DEADLOCKS = """
WITH CTE AS (
    SELECT CAST(xet.target_data AS XML) AS TargetData
    FROM sys.dm_xe_session_targets xet
    JOIN sys.dm_xe_sessions xes ON xet.event_session_address = xes.address
    WHERE xes.name = 'system_health' AND xet.target_name = 'ring_buffer'
)
SELECT
    event_xml.value('(@timestamp)[1]', 'datetime2') AS event_time
FROM CTE
CROSS APPLY TargetData.nodes('RingBufferTarget/event[@name="xml_deadlock_report"]') AS T(event_xml)
ORDER BY event_time DESC
"""

SQL_BACKUP_STATUS = """
SELECT
    d.name AS database_name,
    d.recovery_model_desc,
    MAX(CASE WHEN b.type = 'D' THEN b.backup_finish_date END) AS last_full_backup,
    MAX(CASE WHEN b.type = 'L' THEN b.backup_finish_date END) AS last_log_backup
FROM sys.databases d
LEFT JOIN msdb.dbo.backupset b ON b.database_name = d.name
WHERE d.database_id > 4 AND d.state_desc = 'ONLINE'
GROUP BY d.name, d.recovery_model_desc
"""


def collect_raw(cfg: SqlServerConfig) -> dict:
    # Set sql_server.databases_to_monitor in config.yaml to restrict this to
    # a specific subset instead of auto-discovering every online database.
    target_dbs = mssql.resolve_target_databases(cfg)

    fragmentation: list[dict] = []
    stale_stats: list[dict] = []
    log_health: list[dict] = []
    for db in target_dbs:
        fragmentation += mssql.query_in_database(cfg, db, SQL_FRAGMENTATION, context=f"fragmentation:{db}")
        stale_stats += mssql.query_in_database(cfg, db, SQL_STALE_STATS, context=f"stale_stats:{db}")
        log_health += mssql.query_in_database(cfg, db, SQL_LOG_HEALTH, context=f"log_health:{db}")

    return {
        "blocking": mssql.query_safe(cfg, SQL_BLOCKING, context="blocking"),
        "missing_indexes": mssql.query_safe(cfg, SQL_MISSING_INDEXES, context="missing_indexes"),
        "fragmentation": fragmentation,
        "stale_stats": stale_stats,
        "log_health": log_health,
        "disk_free": mssql.query_safe(cfg, SQL_DISK_FREE, context="disk_free"),
        "failed_jobs": mssql.query_safe(cfg, SQL_FAILED_JOBS, context="failed_jobs"),
        "database_state": mssql.query_safe(cfg, SQL_DATABASE_STATE, context="database_state"),
        "tempdb_file_count": mssql.query_safe(cfg, SQL_TEMPDB_FILE_COUNT, context="tempdb_file_count"),
        "long_running_transactions": mssql.query_safe(cfg, SQL_LONG_RUNNING_TRANSACTIONS, context="long_running_transactions"),
        "config_settings": mssql.query_safe(cfg, SQL_CONFIG_SETTINGS, context="config_settings"),
        "deadlocks": mssql.query_safe(cfg, SQL_DEADLOCKS, context="deadlocks"),
        "backup_status": mssql.query_safe(cfg, SQL_BACKUP_STATUS, context="backup_status"),
    }
