"""MongoDB: serverStatus (workload, cache, tickets, query efficiency), replica set and oplog window, disk,
per-collection storage and index use, and the DBA checks in mongodb_dba (security, resilience,
configuration, indexes, query analysis from the profiler). Needs clusterMonitor; read on the user
databases adds collection detail and the profiler log."""
from __future__ import annotations

from pymongo import MongoClient
from pymongo.errors import OperationFailure, PyMongoError

from engine.telemetry.probes import issue, minio_dba, mongodb_dba, pct

_OPS = ("insert", "query", "update", "delete", "getmore", "command")
APP_NAME = "polyvigil-monitor"   # our own operations are left out of Query analysis


def _get(d: dict, *path, default=None):
    for p in path:
        if not isinstance(d, dict):
            return default
        d = d.get(p)
    return d if d is not None else default


def _tickets(status: dict, kind: str) -> int | None:
    """Available storage-engine tickets: wiredTiger.concurrentTransactions (<= 6.x) or queues.execution (7.0+)."""
    return _get(status, "queues", "execution", kind, "available") or _get(status, "wiredTiger", "concurrentTransactions", kind, "available")


def _try(fn, default=None):
    try:
        return fn()
    except (OperationFailure, PyMongoError):
        return default


def collect(conn: dict) -> dict:
    opts = conn.get("options") or {}
    client = MongoClient(
        host=conn["host"], port=int(conn.get("port") or 27017),
        username=conn.get("username") or None, password=conn.get("password") or None,
        authSource=opts.get("auth_source") or "admin",
        tls=bool(opts.get("tls")),
        **({"tlsAllowInvalidCertificates": True} if opts.get("tls") and opts.get("tls_insecure") else {}),
        directConnection=True, appname=APP_NAME,
        serverSelectionTimeoutMS=5000, connectTimeoutMS=5000, socketTimeoutMS=15000,
    )
    try:
        status = client.admin.command("serverStatus")
        version = status.get("version", "")
        conns = status.get("connections", {})
        current, available = conns.get("current", 0), conns.get("available", 0)
        cache = _get(status, "wiredTiger", "cache", default={})
        queue = _get(status, "globalLock", "currentQueue", default={})
        qe, doc_m, op_m, cur = (_get(status, "metrics", k, default={}) for k in ("queryExecutor", "document", "operation", "cursor"))
        dbs = client.admin.command("listDatabases")
        db_names = [d["name"] for d in dbs.get("databases", [])]
        fs = _try(lambda: client[next((n for n in db_names if n not in ("admin", "local", "config")), "admin")].command("dbStats"), {})
        opc = status.get("opcounters", {})
        metrics = {
            "uptime_s": status.get("uptime"),
            "connections": current,
            "connections_used_pct": pct(current, current + available),
            "active_clients": (_get(status, "globalLock", "activeClients", "total") or 0),
            "resident_mb": _get(status, "mem", "resident"),
            "cache_used_pct": pct(cache.get("bytes currently in the cache"), cache.get("maximum bytes configured")),
            "cache_dirty_pct": pct(cache.get("tracked dirty bytes in the cache"), cache.get("maximum bytes configured")),
            "read_tickets": _tickets(status, "read"),
            "write_tickets": _tickets(status, "write"),
            "queued_ops": (queue.get("readers", 0) or 0) + (queue.get("writers", 0) or 0),
            "open_cursors": _get(cur, "open", "total"),
            "disk_free_pct": pct((fs.get("fsTotalSize") or 0) - (fs.get("fsUsedSize") or 0), fs.get("fsTotalSize")) if fs.get("fsTotalSize") else None,
            "databases": len(db_names),
            "data_bytes": dbs.get("totalSize"),
            # cumulative counters -> per-second rates in the runner (rate_of)
            "_ops_total": sum(opc.get(k, 0) for k in _OPS),
            "_inserts": opc.get("insert"), "_queries": opc.get("query"), "_updates": opc.get("update"), "_deletes": opc.get("delete"),
            "_collection_scans": _get(qe, "collectionScans", "total"),
            "_scanned_objects": qe.get("scannedObjects"), "_returned": doc_m.get("returned"),
            "_scan_and_order": op_m.get("scanAndOrder"), "_write_conflicts": op_m.get("writeConflicts"),
            "_cursors_timed_out": cur.get("timedOut"), "_pages_read": cache.get("pages read into cache"),
            "_net_in": _get(status, "network", "bytesIn"), "_net_out": _get(status, "network", "bytesOut"),
            "_page_faults": _get(status, "extra_info", "page_faults"),
        }
        issues: list[dict] = []
        local = status.get("localTime")   # the server's own clock, to catch drift like the HTTP engines do
        if local is not None:
            import datetime as _dt
            issues += minio_dba.clock_issue((local.replace(tzinfo=None) - _dt.datetime.utcnow()).total_seconds())

        # Replica set, oplog window, write concern.
        rs = _try(lambda: client.admin.command("replSetGetStatus"))
        oplog_h = None
        if rs:
            members = rs.get("members", [])
            primary = next((m for m in members if m.get("stateStr") == "PRIMARY"), None)
            metrics["replica_members"] = len(members)
            lags = []
            for m in members:
                if not m.get("health"):
                    name = m.get("name", "?")
                    issues.append(issue(
                        f"member_down:{name}", "critical", f"Replica set member {name} is unreachable",
                        f"عضو مجموعة النسخ {name} غير متاح",
                        f"State: {m.get('stateStr')}. The replica set has less redundancy until it returns.",
                        f"الحالة: {m.get('stateStr')}. تقل الحماية من الأعطال حتى يعود العضو.",
                        "Check the member's host, disk and mongod log; it resyncs by itself once reachable.",
                        "افحص الخادم والقرص وسجل mongod لهذا العضو؛ سيتزامن تلقائيًا عند عودته.", area="availability"))
                elif primary and m.get("stateStr") == "SECONDARY":
                    lags.append((primary["optimeDate"] - m["optimeDate"]).total_seconds())
            if primary is None:
                issues.append(issue("no_primary", "critical", "Replica set has no primary", "لا يوجد عضو أساسي في مجموعة النسخ",
                                    "Writes are refused until an election succeeds.", "تُرفض عمليات الكتابة حتى تنجح عملية الانتخاب.",
                                    "Check that a majority of members can see each other.", "تأكد من أن أغلبية الأعضاء يرون بعضهم عبر الشبكة.",
                                    fix="rs.status()  // members' stateStr, health and lastHeartbeatMessage", area="availability"))
            metrics["replication_lag_s"] = max(lags) if lags else 0
            oplog = client.local["oplog.rs"]
            first = _try(lambda: next(oplog.find({}, {"ts": 1}).sort("$natural", 1).limit(1), None))
            last = _try(lambda: next(oplog.find({}, {"ts": 1}).sort("$natural", -1).limit(1), None))
            oplog_h = mongodb_dba.oplog_window_hours(first and first["ts"].as_datetime(), last and last["ts"].as_datetime())
            metrics["oplog_window_s"] = oplog_h * 3600 if oplog_h is not None else None
        default_wc = _try(lambda: client.admin.command("getDefaultRWConcern"))
        issues += mongodb_dba.resilience(rs, oplog_h, default_wc)

        # Security and configuration.
        parsed = (_try(lambda: client.admin.command("getCmdLineOpts"), {}) or {}).get("parsed") or {}
        users = (_try(lambda: client.admin.command("usersInfo"), {}) or {}).get("users")
        issues += mongodb_dba.security(parsed, users)
        fcv = _get(_try(lambda: client.admin.command({"getParameter": 1, "featureCompatibilityVersion": 1}), {}) or {},
                   "featureCompatibilityVersion", "version")

        # Collections, indexes, query analysis.
        collections = mongodb_dba.read_collections(client, db_names)
        profile, levels = mongodb_dba.read_profile(client, db_names)
        issues += mongodb_dba.configuration(version, fcv, levels)
        issues += mongodb_dba.index_issues(collections, metrics["uptime_s"])
        profile = [d for d in profile if d.get("appName") != APP_NAME]
        info: dict = {"process": status.get("process"), "host": status.get("host"), "profiler": any(levels.values())}
        by_ns = {c["name"]: c for c in collections}
        if any(levels.values()):
            rows, suggestions = mongodb_dba.profile_rows(profile)
            info["queries"] = rows[:20]
            issues += mongodb_dba.missing_index_issues(suggestions, by_ns)
            issues += mongodb_dba.query_issue(rows)
        else:  # no profiler: sample what is running now; the runner merges samples over 24 h
            ops = (_try(lambda: client.admin.command({"currentOp": 1, "active": True}), {}) or {}).get("inprog") or []
            info["_live_queries"] = mongodb_dba.live_rows([o for o in ops if o.get("appName") != APP_NAME])
        metrics["collections"] = len(collections)
        metrics["index_bytes"] = sum(c.get("index_bytes") or 0 for c in collections) or None
        info["inventory"] = [{k: v for k, v in c.items() if k != "indexes"} for c in collections]
        metrics = {k: v for k, v in metrics.items() if v is not None}
        return {"version": version, "metrics": metrics, "issues": issues, "info": info}
    finally:
        client.close()
