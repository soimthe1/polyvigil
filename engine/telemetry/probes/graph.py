"""Neo4j and Memgraph over Bolt (one driver). Neo4j: databases and counts; Memgraph: storage info."""
from __future__ import annotations

import time

from neo4j import GraphDatabase

from engine.telemetry.probes import graph_dba, issue, minio_dba, parse_size, pct


MAX_DATABASES = 20


def _driver(conn: dict, default_port: int = 7687):
    opts = conn.get("options") or {}
    scheme = opts.get("scheme") or "bolt"
    auth = (conn["username"], conn.get("password") or "") if conn.get("username") else None
    return GraphDatabase.driver(f"{scheme}://{conn['host']}:{conn.get('port') or default_port}", auth=auth,
                                connection_timeout=5, max_transaction_retry_time=5)


def clock_skew(session) -> float | None:
    """Server clock minus ours, in seconds (round trip halved). timestamp() is milliseconds in Neo4j and
    microseconds in Memgraph; the magnitude tells which."""
    try:
        t0 = time.time()
        value = session.run("RETURN timestamp() AS t").single()["t"]
        t1 = time.time()
    except Exception:  # noqa: BLE001 - a clock reading is never worth failing the check
        return None
    seconds = value / 1e6 if value > 1e14 else value / 1e3
    return seconds - (t0 + t1) / 2


def collect_neo4j(conn: dict) -> dict:
    driver = _driver(conn)
    try:
        driver.verify_connectivity()
        with driver.session(database="system") as s:
            comp = s.run("CALL dbms.components() YIELD name, versions, edition RETURN versions[0] AS v, edition").single()
            dbs = [dict(r) for r in s.run(
                "SHOW DATABASES YIELD name, currentStatus, requestedStatus, role, default, replicationLag "
                "RETURN name, currentStatus, requestedStatus, role, default, replicationLag")]
            running = [dict(r) for r in s.run("SHOW TRANSACTIONS YIELD currentQuery, elapsedTime "
                                              "RETURN currentQuery AS query, elapsedTime.milliseconds AS ms")]
            tx = {"n": len(running), "longest": max((r["ms"] or 0 for r in running), default=0)}
            skew = clock_skew(s)
        inventory, nodes, rels = [], 0, 0
        for d in dbs:
            row = {"name": d["name"], "status": d["currentStatus"], "role": d.get("role"),
                   "default": "yes" if d.get("default") else "", "replication_lag": d.get("replicationLag")}
            if d["name"] != "system" and d["currentStatus"] == "online" and len(inventory) < MAX_DATABASES:
                with driver.session(database=d["name"]) as s:  # count store: cheap whatever the size
                    row["graph_nodes"] = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]
                    row["relationships"] = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
                    row["labels"] = s.run("CALL db.labels() YIELD label RETURN count(label) AS c").single()["c"]
                nodes += row["graph_nodes"]
                rels += row["relationships"]
            inventory.append(row)
        home = next((d["name"] for d in dbs if d.get("default") and d["currentStatus"] == "online"), None)
        dba_issues, indexed = [], set()
        if home:
            with driver.session(database=home) as s:
                labels = {}
                for lab in [r[0] for r in s.run("CALL db.labels() YIELD label RETURN label LIMIT 50").values()]:
                    labels[lab] = s.run(f"MATCH (n:`{lab}`) RETURN count(n) AS c").single()["c"]
                dba_issues, indexed = graph_dba.neo4j_checks(s, labels)
        live = graph_dba.live_queries(running, indexed)
    finally:
        driver.close()
    issues = dba_issues + graph_dba.query_issue(live) + minio_dba.clock_issue(skew)
    offline = [d for d in dbs if d["currentStatus"] != d["requestedStatus"] or d["currentStatus"] not in ("online",)]
    for d in offline:
        if d["requestedStatus"] == "offline":
            continue  # stopped on purpose
        issues.append(issue(f"db_offline:{d['name']}", "critical", f"Database {d['name']} is {d['currentStatus']}",
                            f"قاعدة البيانات {d['name']} في حالة {d['currentStatus']}",
                            f"Requested state is {d['requestedStatus']}; queries to it fail.",
                            f"الحالة المطلوبة {d['requestedStatus']}؛ الاستعلامات عليها تفشل.",
                            "Check debug.log for the database's start-up error.",
                            "افحص debug.log لمعرفة خطأ بدء تشغيل قاعدة البيانات."))
    metrics = {"databases": len(dbs), "databases_offline": sum(1 for i in issues if i["key"].startswith("db_offline:")), "graph_nodes": nodes, "relationships": rels,
               "active_transactions": max(0, (tx["n"] or 0) - 1),  # minus this probe's own
               "longest_transaction_s": round((tx["longest"] or 0) / 1000, 1) if (tx["n"] or 0) > 1 else 0}
    return {"version": comp["v"], "metrics": metrics, "issues": issues,
            "info": {"edition": comp["edition"], "inventory": inventory, "_live_queries": live}}


def collect_memgraph(conn: dict) -> dict:
    driver = _driver(conn)
    try:
        driver.verify_connectivity()
        with driver.session() as s:
            info = {r[0]: r[1] for r in s.run("SHOW STORAGE INFO").values()}
            version = s.run("SHOW VERSION").single()[0]
            role = s.run("SHOW REPLICATION ROLE").single()[0]
            tx_rows = [dict(r) for r in s.run("SHOW TRANSACTIONS")]
            active = len(tx_rows) - 1  # minus this session's own
            skew = clock_skew(s)
            labels = [{"name": r[0] or "(no label)", "graph_nodes": r[1]} for r in s.run(
                "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS c ORDER BY c DESC LIMIT 25").values()]
            if info.get("vertex_count") is None:  # Memgraph 3.x dropped the counts from STORAGE INFO
                info["vertex_count"] = s.run("MATCH (n) RETURN count(n)").single()[0]
                info["edge_count"] = s.run("MATCH ()-[r]->() RETURN count(r)").single()[0]
            dba_issues, indexed = graph_dba.memgraph_checks(
                s, {r["name"]: r["graph_nodes"] for r in labels if r["name"] != "(no label)"},
                info.get("storage_mode") or info.get("global_storage_mode"))
            live = graph_dba.live_queries(
                [{"query": " ".join(r.get("query") or []) if isinstance(r.get("query"), list) else r.get("query"), "ms": None} for r in tx_rows], indexed)
    finally:
        driver.close()
    tracked = parse_size(info.get("memory_tracked") or info.get("memory_res"))
    limit = parse_size(info.get("allocation_limit") or info.get("memory_limit"))
    metrics = {
        "graph_nodes": info.get("vertex_count"),
        "relationships": info.get("edge_count"),
        "memory_bytes": tracked,
        "memory_used_pct": pct(tracked, limit) if limit else None,
        "disk_bytes": parse_size(info.get("disk_usage")),
        "peak_memory_bytes": parse_size(info.get("peak_memory_res")),
        "active_transactions": max(0, active),
        "role": str(role),
    }
    return {"version": str(version), "metrics": metrics, "issues": dba_issues + graph_dba.query_issue(live) + minio_dba.clock_issue(skew),
            "info": {"storage_mode": info.get("storage_mode") or info.get("global_storage_mode"), "inventory": labels,
                     "_live_queries": live}}
