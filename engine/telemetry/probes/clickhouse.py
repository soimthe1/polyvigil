"""ClickHouse over its HTTP interface (port 8123): system tables only, read-only. Workload, merges and
parts, inserts delayed or rejected, memory against the server limit, tables, query log, mutations,
detached parts, replication, dictionaries, users and backups; DBA checks in clickhouse_dba."""
from __future__ import annotations

import datetime as dt

import requests

from engine.telemetry.probes import TIMEOUT, clickhouse_dba as dba, http_base, issue, pct

AGENT = "polyvigil-monitor"   # our own queries are left out of Query analysis by this user agent


def _query(base: str, conn: dict, sql: str) -> list[dict]:
    opts = conn.get("options") or {}
    headers = {"X-ClickHouse-User": conn.get("username") or "default", "User-Agent": AGENT}
    if conn.get("password"):
        headers["X-ClickHouse-Key"] = conn["password"]
    resp = requests.post(f"{base}/?readonly=1", data=f"{sql} FORMAT JSON", headers=headers,
                         timeout=TIMEOUT * 2, verify=not opts.get("tls_insecure"))
    if resp.status_code in (401, 403) or "Authentication failed" in resp.text[:300]:
        raise PermissionError("Sign-in refused - check user name / password")
    resp.raise_for_status()
    return resp.json().get("data", [])


QUERY_LOG = f"""
SELECT normalized_query_hash AS h, any(normalizeQuery(query)) AS normalized, any(query) AS sample,
       count() AS runs, countIf(type IN ('ExceptionBeforeStart', 'ExceptionWhileProcessing')) AS failed,
       avg(query_duration_ms) AS avg_ms, max(query_duration_ms) AS max_ms, avg(read_rows) AS read_rows,
       avg(result_rows) AS result_rows, avg(written_rows) AS written_rows, max(memory_usage) AS max_memory,
       any(query_kind) AS kind, any(tables) AS tables, max(event_time) AS at,
       anyIf(exception, exception != '') AS error
FROM system.query_log
WHERE event_time > now() - INTERVAL 1 HOUR AND type != 'QueryStart' AND is_initial_query
  AND http_user_agent != '{AGENT}' AND NOT has(databases, 'system')
GROUP BY h ORDER BY sum(query_duration_ms) DESC LIMIT 30"""

TABLES = """
SELECT concat(p.database, '.', p.table) AS name, any(t.engine) AS engine, any(t.sorting_key) AS sorting_key,
       any(t.partition_key) AS partition_key, sum(p.rows) AS rows, sum(p.bytes_on_disk) AS bytes,
       round(sum(p.data_uncompressed_bytes) / greatest(sum(p.data_compressed_bytes), 1), 1) AS ratio,
       count() AS parts, uniqExact(p.partition) AS partitions,
       positionCaseInsensitive(any(t.create_table_query), ' TTL ') > 0 AS ttl
FROM system.parts AS p INNER JOIN system.tables AS t ON t.database = p.database AND t.name = p.table
WHERE p.active GROUP BY name ORDER BY bytes DESC LIMIT 80"""


