"""Redis / Valkey: INFO (all sections), slow log, configuration, ACL users, and a sample of keys for the
key-pattern inventory; DBA checks in redis_dba. Any user allowed to run INFO gets the basics; CONFIG GET,
ACL LIST, SLOWLOG and MEMORY USAGE add the deeper checks when permitted."""
from __future__ import annotations

import time

import redis as redis_lib

from engine.telemetry.probes import issue, minio_dba, pct, redis_dba

CLIENT_NAME = "polyvigil-monitor"
_CONFIG_KEYS = ("maxmemory-policy", "save", "appendonly", "appendfsync", "protected-mode", "bind", "maxclients")


def _try(fn, default=None):
    try:
        return fn()
    except redis_lib.RedisError:
        return default


def collect(conn: dict) -> dict:
    opts = conn.get("options") or {}
    client = redis_lib.Redis(
        host=conn["host"], port=int(conn.get("port") or 6379),
        username=conn.get("username") or None, password=conn.get("password") or None,
        db=int(opts.get("db") or 0), ssl=bool(opts.get("tls")),
        ssl_cert_reqs=None if opts.get("tls_insecure") else "required",
        socket_timeout=8, socket_connect_timeout=5, client_name=CLIENT_NAME,
    )
    try:
        info = client.info("everything")
        config = {}
        for key in _CONFIG_KEYS:  # one by one: a renamed/blocked CONFIG must not lose the rest
            config.update(_try(lambda k=key: client.config_get(k), {}) or {})
        acl = _try(lambda: [r.decode() if isinstance(r, bytes) else r for r in client.acl_list()])
        slow = _try(lambda: client.slowlog_get(128), []) or []
        dbsize = _try(client.dbsize, 0) or 0
        rows = redis_dba.slowlog_rows([e for e in slow if (e.get("client_name") or b"") not in (CLIENT_NAME, CLIENT_NAME.encode())])
        slow_keys = [k for r in rows for k in r["keys"]]
        samples, big = _try(lambda: redis_dba.read_samples(client, slow_keys), ([], [])) or ([], [])
    finally:
        client.close()

    used, maxmem = info.get("used_memory", 0), info.get("maxmemory", 0)
    hits, misses = info.get("keyspace_hits", 0), info.get("keyspace_misses", 0)
    spaces = [v for k, v in info.items() if k.startswith("db") and isinstance(v, dict)]
    keys, expiring = sum(v.get("keys", 0) for v in spaces), sum(v.get("expires", 0) for v in spaces)
    ttl_share = pct(expiring, keys)
    server_now = (info.get("server_time_usec") or 0) / 1e6 or time.time()   # Redis's clock, not ours (they drift)
    lags = [v.get("lag") for k, v in info.items() if k.startswith("slave") and isinstance(v, dict) and v.get("lag") is not None]
    maxclients = int(config.get("maxclients") or 0)
    metrics = {
        "uptime_s": info.get("uptime_in_seconds"),
        "connections": info.get("connected_clients"),
        "connections_used_pct": pct(info.get("connected_clients"), maxclients) if maxclients else None,
        "blocked_clients": info.get("blocked_clients"),
        "memory_bytes": used,
        "peak_memory_bytes": info.get("used_memory_peak"),
        "memory_used_pct": pct(used, maxmem) if maxmem else pct(used, info.get("total_system_memory")),
        # Meaningless on small datasets (a 1 MB instance reports 5-10x): only from 100 MB of data.
        "fragmentation_ratio": info.get("mem_fragmentation_ratio") if used >= 100 * 1024 * 1024 else None,
        "ops_per_sec": info.get("instantaneous_ops_per_sec"),
        "hit_ratio_pct": pct(hits, hits + misses),
        "keys": keys,
        "keys_with_ttl_pct": ttl_share,
        "last_save_age_s": max(0, round(server_now - info["rdb_last_save_time"])) if info.get("rdb_last_save_time") else None,
        "changes_since_save": info.get("rdb_changes_since_last_save"),
        "fork_ms": round((info.get("latest_fork_usec") or 0) / 1000, 1),
        "replica_lag_s": max(lags) if lags else None,
        "_evicted_total": info.get("evicted_keys", 0),
        "_expired_total": info.get("expired_keys", 0),
        "_rejected_total": info.get("rejected_connections", 0),
        "_errors_total": info.get("total_error_replies"),
        "_net_in": info.get("total_net_input_bytes"), "_net_out": info.get("total_net_output_bytes"),
        "role": info.get("role"),
        "replicas": info.get("connected_slaves", 0),
    }
    metrics = {k: v for k, v in metrics.items() if v is not None}

    issues = []
    if info.get("role") == "slave" and info.get("master_link_status") != "up":
        issues.append(issue("replica_link_down", "critical", "Replica lost its link to the primary",
                            "فقدت النسخة الثانوية اتصالها بالخادم الأساسي",
                            f"master_link_status = {info.get('master_link_status')}; data on this replica is getting old.",
                            f"حالة الاتصال = {info.get('master_link_status')}؛ البيانات في هذه النسخة تتقادم.",
                            "Check network and primary availability, then the replica log.",
                            "افحص الشبكة وتوافر الخادم الأساسي ثم سجل النسخة.",
                            fix="redis-cli INFO replication", area="availability"))
    if info.get("rdb_last_bgsave_status") not in (None, "ok"):
        issues.append(issue("rdb_save_failed", "warning", "Last snapshot (RDB) save failed", "فشل آخر حفظ للقطة (RDB)",
                            "A restart would lose writes since the last good snapshot.", "إعادة التشغيل ستفقد الكتابات منذ آخر لقطة ناجحة.",
                            "Check free disk space and permissions on the Redis data directory.",
                            "تحقق من المساحة الحرة وصلاحيات مجلد بيانات Redis.",
                            fix="redis-cli CONFIG GET dir\nredis-cli BGSAVE\nredis-cli INFO persistence", area="resilience"))
    if info.get("aof_enabled") and info.get("aof_last_write_status") not in (None, "ok"):
        issues.append(issue("aof_write_failed", "critical", "Append-only file writes are failing", "فشل الكتابة في ملف AOF",
                            "Durability is broken until AOF writes succeed again.", "الاستدامة معطلة حتى تنجح الكتابة في ملف AOF مجددًا.",
                            "Check disk space and I/O errors on the data volume.", "تحقق من المساحة وأخطاء الإدخال/الإخراج على قرص البيانات.",
                            area="resilience"))
    issues += redis_dba.security(acl, config, info, bool(conn.get("password")))
    issues += redis_dba.resilience(info, config, ttl_share, server_now)
    if info.get("server_time_usec"):
        issues += minio_dba.clock_issue(server_now - time.time())
    issues += redis_dba.memory_config(info, config, ttl_share)
    patterns = redis_dba.pattern_rows(samples, dbsize, used)
    seen = {r["name"] for r in patterns}
    for b in big:  # big single keys the slow log named rarely land in a sample: list them by name
        if b["key"] not in seen and redis_dba.pattern(b["key"]) not in seen:
            patterns.append({"name": b["key"], "type": b["type"], "keys": 1, "size_bytes": b.get("bytes"),
                             "memory_pct": round(100 * (b.get("bytes") or 0) / used, 1) if used else None,
                             "with_ttl_pct": None, "biggest_key": b["key"], "biggest_bytes": b.get("bytes")})
    patterns.sort(key=lambda r: -(r.get("size_bytes") or 0))
    issues += redis_dba.key_issues(patterns, big)
    stats = redis_dba.commandstat_rows(info)
    issues += redis_dba.query_issues(rows, stats)
    queries = rows[:15] + [s for s in stats if s["advice"] or s["avg_ms"] >= 1][:10]
    return {"version": info.get("redis_version") or info.get("valkey_version", ""), "metrics": metrics, "issues": issues,
            "info": {"mode": info.get("redis_mode"), "role": info.get("role"), "policy": config.get("maxmemory-policy"),
                     "inventory": patterns, "queries": queries, "big_keys": big}}
