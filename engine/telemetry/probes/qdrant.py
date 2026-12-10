"""Qdrant over HTTP: version, collections and their status, cluster state. API key optional."""
from __future__ import annotations

import datetime as dt

from engine.telemetry.probes import clock_skew_issues, http_base, http_get, issue, qdrant_dba

MAX_COLLECTIONS = 50


def _metrics_text(base: str, conn: dict, headers: dict) -> str:
    try:
        return http_get(f"{base}/metrics", conn, headers=headers).text
    except Exception:  # noqa: BLE001 - absent on old versions
        return ""


def _server_metrics(text: str) -> dict:
    """Memory, request latency and failed requests from /metrics."""
    import re
    if not text:
        return {}
    def first(name):
        m = re.search(rf"^{name}(?:\{{.*\}})?\s+([\d.eE+-]+)", text, re.M)
        return float(m.group(1)) if m else None
    def total(name, label=""):
        vals = [float(m.group(2)) for m in re.finditer(rf"^{name}(\{{.*\}})?\s+([\d.eE+-]+)", text, re.M)
                if label in (m.group(1) or "")]
        return sum(vals) if vals else None
    out = {"memory_bytes": first("memory_resident_bytes"), "_requests": total("rest_responses_total"),
           "_failed_requests": total("rest_responses_fail_total")}
    # Average search time: the search endpoints' duration sum over their count.
    s_sum = total("rest_responses_duration_seconds_sum", "search")
    s_cnt = total("rest_responses_duration_seconds_count", "search")
    if s_sum is not None and s_cnt:
        out["search_avg_ms"] = round(1000 * s_sum / s_cnt, 2)
    return {k: v for k, v in out.items() if v is not None}


def _indexable(info: dict) -> bool:
    """True when a collection holds more vector data than its indexing_threshold (in kB)."""
    cfg = info.get("config") or {}
    threshold_kb = (cfg.get("optimizer_config") or {}).get("indexing_threshold") or 10000
    vectors = (cfg.get("params") or {}).get("vectors") or {}
    if "size" in vectors:
        dims = vectors.get("size") or 0
    else:  # named vectors: {"name": {"size": n}, ...}
        dims = sum((v or {}).get("size") or 0 for v in vectors.values() if isinstance(v, dict))
    kb = (info.get("points_count") or 0) * dims * 4 / 1024
    return kb >= threshold_kb


def collect(conn: dict) -> dict:
    base = http_base(conn, 6333)
    headers = {"api-key": conn["password"]} if conn.get("password") else {}
    root_resp = http_get(f"{base}/", conn, headers=headers)
    root = root_resp.json()
    names = [c["name"] for c in http_get(f"{base}/collections", conn, headers=headers).json()["result"]["collections"]]
    points = vectors = segments = 0
    big_points = big_indexed = small = 0  # "big" = large enough that Qdrant builds an index
    issues, statuses, inventory, infos = [], {}, [], {}
    for name in names[:MAX_COLLECTIONS]:
        info = http_get(f"{base}/collections/{name}", conn, headers=headers).json()["result"]
        infos[name] = info
        status = info.get("status", "unknown")
        statuses[name] = status
        points += info.get("points_count") or 0
        vectors += info.get("indexed_vectors_count") or 0
        segments += info.get("segments_count") or 0
        big = _indexable(info)
        if big:
            big_points += info.get("points_count") or 0
            big_indexed += info.get("indexed_vectors_count") or 0
        else:
            small += 1
        params = (info.get("config") or {}).get("params") or {}
        vec = params.get("vectors") or {}
        pts = info.get("points_count") or 0
        inventory.append({
            "name": name, "status": status, "points": pts,
            "indexed_pct": round(min(100.0, 100.0 * (info.get("indexed_vectors_count") or 0) / pts), 1) if big and pts else None,
            "search": "index" if big else "full scan",
            "dims": vec.get("size") if "size" in vec else sum((v or {}).get("size") or 0 for v in vec.values() if isinstance(v, dict)),
            "segments": info.get("segments_count"),
            "payload_indexes": len(info.get("payload_schema") or {}),
        })
        optimizer = info.get("optimizer_status")
        if status == "red" or (isinstance(optimizer, dict) and optimizer.get("error")):
            issues.append(issue(f"collection_red:{name}", "critical", f"Collection {name} is failing",
                                f"المجموعة {name} في حالة عطل",
                                f"Status {status}; optimizer: {optimizer}. Searches on it may fail or return partial results.",
                                f"الحالة {status}؛ المُحسِّن: {optimizer}. قد يفشل البحث فيها أو يعيد نتائج ناقصة.",
                                "Check the Qdrant log for this collection; free disk space; restore from snapshot if needed.",
                                "افحص سجل Qdrant لهذه المجموعة والمساحة الحرة؛ استعد من لقطة إن لزم."))
        elif status == "yellow":
            issues.append(issue(f"collection_yellow:{name}", "warning", f"Collection {name} is still optimizing",
                                f"المجموعة {name} قيد التحسين",
                                "Search works but may be slower until indexing finishes.",
                                "البحث يعمل لكنه قد يكون أبطأ حتى ينتهي الفهرسة.",
                                "Normal after large uploads; if it stays yellow for hours, check CPU and the optimizer settings.",
                                "طبيعي بعد رفع كميات كبيرة؛ إن استمر لساعات فافحص المعالج وإعدادات المُحسِّن."))
    try:
        cluster = http_get(f"{base}/cluster", conn, headers=headers).json()["result"]
        peers = len(cluster.get("peers", {})) if cluster.get("status") == "enabled" else 1
    except Exception:  # noqa: BLE001 - cluster endpoint missing on old versions
        peers = None
    text = _metrics_text(base, conn, headers)
    queries, query_issues = qdrant_dba.endpoints(text)
    if not headers:
        issues += qdrant_dba.security(base, conn)
    issues += qdrant_dba.snapshots(base, conn, headers, infos, dt.datetime.utcnow())
    issues += qdrant_dba.sizing(base, infos, peers) + query_issues + clock_skew_issues(root_resp.headers.get("Date"))
    metrics = {**_server_metrics(text),
        "collections": len(names),
        "points": points,
        "indexed_vectors": vectors,
        # Only collections past their indexing threshold: below it Qdrant searches in full by design.
        "indexed_pct": round(min(100.0, 100.0 * big_indexed / big_points), 1) if big_points else None,
        "small_collections": small,
        "segments": segments,
        "peers": peers,
        "collections_not_green": sum(1 for s in statuses.values() if s != "green"),
    }
    return {"version": root.get("version", ""), "metrics": metrics, "issues": issues,
            "info": {"inventory": sorted(inventory, key=lambda r: -r["points"]), "queries": queries}}
