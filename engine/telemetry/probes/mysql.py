"""MySQL: global status (workload, InnoDB buffer pool, locks, temp tables, scans), replication, transactions
and lock waits, per-table storage and index use, and the DBA checks in mysql_dba (security, resilience,
configuration, tables and indexes, query analysis from performance_schema statement digests).
Needs PROCESS, REPLICATION CLIENT and SELECT ON *.* (mysql.user, performance_schema, sys); every read
past the first is optional, so a missing right only removes that part of the picture."""
from __future__ import annotations

import time

import pymysql
from pymysql.cursors import DictCursor

from engine.telemetry.probes import minio_dba, mysql_dba, pct

APP_NAME = "polyvigil-monitor"   # our own sessions are left out of Query analysis
_SYS = "('mysql', 'information_schema', 'performance_schema', 'sys')"


def _connect(conn: dict):
    opts = conn.get("options") or {}
    ssl = None
    if opts.get("tls"):
        ssl = {"check_hostname": False, "verify_mode": 0} if opts.get("tls_insecure") else {"check_hostname": True}
    return pymysql.connect(host=conn["host"], port=int(conn.get("port") or 3306), user=conn.get("username") or "",
                           password=conn.get("password") or "", connect_timeout=5, read_timeout=10, write_timeout=10,
                           cursorclass=DictCursor, ssl=ssl, program_name=APP_NAME, autocommit=True)


