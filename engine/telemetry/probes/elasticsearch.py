"""Elasticsearch / OpenSearch over HTTP: cluster health and stats, node stats (JVM, GC, disk, thread
pools, search and indexing totals), indices and shards, snapshots and lifecycle, mappings, and searches
sampled while running; DBA checks in elasticsearch_dba. Needs the monitor privilege (plus
view_index_metadata for mappings/ILM and read on snapshots for the backup checks)."""
from __future__ import annotations

import datetime as dt
import time

import requests

from engine.telemetry.probes import clock_skew_issues, elasticsearch_dba as dba, http_base, http_get, issue, pct

MAX_MAPPINGS = 60


def _sum(nodes: dict, *path) -> float:
    total = 0.0
    for n in nodes.values():
        v = n
        for p in path:
            v = (v or {}).get(p) if isinstance(v, dict) else None
        total += float(v or 0)
    return total


def collect(conn: dict) -> dict:
    base = http_base(conn, 9200)
    auth = (conn["username"], conn.get("password") or "") if conn.get("username") else None

    def get(path: str, default=None):
        """Optional reads: a missing right or an OpenSearch-only/Elastic-only API must not fail the check."""
        try:
            return http_get(f"{base}{path}", conn, auth=auth).json()
        except Exception:  # noqa: BLE001
            return default

    root_resp = http_get(f"{base}/", conn, auth=auth)
    root = root_resp.json()
    version = root.get("version", {}).get("number", "")
    distribution = root.get("version", {}).get("distribution", "elasticsearch")
    flavor = dba.OS if distribution == "opensearch" else "elasticsearch"
    health = http_get(f"{base}/_cluster/health", conn, auth=auth).json()
    cluster = http_get(f"{base}/_cluster/stats", conn, auth=auth).json()
    nstats = (get("/_nodes/stats/jvm,fs,os,thread_pool,indices,process", {}) or {}).get("nodes", {})
    ninfo = get("/_nodes/jvm,process", {}) or {}
    indices = get("/_cat/indices?format=json&bytes=b&h=index,health,status,pri,rep,docs.count,store.size,pri.store.size", []) or []
    shard_rows = get("/_cat/shards?format=json&bytes=b&h=index,shard,prirep,state,store", []) or []
    index_stats = get("/_stats/search?level=indices&filter_path=indices.*.total.search", {}) or {}
    settings = get("/_settings?filter_path=*.settings.index.blocks,*.settings.index.mapping", {}) or {}
    repos = get("/_snapshot")
    if flavor == dba.OS:  # ISM and Snapshot Management plugins instead of ILM / SLM
        ism = get("/_plugins/_ism/explain/*")
        managed = None if ism is None else {
            n: bool(v.get("index.plugins.index_state_management.policy_id") or v.get("index.opendistro.index_state_management.policy_id")
                    or v.get("policy_id"))
            for n, v in ism.items() if isinstance(v, dict)}
        sm = get("/_plugins/_sm/policies")
        policies = None if sm is None else {p.get("_id") or p.get("sm_policy", {}).get("name") or str(i): p
                                            for i, p in enumerate(sm.get("policies") or [])}
    else:
        ilm = get("/*/_ilm/explain?filter_path=indices.*.managed")
        managed = None if ilm is None else {n: bool(v.get("managed")) for n, v in (ilm.get("indices") or {}).items()}
        policies = get("/_slm/policy")
    tasks = []
    for i in range(3):  # three quick samples: long-running searches are the ones most likely to be caught
        tasks += dba.live_rows(get("/_tasks?actions=*search*&detailed", {}) or {})
        if i < 2:
            time.sleep(0.2)
    try:  # can anyone read without signing in?
        open_access = requests.get(f"{base}/_cluster/health", timeout=5,
                                   verify=not (conn.get("options") or {}).get("tls_insecure")).status_code == 200
    except requests.RequestException:
        open_access = False

    heap, disk_free, cpu, fds = [], [], [], []
    for node in nstats.values():
        heap.append(node.get("jvm", {}).get("mem", {}).get("heap_used_percent", 0))
        total = node.get("fs", {}).get("total", {})
        free = pct(total.get("available_in_bytes"), total.get("total_in_bytes"))
        if free is not None:
            disk_free.append(free)
        cpu.append(node.get("os", {}).get("cpu", {}).get("percent", 0))
        proc = node.get("process", {})
        if proc.get("max_file_descriptors"):
            fds.append(pct(proc.get("open_file_descriptors"), proc.get("max_file_descriptors")))
    q_total = _sum(nstats, "indices", "search", "query_total")
    hits, misses = _sum(nstats, "indices", "query_cache", "hit_count"), _sum(nstats, "indices", "query_cache", "miss_count")
    data_nodes = health.get("number_of_data_nodes") or 1
    status = health.get("status", "unknown")
    metrics = {
        "cluster_status": status,
        "nodes": health.get("number_of_nodes"),
        "unassigned_shards": health.get("unassigned_shards"),
        "active_shards_pct": health.get("active_shards_percent_as_number"),
        "pending_tasks": health.get("number_of_pending_tasks"),
        "heap_used_pct": max(heap) if heap else None,
        "disk_free_pct": min(disk_free) if disk_free else None,
        "cpu_pct": max(cpu) if cpu else None,
        "open_files_pct": max(fds) if fds else None,
        "docs": cluster.get("indices", {}).get("docs", {}).get("count"),
        "data_bytes": cluster.get("indices", {}).get("store", {}).get("size_in_bytes"),
        "indices": cluster.get("indices", {}).get("count"),
        "shards": health.get("active_shards"),
        "shards_per_node": round((health.get("active_shards") or 0) / data_nodes),
        "segments": cluster.get("indices", {}).get("segments", {}).get("count"),
        "fielddata_bytes": _sum(nstats, "indices", "fielddata", "memory_size_in_bytes"),
        "query_cache_hit_pct": pct(hits, hits + misses),
        "search_avg_ms": round(_sum(nstats, "indices", "search", "query_time_in_millis") / q_total, 1) if q_total else None,
        "_query_total": q_total,
        "_index_total": _sum(nstats, "indices", "indexing", "index_total"),
        "_search_rejected": _sum(nstats, "thread_pool", "search", "rejected"),
        "_write_rejected": _sum(nstats, "thread_pool", "write", "rejected"),
        "_gc_old_ms": _sum(nstats, "jvm", "gc", "collectors", "old", "collection_time_in_millis"),
    }
    metrics = {k: v for k, v in metrics.items() if v is not None}

    issues = []
    if status == "red":
        issues.append(issue("cluster_red", "critical", "Cluster status is red", "حالة العنقود حمراء",
                            f"{health.get('unassigned_shards')} shard(s) unassigned, including at least one primary: some data cannot be searched or written.",
                            f"{health.get('unassigned_shards')} جزء غير مُسنَد، منها جزء أساسي واحد على الأقل: بعض البيانات غير متاحة للبحث أو الكتابة.",
                            "Ask the cluster why the primary cannot be placed.", "اسأل العنقود عن سبب تعذر وضع الجزء الأساسي.",
                            fix="GET /_cluster/allocation/explain", area="availability"))
    elif status == "yellow" and data_nodes > 1:
        issues.append(issue("cluster_yellow", "warning", "Cluster status is yellow", "حالة العنقود صفراء",
                            "All data is available, but some replica shards are not assigned: one node failure could lose data.",
                            "كل البيانات متاحة، لكن بعض النسخ الاحتياطية غير مُسنَدة: تعطل عقدة واحدة قد يُفقد بيانات.",
                            "Ask the cluster why (often disk watermarks or allocation filters).",
                            "اسأل العنقود عن السبب (غالبًا حدود القرص أو مرشحات الإسناد).",
                            fix="GET /_cluster/allocation/explain", area="resilience"))
    issues += dba.security(open_access, flavor)
    issues += dba.topology(health.get("number_of_nodes") or 1, data_nodes, indices)
    # backups: newest successful snapshot across the repositories
    last_ok = None
    for repo in list(repos or {})[:5]:
        snaps = (get(f"/_snapshot/{repo}/_all?sort=start_time&order=desc&size=10", {}) or {}).get("snapshots") or []
        for s in snaps:
            if s.get("state") == "SUCCESS" and s.get("end_time_in_millis"):
                t = dt.datetime.utcfromtimestamp(s["end_time_in_millis"] / 1000)
                last_ok = max(last_ok or t, t)
                break
    issues += dba.snapshots(repos, policies, last_ok, dt.datetime.utcnow(), flavor)
    issues += dba.shards(indices, shard_rows, data_nodes, flavor)
    issues += dba.lifecycle(indices, managed, flavor)
    issues += dba.read_only(settings)
    # mappings: field counts against each index's limit (default 1000)
    fields: dict[str, tuple[int, int]] = {}
    user = sorted(dba._user(indices), key=lambda i: -int(i.get("docs.count") or 0))[:MAX_MAPPINGS]
    for i in user:
        m = get(f"/{i['index']}/_mapping", {}) or {}
        props = ((m.get(i["index"]) or {}).get("mappings") or {}).get("properties") or {}
        lim = (((settings.get(i["index"]) or {}).get("settings") or {}).get("index") or {}).get("mapping", {}).get("total_fields", {}).get("limit")
        fields[i["index"]] = (dba.count_fields(props), int(lim or 1000))
    issues += dba.mappings(fields)
    issues += dba.jvm(ninfo, version, flavor)
    issues += clock_skew_issues(root_resp.headers.get("Date"))
    per_index = dba.index_rows(index_stats)
    issues += dba.query_issues(tasks, per_index)
    flagged = [t for t in tasks if any(a["severity"] == "warning" for a in t["advice"])]
    if flagged:
        top = flagged[0]
        issues.append(issue("query_patterns", "warning", f"{len(flagged)} running search(es) have problem patterns",
                            f"{len(flagged)} من عمليات البحث الجارية بها أنماط مشكلة",
                            "Example: " + top["text"][:300] + " - " + ", ".join(a["title"]["en"] for a in top["advice"]),
                            "مثال: " + top["text"][:300] + " - " + "، ".join(a["title"]["ar"] for a in top["advice"]),
                            top["advice"][0]["fix"]["en"], top["advice"][0]["fix"]["ar"], horizon="query_analysis", area="queries"))

    search_by_index = {r["text"].split(" on ")[1].split(" (")[0]: r["avg_ms"] for r in per_index}
    inventory = []
    for i in sorted(dba._user(indices), key=lambda i: -int(i.get("store.size") or 0))[:80]:
        pri = int(i.get("pri") or 1)
        inventory.append({"name": i["index"], "health": i.get("health"), "docs": int(i.get("docs.count") or 0),
                          "size_bytes": int(i.get("store.size") or 0), "pri": pri, "rep": int(i.get("rep") or 0),
                          "avg_shard_bytes": round(int(i.get("pri.store.size") or 0) / pri),
                          "fields": (fields.get(i["index"]) or (None,))[0],
                          "lifecycle": None if managed is None else ("yes" if managed.get(i["index"]) else "no"),
                          "search_avg_ms": search_by_index.get(dba.group_name(i["index"]))})
    return {"version": version, "metrics": metrics, "issues": issues,
            "info": {"cluster": root.get("cluster_name"), "distribution": distribution, "inventory": inventory,
                     "queries": per_index, "_live_queries": tasks}}