def collect(conn: dict) -> dict:
    base = http_base(conn, 8123)

    def q(sql: str, default=None):
        try:
            return _query(base, conn, sql)
        except PermissionError:
            raise
        except Exception:  # noqa: BLE001 - a table this version lacks, or no right on it
            return default

    head = _query(base, conn, "SELECT version() AS v, uptime() AS up")[0]
    m = {r["metric"]: float(r["value"]) for r in q("SELECT metric, value FROM system.metrics WHERE metric IN "
                                                    "('Query','TCPConnection','HTTPConnection','MemoryTracking','Merge',"
                                                    "'BackgroundMergesAndMutationsPoolTask','DelayedInserts')", [])}
    events = {r["event"]: float(r["value"]) for r in q("SELECT event, value FROM system.events WHERE event IN "
                                                        "('Query','FailedQuery','InsertedRows','SelectedRows','RejectedInserts',"
                                                        "'DelayedInserts','SelectQuery','InsertQuery')", [])}
    disk = q("SELECT min(free_space / total_space) * 100 AS free FROM system.disks WHERE total_space > 0", [])
    parts = q("SELECT max(c) AS worst FROM (SELECT count() AS c FROM system.parts WHERE active GROUP BY database, table, partition)", [])
    repl = q("SELECT count() AS total, countIf(is_readonly) AS ro, max(absolute_delay) AS delay FROM system.replicas", [])
    limit = q("SELECT toFloat64OrZero(value) AS v FROM system.server_settings WHERE name = 'max_server_memory_usage'", [])
    os_mem = q("SELECT value AS v FROM system.asynchronous_metrics WHERE metric = 'OSMemoryTotal'", [])
    tables = q(TABLES, []) or []
    log = q(QUERY_LOG, []) or []
    mutations = q("SELECT concat(database, '.', table) AS table, mutation_id AS id, command, latest_fail_reason AS fail "
                  "FROM system.mutations WHERE NOT is_done ORDER BY create_time LIMIT 20", []) or []
    detached = q("SELECT concat(database, '.', table) AS table, reason, count() AS n FROM system.detached_parts GROUP BY table, reason", []) or []
    rqueue = q("SELECT concat(database, '.', table) AS table, type, num_tries AS tries, last_exception AS error "
               "FROM system.replication_queue WHERE num_tries >= 10 LIMIT 20", []) or []
    dicts = q("SELECT name, toString(status) AS status, last_exception AS error FROM system.dictionaries", []) or []
    users = q("SELECT name, toString(auth_type) AS auth FROM system.users")
    backup_log = q("SELECT toString(status) AS status, event_time AS end FROM system.backup_log WHERE status = 'BACKUP_CREATED' "
                   "ORDER BY event_time DESC LIMIT 5")
    backups = backup_log if backup_log is not None else q("SELECT toString(status) AS status, end_time AS end FROM system.backups")

    mem_limit = float(limit[0]["v"]) if limit and float(limit[0]["v"] or 0) else (float(os_mem[0]["v"]) * 0.9 if os_mem else None)
    metrics = {
        "uptime_s": float(head["up"]),
        "running_queries": m.get("Query"),
        "connections": (m.get("TCPConnection") or 0) + (m.get("HTTPConnection") or 0),
        "memory_bytes": m.get("MemoryTracking"),
        "memory_used_pct": pct(m.get("MemoryTracking"), mem_limit) if mem_limit else None,
        "merges_running": m.get("Merge"),
        "background_tasks": m.get("BackgroundMergesAndMutationsPoolTask"),
        "delayed_inserts": m.get("DelayedInserts"),
        "mutations_pending": len(mutations),
        "_queries_total": events.get("Query", 0),
        "_failed_total": events.get("FailedQuery", 0),
        "_inserted_rows": events.get("InsertedRows", 0),
        "_selected_rows": events.get("SelectedRows", 0),
        "_rejected_inserts": events.get("RejectedInserts", 0),
        "_insert_queries": events.get("InsertQuery", 0),
        "disk_free_pct": round(float(disk[0]["free"]), 1) if disk and disk[0]["free"] is not None else None,
        "max_parts_per_partition": float(parts[0]["worst"] or 0) if parts else 0,
        "rows": sum(float(t.get("rows") or 0) for t in tables if not t["name"].startswith("system.")) or None,
        "data_bytes": sum(float(t.get("bytes") or 0) for t in tables) or None,
        "tables": len([t for t in tables if not t["name"].startswith("system.")]),
        "replication_lag_s": float(repl[0]["delay"] or 0) if repl and float(repl[0]["total"]) else 0,
    }
    metrics = {k: v for k, v in metrics.items() if v is not None}

    issues = []
    if repl and float(repl[0]["ro"] or 0) > 0:
        issues.append(issue("readonly_replicas", "critical", f"{int(float(repl[0]['ro']))} replicated table(s) are read-only",
                            f"{int(float(repl[0]['ro']))} جدول/جداول منسوخة في وضع القراءة فقط",
                            "Inserts into these tables fail; usually ClickHouse Keeper / ZooKeeper is unreachable.",
                            "عمليات الإدراج في هذه الجداول تفشل؛ غالبًا بسبب تعذر الوصول إلى ClickHouse Keeper / ZooKeeper.",
                            "Check the Keeper connection, then restart the replicas.", "افحص الاتصال بـ Keeper ثم أعد تشغيل النسخ.",
                            fix="SELECT * FROM system.zookeeper_connection;\nSYSTEM RESTART REPLICAS;", area="availability"))
    table_rows = {t["name"]: int(float(t.get("rows") or 0)) for t in tables}
    names = [t["name"] for t in tables if not t["name"].startswith("system.")]
    table_cols: dict[str, set[str]] = {}
    if names:
        listed = ", ".join("'" + n.replace("'", "") + "'" for n in names)
        for c in q(f"SELECT concat(database, '.', table) AS t, name FROM system.columns WHERE concat(database, '.', table) IN ({listed})", []) or []:
            table_cols.setdefault(c["t"], set()).add(c["name"])
    rows = dba.query_rows(log, table_rows, table_cols)
    # the no-sorting-key fix orders by the columns queries actually filter on
    filtered: dict[str, list[str]] = {}
    for r in log:
        eq, _ = dba._where_columns(r.get("sample") or "")
        for t in r.get("tables") or []:
            filtered.setdefault(t, []).extend(c for c in eq if c not in filtered.get(t, []) and c in table_cols.get(t, set()))
    for t in tables:
        t["columns"] = filtered.get(t["name"], [])
    issues += dba.security(users, not conn.get("password") and (conn.get("username") or "default") == "default")
    issues += dba.table_issues(tables)
    issues += dba.operations(mutations, detached, rqueue, dicts)
    issues += dba.resilience(tables, backups, backup_log is not None, float(head["up"]), dt.datetime.utcnow())
    issues += dba.version_support(head["v"])
    issues += dba.query_issues(rows)

    inventory = [{"name": t["name"], "engine": t.get("engine"), "rows": int(float(t.get("rows") or 0)), "size_bytes": int(float(t.get("bytes") or 0)),
                  "ratio": float(t.get("ratio") or 0), "parts": int(t.get("parts") or 0), "partitions": int(t.get("partitions") or 0),
                  "sorting_key": t.get("sorting_key") or "(none)", "ttl": "yes" if int(t.get("ttl") or 0) else "no"}
                 for t in tables if not t["name"].startswith("system.")][:60]
    return {"version": head["v"], "metrics": metrics, "issues": issues, "info": {"inventory": inventory, "queries": rows[:20]}}
