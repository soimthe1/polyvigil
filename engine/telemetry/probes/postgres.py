"""PostgreSQL 13-17: sessions, transactions, cache, deadlocks, temp files, checkpoints, replication and slots,
WAL archiving, transaction ID age, database and table sizes, and the DBA checks in postgres_dba (security,
resilience, configuration, vacuum, indexes, query analysis from pg_stat_statements). Needs pg_monitor;
superuser adds pg_hba.conf and password checks. Every statement carries postgres_dba.TAG, so the monitor's
own work never shows up in Query analysis."""
from __future__ import annotations

import time
from decimal import Decimal

import psycopg2

from engine.telemetry.probes import minio_dba, pct
from engine.telemetry.probes import postgres_dba as dba

APP_NAME = "polyvigil-monitor"
MAX_DBS = 10            # databases read in detail (biggest first, the connection database always)


def _connect(conn: dict, dbname: str) -> "psycopg2.extensions.connection":
    opts = conn.get("options") or {}
    # ponytail: tls -> sslmode=require encrypts without verifying the certificate (tls_insecure changes nothing);
    # use verify-full with a CA file when certificate pinning is wanted.
    c = psycopg2.connect(host=conn["host"], port=int(conn.get("port") or 5432), dbname=dbname,
                         user=conn.get("username") or None, password=conn.get("password") or None,
                         connect_timeout=5, application_name=APP_NAME, sslmode="require" if opts.get("tls") else "prefer",
                         options="-c statement_timeout=10000 -c lock_timeout=2000 -c default_transaction_read_only=on")
    c.autocommit = True
    return c


def _all(c, sql: str, params=None) -> list[dict]:
    with c.cursor() as cur:
        cur.execute(f"{dba.TAG} {sql}", params)
        cols = [d[0] for d in cur.description]
        return [{k: float(v) if isinstance(v, Decimal) else v for k, v in zip(cols, row)} for row in cur.fetchall()]


def _try(c, sql: str, params=None, default=None):
    """Optional reads: a missing privilege, extension or column never fails the check."""
    try:
        return _all(c, sql, params)
    except psycopg2.Error:
        return default


_ACTIVITY = """
SELECT count(*) AS conns,
  count(*) FILTER (WHERE state = 'active' AND application_name <> %(me)s) AS running,
  count(*) FILTER (WHERE xact_start IS NOT NULL AND application_name <> %(me)s) AS in_tx,
  coalesce(max(extract(epoch FROM now() - xact_start)) FILTER (WHERE state <> 'idle' AND application_name <> %(me)s), 0)::float8 AS longest_tx,
  coalesce(max(extract(epoch FROM now() - state_change)) FILTER (WHERE state LIKE 'idle in transaction%%'), 0)::float8 AS idle_tx,
  count(*) FILTER (WHERE cardinality(pg_blocking_pids(pid)) > 0) AS blocked
FROM pg_stat_activity WHERE backend_type = 'client backend'"""

_DATABASES = """
SELECT d.datname, d.datallowconn AND NOT d.datistemplate AS usable, age(d.datfrozenxid)::float8 AS xid_age,
  CASE WHEN has_database_privilege(d.oid, 'CONNECT') OR pg_has_role('pg_read_all_stats', 'MEMBER')
       THEN pg_database_size(d.oid)::float8 END AS size,
  s.xact_commit::float8 AS commits, s.xact_rollback::float8 AS rollbacks, s.blks_read::float8 AS blks_read,
  s.blks_hit::float8 AS blks_hit, s.deadlocks::float8 AS deadlocks, s.temp_files::float8 AS temp_files,
  s.temp_bytes::float8 AS temp_bytes, s.tup_returned::float8 AS tup_returned, s.tup_fetched::float8 AS tup_fetched,
  s.tup_inserted::float8 AS tup_inserted, s.tup_updated::float8 AS tup_updated, s.tup_deleted::float8 AS tup_deleted,
  (extract(epoch FROM now() - greatest(coalesce(s.stats_reset, pg_postmaster_start_time()), pg_postmaster_start_time())) / 86400)::float8 AS stats_days
FROM pg_database d LEFT JOIN pg_stat_database s ON s.datid = d.oid"""
# ponytail: stats_days counts from the later of stats reset and server start, so unused indexes wait a week
# after every restart even though PostgreSQL keeps counters across clean restarts.