def collect(conn: dict) -> dict:
    db = _connect(conn)   # connection failures raise: the runner reports the node down

    def rows(sql: str, *alt: str) -> list[dict] | None:
        """Optional read: the first statement that works (older versions / missing rights), else None."""
        for q in (sql, *alt):
            try:
                with db.cursor() as cur:
                    cur.execute(q)
                    return list(cur.fetchall())
            except pymysql.MySQLError:
                continue
        return None

    try:
        status = {r["Variable_name"]: r["Value"] for r in rows("SHOW GLOBAL STATUS") or []}
        var = {r["Variable_name"]: r["Value"] for r in rows("SHOW GLOBAL VARIABLES") or []}
        version = var.get("version", "")
        num = lambda d, k: float(d[k]) if str(d.get(k, "")).replace(".", "", 1).isdigit() else None  # noqa: E731
        t0 = time.time()
        now = rows("SELECT UTC_TIMESTAMP(6) AS t")
        t1 = time.time()
        issues: list[dict] = []
        if now:
            import calendar
            server = calendar.timegm(now[0]["t"].timetuple()) + now[0]["t"].microsecond / 1e6
            issues += minio_dba.clock_issue(server - (t0 + t1) / 2)

        # Replication: this server as a replica, and replicas attached to it.
        rep = (rows("SHOW REPLICA STATUS", "SHOW SLAVE STATUS") or [None])[0]
        dumps = rows("SELECT COUNT(*) AS n FROM information_schema.PROCESSLIST WHERE COMMAND LIKE 'Binlog Dump%'")
        replicas = int(dumps[0]["n"]) if dumps else 0
        lag = None
        if rep:
            lag = rep.get("Seconds_Behind_Source", rep.get("Seconds_Behind_Master"))
        trx = (rows("SELECT COUNT(*) AS n, COALESCE(MAX(TIMESTAMPDIFF(SECOND, trx_started, NOW())), 0) AS longest "
                    "FROM information_schema.INNODB_TRX") or [{}])[0]
        blocked = (rows("SELECT COUNT(*) AS n FROM performance_schema.data_lock_waits",
                        "SELECT COUNT(*) AS n FROM information_schema.INNODB_LOCK_WAITS") or [{}])[0]
        deadlocks = (rows("SELECT COUNT AS n FROM information_schema.INNODB_METRICS WHERE NAME = 'lock_deadlocks'") or [{}])[0]
        stmt = (rows("SELECT SUM(SUM_ROWS_EXAMINED) AS ex, SUM(SUM_ROWS_SENT) AS sent "
                     "FROM performance_schema.events_statements_summary_global_by_event_name") or [{}])[0]

        # Tables, indexes, columns used by the checks.
        tables = [{
            "name": f"{t['s']}.{t['t']}", "engine": t["engine"], "rows": int(t["rows_"] or 0), "data_bytes": int(t["data"] or 0),
            "index_bytes": int(t["idx"] or 0), "free_bytes": int(t["free"] or 0), "has_pk": bool(t["pk"]),
            "collation": t["coll"]}
            for t in rows("SELECT t.TABLE_SCHEMA s, t.TABLE_NAME t, t.ENGINE engine, t.TABLE_ROWS rows_, t.DATA_LENGTH data, "
                          "t.INDEX_LENGTH idx, t.DATA_FREE free, t.TABLE_COLLATION coll, "
                          "EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS c WHERE c.TABLE_SCHEMA = t.TABLE_SCHEMA "
                          "AND c.TABLE_NAME = t.TABLE_NAME AND c.CONSTRAINT_TYPE = 'PRIMARY KEY') pk "
                          f"FROM information_schema.TABLES t WHERE t.TABLE_TYPE = 'BASE TABLE' AND t.TABLE_SCHEMA NOT IN {_SYS}") or []]
        indexes: dict[str, list[dict]] = {}
        for r in rows("SELECT TABLE_SCHEMA s, TABLE_NAME t, INDEX_NAME i, NON_UNIQUE nu, INDEX_TYPE ty, COLUMN_NAME c, SUB_PART sp "
                      f"FROM information_schema.STATISTICS WHERE TABLE_SCHEMA NOT IN {_SYS} ORDER BY 1, 2, 3, SEQ_IN_INDEX") or []:
            lst = indexes.setdefault(f"{r['s']}.{r['t']}", [])
            if not lst or lst[-1]["name"] != r["i"]:
                lst.append({"name": r["i"], "cols": [], "unique": not int(r["nu"]), "type": r["ty"]})
            lst[-1]["cols"].append(f"{r['c'] or '(expr)'}({r['sp']})" if r["sp"] else (r["c"] or "(expr)"))
        unused = [(f"{r['s']}.{r['t']}", r["i"]) for r in rows(
            "SELECT OBJECT_SCHEMA s, OBJECT_NAME t, INDEX_NAME i FROM performance_schema.table_io_waits_summary_by_index_usage "
            f"WHERE INDEX_NAME IS NOT NULL AND INDEX_NAME <> 'PRIMARY' AND COUNT_STAR = 0 AND OBJECT_SCHEMA NOT IN {_SYS}") or []]
        reads = {f"{r['s']}.{r['t']}": int(r["n"] or 0) for r in rows(
            "SELECT OBJECT_SCHEMA s, OBJECT_NAME t, COUNT_READ n FROM performance_schema.table_io_waits_summary_by_table "
            f"WHERE OBJECT_SCHEMA NOT IN {_SYS}") or []}
        users = rows("SELECT * FROM mysql.user")
        if users is not None:
            users = [{"user": u["User"], "host": u["Host"], "locked": u.get("account_locked") == "Y",
                      "empty_password": not (u.get("authentication_string") or u.get("Password"))
                      and u.get("plugin") not in ("auth_socket", "unix_socket"),
                      "all_privileges": all(v == "Y" for k, v in u.items() if k.endswith("_priv") and k != "Grant_priv")}
                     for u in users]

        uptime = num(status, "Uptime")
        max_conn = num(var, "max_connections")
        bp_total, bp_free = num(status, "Innodb_buffer_pool_pages_total"), num(status, "Innodb_buffer_pool_pages_free")
        reqs, misses = num(status, "Innodb_buffer_pool_read_requests"), num(status, "Innodb_buffer_pool_reads")
        tmp, tmp_disk = num(status, "Created_tmp_tables"), num(status, "Created_tmp_disk_tables")
        data_bytes = sum(t["data_bytes"] for t in tables)
        index_bytes = sum(t["index_bytes"] for t in tables)
        metrics = {
            "uptime_s": uptime,
            "connections": num(status, "Threads_connected"),
            "connections_used_pct": pct(num(status, "Threads_connected"), max_conn),
            "max_used_connections_pct": pct(num(status, "Max_used_connections"), max_conn),
            "running_queries": num(status, "Threads_running"),
            "active_transactions": trx.get("n"),
            "longest_transaction_s": trx.get("longest"),
            "blocked": blocked.get("n"),
            "replication_lag_s": float(lag) if lag is not None else None,
            "replicas": replicas,
            "role": "replica" if rep else "source" if replicas else "standalone",
            # ponytail: hit % and temp-disk % are since start-up, not per interval; rates come from the "_" counters
            "cache_hit_pct": round(100 * (1 - misses / reqs), 2) if reqs and misses is not None else None,
            "buffer_pool_used_pct": pct(bp_total - bp_free, bp_total) if bp_total and bp_free is not None else None,
            "row_lock_time_avg_ms": num(status, "Innodb_row_lock_time_avg"),
            "tmp_disk_tables_pct": pct(tmp_disk, tmp) if tmp else None,
            "open_files_pct": pct(num(status, "Open_files"), num(var, "open_files_limit")),
            "databases": len({t["name"].split(".", 1)[0] for t in tables}),
            "tables": len(tables),
            "data_bytes": data_bytes,
            "index_bytes": index_bytes,
            # cumulative counters -> per-second rates in the runner (rate_of)
            "_questions": num(status, "Questions"), "_slow_queries": num(status, "Slow_queries"),
            "_aborted_connects": num(status, "Aborted_connects"), "_row_lock_waits": num(status, "Innodb_row_lock_waits"),
            "_deadlocks": deadlocks.get("n"), "_select_full_join": num(status, "Select_full_join"),
            "_select_scan": num(status, "Select_scan"), "_tmp_disk_tables": tmp_disk,
            "_selects": num(status, "Com_select"), "_inserts": num(status, "Com_insert"),
            "_updates": num(status, "Com_update"), "_deletes": num(status, "Com_delete"),
            "_rows_examined": float(stmt["ex"]) if stmt.get("ex") is not None else None,
            "_rows_sent": float(stmt["sent"]) if stmt.get("sent") is not None else None,
            "_pages_read": misses,
            "_net_in": num(status, "Bytes_received"), "_net_out": num(status, "Bytes_sent"),
        }

        issues += mysql_dba.security(users, var)
        issues += mysql_dba.resilience(var, rep, replicas)
        issues += mysql_dba.configuration(version, var, status, data_bytes + index_bytes, tables)
        issues += mysql_dba.table_issues(tables, indexes, unused, uptime)

        # Query analysis: statement digests seen in the last hour (totals since each digest was first seen).
        digests = rows("SELECT * FROM performance_schema.events_statements_summary_by_digest "
                       "WHERE LAST_SEEN >= NOW() - INTERVAL 1 HOUR ORDER BY SUM_TIMER_WAIT DESC LIMIT 80")
        info: dict = {"binlog": "on" if str(var.get("log_bin", "")).upper() in ("ON", "1") else "off",
                      "gtid_mode": var.get("gtid_mode"), "read_only": var.get("read_only"), "server_id": var.get("server_id"),
                      "tls": "on" if var.get("ssl_cert") else "off", "performance_schema": var.get("performance_schema")}
        if digests:
            qrows = mysql_dba.digest_rows(digests)
            wanted = {t for r in qrows if r.get("_index") for t in [r["_index"][0] if "." in r["_index"][0]
                                                                     else f"{r.get('schema')}.{r['_index'][0]}"]}
            columns: dict[str, dict[str, str]] = {}
            for name in wanted:
                s, t = name.split(".", 1)
                with db.cursor() as cur:   # parameterised: names come from statement text
                    try:
                        cur.execute("SELECT COLUMN_NAME c FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s", (s, t))
                        columns[name] = {r["c"].lower(): r["c"] for r in cur.fetchall()}
                    except pymysql.MySQLError:
                        pass
            issues += mysql_dba.missing_index_issues(qrows, columns, indexes, {t["name"]: t["rows"] for t in tables})
            issues += mysql_dba.query_issue(qrows)
            info["queries"] = qrows[:20]
            slow = [r["max_ms"] for r in qrows if r["max_ms"]]
            metrics["slowest_query_ms"] = max(slow) if slow else None
        live = rows("SELECT p.INFO, p.TIME FROM information_schema.PROCESSLIST p WHERE p.COMMAND = 'Query' AND p.TIME >= 1 "
                    "AND p.ID <> CONNECTION_ID() AND NOT EXISTS (SELECT 1 FROM performance_schema.session_connect_attrs a "
                    f"WHERE a.PROCESSLIST_ID = p.ID AND a.ATTR_NAME = 'program_name' AND a.ATTR_VALUE = '{APP_NAME}') "
                    "ORDER BY p.TIME DESC LIMIT 20",
                    "SELECT INFO, TIME FROM information_schema.PROCESSLIST WHERE COMMAND = 'Query' AND TIME >= 1 "
                    "AND ID <> CONNECTION_ID() ORDER BY TIME DESC LIMIT 20")
        if live is not None:   # an empty sample still lets the runner age out old shapes
            info["_live_queries"] = mysql_dba.live_rows(live)
        tables.sort(key=lambda t: -(t["data_bytes"] + t["index_bytes"]))
        info["inventory"] = [{"name": t["name"], "engine": t["engine"], "rows": t["rows"], "data_bytes": t["data_bytes"],
                              "index_bytes": t["index_bytes"], "free_bytes": t["free_bytes"],
                              "has_pk": "yes" if t["has_pk"] else "no", "_rows_read": reads.get(t["name"])}
                             for t in tables[:mysql_dba.MAX_TABLES]]
        metrics = {k: v for k, v in metrics.items() if v is not None}
        return {"version": version, "metrics": metrics, "issues": issues, "info": info}
    finally:
        db.close()