_TABLES = """
SELECT s.relid, s.schemaname AS schema, s.relname AS name, s.n_live_tup::float8 AS live, s.n_dead_tup::float8 AS dead,
  s.seq_scan::float8 AS seq_scan, s.seq_tup_read::float8 AS seq_tup_read, coalesce(s.idx_scan, 0)::float8 AS idx_scan,
  s.n_mod_since_analyze::float8 AS mods,
  extract(epoch FROM now() - greatest(s.last_autovacuum, s.last_vacuum))::float8 AS vacuum_age_s,
  pg_table_size(s.relid)::float8 AS data_bytes, pg_indexes_size(s.relid)::float8 AS index_bytes,
  age(c.relfrozenxid)::float8 AS xid_age, coalesce(array_to_string(c.reloptions, ','), '') AS reloptions,
  EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = s.relid AND i.indisprimary) AS has_pk,
  ARRAY(SELECT attname::text FROM pg_attribute WHERE attrelid = s.relid AND attnum > 0 AND NOT attisdropped ORDER BY attnum) AS columns
FROM pg_stat_user_tables s JOIN pg_class c ON c.oid = s.relid"""

_INDEXES = """
SELECT s.schemaname AS schema, s.relname AS table_name, s.indexrelname AS name, s.idx_scan::float8 AS scans,
  pg_relation_size(s.indexrelid)::float8 AS bytes, i.indisunique AS is_unique, i.indisprimary AS is_primary,
  i.indisvalid AS valid, i.indrelid AS relid, i.indkey::text AS indkey, i.indclass::text AS indclass,
  coalesce(pg_get_expr(i.indpred, i.indrelid), '') AS pred, coalesce(pg_get_expr(i.indexprs, i.indrelid), '') AS exprs,
  EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = i.indexrelid) AS constraint_backed,
  ARRAY(SELECT coalesce(a.attname::text, '(expression)') FROM unnest(i.indkey) WITH ORDINALITY k(n, o)
        LEFT JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.n WHERE k.o <= i.indnkeyatts ORDER BY k.o) AS columns,
  pg_get_indexdef(i.indexrelid) AS definition
FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid = s.indexrelid"""

_FKS = """
SELECT n.nspname AS schema, c.relname AS table_name, k.conname AS name, k.conrelid AS relid, k.confrelid::regclass::text AS parent,
  ARRAY(SELECT a.attname::text FROM unnest(k.conkey) WITH ORDINALITY u(n, o)
        JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.n ORDER BY u.o) AS columns
FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE k.contype = 'f' AND n.nspname NOT IN ('pg_catalog', 'information_schema')"""


def _read_db(c, db: str) -> dict:
    """Tables, indexes, foreign keys and sequences of one database (skipped parts come back empty)."""
    tag = lambda rows: [dict(r, db=db) for r in rows or []]  # noqa: E731
    return {"tables": tag(_try(c, _TABLES)), "indexes": tag(_try(c, _INDEXES)), "fks": tag(_try(c, _FKS)),
            "seqs": tag(_try(c, "SELECT schemaname AS schema, sequencename AS name, last_value::float8 AS last, "
                                "max_value::float8 AS max, increment_by FROM pg_sequences WHERE last_value IS NOT NULL")),
            "pgss": bool(_try(c, "SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'"))}


def _statements(c) -> list[dict]:
    """Top statements by total and by mean time. Column names changed in 1.8 (PostgreSQL 13)."""
    cols = {r["column_name"] for r in _try(c, "SELECT column_name FROM information_schema.columns "
                                              "WHERE table_name = 'pg_stat_statements'", default=[])}
    tot, mean, mx = ("total_exec_time", "mean_exec_time", "max_exec_time") if "total_exec_time" in cols else ("total_time", "mean_time", "max_time")
    base = (f"SELECT s.queryid, d.datname AS db, s.query, s.calls::float8 AS calls, s.{tot}::float8 AS total_ms, "
            f"s.{mx}::float8 AS max_ms, s.rows::float8 AS rows, s.shared_blks_read::float8 AS blks_read, "
            f"s.temp_blks_written::float8 AS temp_blks FROM pg_stat_statements s LEFT JOIN pg_database d ON d.oid = s.dbid ")
    seen, out = set(), []
    for order, n in ((tot, 100), (mean, 50)):
        for r in _try(c, base + f"ORDER BY s.{order} DESC LIMIT {n}", default=[]):
            key = (r["queryid"], r["db"], r["query"])
            if key not in seen:
                seen.add(key)
                out.append(r)
    return out


def collect(conn: dict) -> dict:
    home = (conn.get("options") or {}).get("database") or "postgres"
    c = _connect(conn, home)
    try:
        sent = time.time()
        head = _all(c, "SELECT current_setting('server_version_num')::int AS num, current_setting('server_version') AS version, "
                       "extract(epoch FROM clock_timestamp())::float8 AS clock, "
                       "extract(epoch FROM now() - pg_postmaster_start_time())::float8 AS uptime, pg_is_in_recovery() AS standby")[0]
        issues = minio_dba.clock_issue(head["clock"] - (sent + time.time()) / 2)
        num, standby = head["num"], head["standby"]
        settings = {r["name"]: r["setting"] for r in _all(c, "SELECT name, setting FROM pg_settings WHERE name = ANY(%s)", (list(dba.SETTINGS),))}
        act = _all(c, _ACTIVITY, {"me": APP_NAME})[0]
        dbs = _all(c, _DATABASES)
        max_conn = int(settings.get("max_connections") or 100) - int(settings.get("superuser_reserved_connections") or 3)
        total = lambda k: sum(d.get(k) or 0 for d in dbs)  # noqa: E731
        hit, read = total("blks_hit"), total("blks_read")
        metrics = {
            "uptime_s": head["uptime"], "role": "standby" if standby else "primary",
            "connections": act["conns"], "connections_used_pct": pct(act["conns"], max_conn),
            "running_queries": act["running"], "active_transactions": act["in_tx"], "blocked": act["blocked"],
            "longest_transaction_s": round(act["longest_tx"], 1), "idle_in_transaction_s": round(act["idle_tx"], 1),
            "cache_hit_pct": pct(hit, hit + read), "rollback_pct": pct(total("rollbacks"), total("commits") + total("rollbacks")),
            "databases": sum(1 for d in dbs if d["usable"]), "data_bytes": sum(d.get("size") or 0 for d in dbs if d["usable"]),
            "xid_age": max((d["xid_age"] or 0 for d in dbs), default=0),
            # cumulative counters -> per-second rates in the runner (rate_of)
            "_xact_total": total("commits") + total("rollbacks"), "_rollbacks": total("rollbacks"),
            "_deadlocks": total("deadlocks"), "_temp_files": total("temp_files"), "_temp_bytes": total("temp_bytes"),
            "_tup_returned": total("tup_returned"), "_tup_fetched": total("tup_fetched"), "_tup_inserted": total("tup_inserted"),
            "_tup_updated": total("tup_updated"), "_tup_deleted": total("tup_deleted"), "_blks_read": read,
        }
        metrics["wraparound_pct"] = round(100 * metrics["xid_age"] / dba.XID_LIMIT, 1)
        cp = (_try(c, "SELECT num_timed::float8 AS timed, num_requested::float8 AS req FROM pg_stat_checkpointer") if num >= 170000 else
              _try(c, "SELECT checkpoints_timed::float8 AS timed, checkpoints_req::float8 AS req FROM pg_stat_bgwriter")) or [{}]
        metrics.update({"_checkpoints_req": cp[0].get("req"), "_checkpoints_timed": cp[0].get("timed"),
                        "checkpoints_requested_pct": pct(cp[0].get("req"), (cp[0].get("req") or 0) + (cp[0].get("timed") or 0))})

        # Replication, slots, archiving.
        replicas = [] if standby else _try(c, "SELECT application_name, coalesce(client_addr::text, 'local') AS addr, state, sync_state, "
                                              "extract(epoch FROM replay_lag)::float8 AS lag FROM pg_stat_replication", default=[])
        if standby:
            lag = _try(c, "SELECT CASE WHEN pg_last_wal_receive_lsn() = pg_last_wal_replay_lsn() THEN 0 "
                          "ELSE extract(epoch FROM now() - pg_last_xact_replay_timestamp()) END::float8 AS lag") or [{}]
            metrics["replication_lag_s"] = lag[0].get("lag")
        else:
            metrics["replicas"] = len(replicas)
            metrics["replication_lag_s"] = max((r["lag"] or 0 for r in replicas), default=0)
            metrics["_wal_bytes"] = ((_try(c, "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0')::float8 AS wal") or [{}])[0]).get("wal")
        slots = _try(c, "SELECT slot_name, slot_type, database, active, wal_status, pg_wal_lsn_diff(CASE WHEN pg_is_in_recovery() "
                        "THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END, restart_lsn)::float8 AS retained "
                        "FROM pg_replication_slots", default=[])
        metrics["replication_slots_inactive"] = sum(1 for s in slots if not s["active"])
        metrics["slot_retained_wal_bytes"] = max((s["retained"] or 0 for s in slots), default=0)
        archiver = (_try(c, "SELECT archived_count, failed_count, last_archived_time, last_failed_time, last_failed_wal "
                            "FROM pg_stat_archiver") or [None])[0]
        issues += dba.resilience(settings, standby, replicas, slots, archiver)

        # Security: pg_hba.conf and pg_authid need superuser; skipped silently otherwise.
        roles = _try(c, "SELECT rolname, rolsuper, rolcanlogin FROM pg_roles WHERE rolname !~ '^pg_'", default=[])
        hba = _try(c, "SELECT line_number, type, database, user_name, address, auth_method FROM pg_hba_file_rules WHERE error IS NULL")
        authid = _try(c, "SELECT rolname, rolpassword IS NULL AS no_password, left(rolpassword, 3) = 'md5' AS md5 "
                         "FROM pg_authid WHERE rolcanlogin")
        sessions = {r["usename"]: r["n"] for r in _try(c, "SELECT usename, count(*) AS n FROM pg_stat_activity "
                                                          "WHERE backend_type = 'client backend' AND usename IS NOT NULL GROUP BY 1", default=[])}
        issues += dba.security(settings, roles, hba, authid, sessions)
        idle = _try(c, "SELECT pid, usename, application_name, extract(epoch FROM now() - state_change)::float8 AS age_s, "
                       "left(query, 300) AS query FROM pg_stat_activity WHERE state LIKE 'idle in transaction%%' "
                       "AND now() - state_change > %s::interval ORDER BY state_change LIMIT 20", ("5 minutes",), default=[])
        issues += dba.idle_in_transaction(idle, settings)

        # Per-database detail: tables, indexes, foreign keys, sequences.
        names = [home] + [d["datname"] for d in sorted(dbs, key=lambda d: -(d.get("size") or 0))
                          if d["usable"] and d["datname"] != home][:MAX_DBS - 1]
        detail, pgss_conn = {"tables": [], "indexes": [], "fks": [], "seqs": []}, None
        for name in names:
            try:
                dc = c if name == home else _connect(conn, name)
            except psycopg2.Error:
                continue  # no CONNECT right on this database
            part = _read_db(dc, name)
            for k in detail:
                detail[k] += part[k]
            if part["pgss"] and pgss_conn is None:
                pgss_conn = dc
            elif dc is not c:
                dc.close()
        stats_days = {d["datname"]: d.get("stats_days") or 0 for d in dbs}
        issues += dba.configuration(num, settings, pgss_conn is not None, cp[0])
        issues += dba.wraparound([d for d in dbs if d["usable"] or (d.get("xid_age") or 0) >= dba.XID_WARN], detail["tables"])
        issues += dba.table_issues(detail["tables"])
        issues += dba.index_issues(detail["indexes"], detail["fks"], stats_days)
        issues += dba.sequence_issues(detail["seqs"])
        metrics["tables"] = len(detail["tables"])
        metrics["index_bytes"] = sum(i.get("bytes") or 0 for i in detail["indexes"])

        # Query analysis: pg_stat_statements when present, plus what is running right now.
        info: dict = {"pg_stat_statements": pgss_conn is not None, "inventory": dba.inventory(detail["tables"])}
        if pgss_conn is not None:
            rows, suggestions = dba.query_rows(_statements(pgss_conn), detail["tables"], detail["indexes"])
            if pgss_conn is not c:
                pgss_conn.close()
            info["queries"] = rows[:20]
            metrics["slowest_query_ms"] = max((r["avg_ms"] for r in rows), default=None)
            issues += dba.missing_index_issues(suggestions) + dba.query_issue(rows) + dba.work_mem_issue(rows, settings)
        live = _try(c, "SELECT query, (extract(epoch FROM now() - query_start) * 1000)::float8 AS ms FROM pg_stat_activity "
                       "WHERE state = 'active' AND backend_type = 'client backend' AND pid <> pg_backend_pid() "
                       "AND application_name <> %s AND now() - query_start >= interval '1 second'", (APP_NAME,), default=[])
        info["_live_queries"] = dba.live_rows(live)
        metrics = {k: v for k, v in metrics.items() if v is not None}
        return {"version": str(head["version"]).split()[0], "metrics": metrics, "issues": issues, "info": info}
    finally:
        c.close()
