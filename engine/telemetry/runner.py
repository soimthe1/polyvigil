"""
Runs the probes for every enabled node that is due, in a small thread pool, and stores:
  - the latest result on the node row (fleet page),
  - one NodeSample (history charts),
  - findings (category "node", server_name = node name) for unreachable nodes, probe issues and
    metric thresholds; findings clear themselves when the condition clears, and alerts pick
    them up like any other finding.
The SQL Server node is not probed here: the deep collectors in engine/collectors watch it.
"""
from __future__ import annotations

import datetime as dt
import logging
import socket
import time
import threading
from concurrent.futures import ThreadPoolExecutor

from shared import secrets
from shared.db import session_scope
from shared.models import Node, NodeSample

from engine.analyzers.common import auto_resolve_stale, upsert_finding
from engine.telemetry.kinds import GROUP_OF, KINDS, LATENCY

logger = logging.getLogger(__name__)

CATEGORY = "node"
MAX_WORKERS = 8
CHECK_TIMEOUT_S = 60  # a check still running after this is reported as down once
_SEVERITY_RANK = {"ok": 0, "info": 0, "warning": 1, "critical": 2, "down": 3}  # info = advice, never changes health


def check(kind: str, conn: dict, previous: dict | None = None, elapsed_s: float | None = None) -> dict:
    """Run one probe. Never raises: an unreachable node comes back as status "down"."""
    spec = KINDS[kind]
    try:
        latency = tcp_latency_ms(conn["host"], int(conn.get("port") or spec["default_port"]))
        started = time.perf_counter()
        result = spec["probe"](conn)
        check_ms = round((time.perf_counter() - started) * 1000, 1)
    except Exception as exc:  # noqa: BLE001 - every failure is a "down" result with its message
        return {"status": "down", "error": _short_error(exc), "latency_ms": None, "metrics": {}, "issues": [],
                "version": "", "info": {}}
    metrics = dict(result.get("metrics") or {})
    metrics["latency_ms"] = latency
    metrics["check_ms"] = check_ms
    _add_rates(spec, metrics, previous or {}, elapsed_s)
    info = result.get("info") or {}
    _add_row_rates(info, (previous or {}).get("_info") or {}, elapsed_s)
    _merge_live_queries(info, (previous or {}).get("_info") or {})
    issues = list(result.get("issues") or []) + threshold_issues(spec, metrics) + \
        plan_instability(info, (previous or {}).get("_info") or {})
    status = "ok"
    for item in issues:
        if _SEVERITY_RANK[item["severity"]] > _SEVERITY_RANK[status]:
            status = item["severity"]
    return {"status": status, "error": None, "latency_ms": latency, "metrics": metrics, "issues": issues,
            "version": result.get("version", ""), "info": info}


def _merge_live_queries(info: dict, previous: dict, keep: int = 20, max_age_h: int = 24) -> None:
    """Engines without a query log (Neo4j, Memgraph) are sampled: the queries running at each check.
    Merge this check's sample into the running picture, by query shape: how often it was seen, the
    longest time observed, advice. Shapes not seen for a day drop out."""
    live = info.pop("_live_queries", None)
    if live is None:
        return
    from engine.telemetry.probes.influx_advice import shape
    now = dt.datetime.utcnow()
    fixed = info.get("queries") or []   # rows this check read directly (e.g. per-index totals) stay as they are
    rows = {shape(r["text"]): dict(r) for r in previous.get("queries") or []
            if r.get("sampled", True) and r.get("at") and now - dt.datetime.fromisoformat(r["at"]) < dt.timedelta(hours=max_age_h)}
    for q in live:
        r = rows.setdefault(shape(q["text"]), {"text": q["text"], "runs": 0, "avg_ms": None, "max_ms": None, "failed": 0,
                                               "memory_bytes": None, "advice": q["advice"], "sampled": True})
        r["runs"] += 1
        r["at"] = now.isoformat()
        r["advice"] = q["advice"]
        if q.get("ms") is not None:
            r["max_ms"] = max(r["max_ms"] or 0, q["ms"])
            r["avg_ms"] = q["ms"] if r["avg_ms"] is None else round((r["avg_ms"] * (r["runs"] - 1) + q["ms"]) / r["runs"], 1)
    info["queries"] = sorted(rows.values(), key=lambda r: (-(r["max_ms"] or 0), -r["runs"]))[:keep] + fixed


INSTABILITY_RATIO, INSTABILITY_FLOOR_MS, HISTORY_KEEP = 8.0, 50.0, 24


def plan_instability(info: dict, previous: dict) -> list[dict]:
    """The same query shape fast at one check and many times slower at another: the plan or the data it
    hits changes (parameter sniffing, a cached plan flip, cold cache). Same rule as SQL Server's
    plan-instability check: >= 3 observations, fast end >= 50 ms, slow / fast >= 8x. Keeps a short
    per-shape history of average times in info["query_history"]."""
    rows = info.get("queries")
    if not rows:
        return []
    from engine.telemetry.probes.influx_advice import shape
    history = {k: v for k, v in (previous.get("query_history") or {}).items()}
    for r in rows:
        if isinstance(r.get("avg_ms"), (int, float)):
            key = shape(r["text"])
            history[key] = (history.get(key) or [])[-(HISTORY_KEEP - 1):] + [round(float(r["avg_ms"]), 1)]
    live = {shape(r["text"]) for r in rows}
    info["query_history"] = {k: v for k, v in history.items() if k in live}
    unstable = []
    for r in rows:
        seen = info["query_history"].get(shape(r["text"])) or []
        if len(seen) >= 3 and min(seen) >= INSTABILITY_FLOOR_MS and max(seen) / min(seen) >= INSTABILITY_RATIO:
            unstable.append((r["text"], min(seen), max(seen)))
    if not unstable:
        return []
    text, lo, hi = unstable[0]
    from engine.telemetry.probes import issue
    return [issue("plan_instability", "warning", f"{len(unstable)} query shape(s) swing between fast and slow",
                  f"{len(unstable)} من أشكال الاستعلامات تتأرجح بين السرعة والبطء",
                  f"Example: {text[:240]} - {lo:.0f} ms at best, {hi:.0f} ms at worst. The same query with a different "
                  "plan or different data: classic parameter sensitivity or a plan that flips.",
                  f"مثال: {text[:240]} - {lo:.0f} ms في أفضل حال و{hi:.0f} ms في أسوئها. الاستعلام نفسه بخطة أو بيانات "
                  "مختلفة: حساسية للمعاملات أو خطة تتبدل.",
                  "Compare the plan of a fast and a slow run (explain); an index that serves every value of the filter "
                  "usually removes the swing.",
                  "قارن خطة تنفيذ سريع وبطيء (explain)؛ الفهرس الذي يخدم كل قيم الشرط يزيل التأرجح عادة.",
                  horizon="query_analysis", area="queries", value=round(hi / lo, 1))]


def _add_row_rates(info: dict, previous: dict, elapsed_s: float | None) -> None:
    """Inventory rows (databases, collections...) keep cumulative counters as "_x"; add "x_per_sec"
    against the same row of the previous check. A counter that went backwards (restart) gets no rate."""
    rows, before = info.get("inventory"), {r.get("name"): r for r in previous.get("inventory") or []}
    if not rows or not elapsed_s or elapsed_s <= 0:
        return
    for row in rows:
        old = before.get(row.get("name")) or {}
        for key, value in list(row.items()):
            if key.startswith("_") and isinstance(value, (int, float)) and isinstance(old.get(key), (int, float)):
                delta = value - old[key]
                if delta >= 0:
                    row[f"{key[1:]}_per_sec"] = round(delta / elapsed_s, 3)


def tcp_latency_ms(host: str, port: int) -> float:
    """Network round trip to the database port (TCP connect), independent of how much the probe reads."""
    host = host.split("\\")[0]  # SQL Server "host\instance"
    started = time.perf_counter()
    with socket.create_connection((host, port), timeout=5):
        pass
    return round((time.perf_counter() - started) * 1000, 1)


def _short_error(exc: Exception) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text.splitlines()[0][:400]


def _add_rates(spec: dict, metrics: dict, previous: dict, elapsed_s: float | None) -> None:
    for m in spec["metrics"]:
        raw = m.get("rate_of")
        if not raw:
            continue
        cur, prev = metrics.get(raw), previous.get(raw)
        if cur is None or prev is None or not elapsed_s or elapsed_s <= 0 or cur < prev:
            continue  # first sample, or the counter reset with a restart
        metrics[m["key"]] = round((cur - prev) / elapsed_s, 2)


def threshold_issues(spec: dict, metrics: dict) -> list[dict]:
    out = []
    for m in [*spec["metrics"], LATENCY]:
        value = metrics.get(m["key"])
        if not isinstance(value, (int, float)) or (m["warn"] is None and m["crit"] is None):
            continue
        above = m["dir"] == "above"
        breached = lambda limit: limit is not None and (value >= limit if above else value <= limit)  # noqa: E731
        severity = "critical" if breached(m["crit"]) else "warning" if breached(m["warn"]) else None
        if not severity:
            continue
        limit = m["crit"] if severity == "critical" else m["warn"]
        word_en, word_ar = ("at or above", "عند أو فوق") if above else ("at or below", "عند أو تحت")
        out.append({
            "key": f"metric:{m['key']}", "severity": severity, "metric": m["key"], "value": value,
            "title_en": f"{m['label']['en']} is {_fmt(value, m['unit'])}",
            "title_ar": f"{m['label']['ar']}: {_fmt(value, m['unit'])}",
            "detail_en": f"{m['hint']['en']} Threshold: {word_en} {_fmt(limit, m['unit'])}.".strip(),
            "detail_ar": f"{m['hint']['ar']} الحد: {word_ar} {_fmt(limit, m['unit'])}.".strip(),
            "rec_en": m["rec"]["en"], "rec_ar": m["rec"]["ar"], "horizon": "now",
            "area": {"workload": "performance", "resources": "capacity", "data": "capacity"}.get(GROUP_OF.get(m["key"], ""), "availability"),
        })
    return out


def _fmt(value, unit: str) -> str:
    if unit == "pct":
        return f"{value:.1f}%"
    if unit == "ms":
        return f"{value:.0f} ms"
    if unit == "s":
        return f"{value:.0f} s"
    if unit == "per_sec":
        return f"{value:.2f}/s"
    return f"{value:g}"


def conn_of(node: Node) -> dict:
    return {"host": node.host, "port": node.port, "username": node.username,
            "password": secrets.decrypt(node.password_encrypted) if node.password_encrypted else None,
            "options": node.options or {}}


def _down(error: str) -> dict:
    return {"status": "down", "error": error, "latency_ms": None, "metrics": {}, "issues": [], "version": "", "info": {}}


def _down_issue(error: str) -> dict:
    return {"key": "unreachable", "severity": "critical", "title_en": "Node is unreachable", "title_ar": "العقدة غير متاحة",
            "detail_en": f"The monitor could not connect or sign in: {error}",
            "detail_ar": f"تعذر على المراقب الاتصال أو تسجيل الدخول: {error}",
            "rec_en": "Check that the server is running, the address and port, firewall rules and the credentials.",
            "rec_ar": "تحقق من تشغيل الخادم والعنوان والمنفذ وقواعد الجدار الناري وبيانات الدخول."}


# Checks run on one long-lived pool. The scheduler tick only hands out due nodes and returns, so a
# database that hangs (port open, service still starting) never delays the others. A node is
# never checked twice at once; a check still running after CHECK_TIMEOUT_S is reported as down
# once (its thread finishes in the background and its late result is dropped).
_pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="telemetry")
_lock = threading.Lock()
_in_flight: dict[int, dict] = {}  # node id -> {"started": monotonic, "timed_out": bool}


def run(app_cfg) -> int:
    """One scheduler tick: start a check for every due node. Returns how many were started."""
    now = dt.datetime.utcnow()
    _report_overdue()
    started = 0
    with session_scope() as db:
        due = (db.query(Node)
               .filter(Node.enabled.is_(True), Node.kind != "sqlserver")
               .filter((Node.next_check_at.is_(None)) | (Node.next_check_at <= now))
               .all())
        for node in due:
            with _lock:
                if node.id in _in_flight:
                    continue
                _in_flight[node.id] = {"started": time.monotonic(), "timed_out": False}
            node.next_check_at = now + dt.timedelta(seconds=max(15, node.interval_seconds or 60))
            try:
                conn = conn_of(node)
            except secrets.SecretKeyMissing as exc:
                logger.warning("Node %s: %s", node.name, exc)
                conn = None
            prev = node.last_metrics or {}
            elapsed = (now - node.last_checked_at).total_seconds() if node.last_checked_at else None
            _pool.submit(_check_and_store, node.id, node.kind, conn, prev, elapsed)
            started += 1
    if started:
        logger.info("Telemetry: started %d check(s)", started)
    return started


def _check_and_store(node_id: int, kind: str, conn: dict | None, prev: dict, elapsed: float | None) -> None:
    try:
        res = check(kind, conn, prev, elapsed) if conn is not None else \
            _down("Credentials cannot be decrypted: check POLYVIGIL_SECRET_KEY")
        with _lock:
            late = _in_flight.get(node_id, {}).get("timed_out")
        if not late:
            _save(node_id, res)
    except Exception:  # noqa: BLE001 - never kill the pool thread
        logger.exception("Telemetry check for node %s failed", node_id)
    finally:
        with _lock:
            _in_flight.pop(node_id, None)


def _report_overdue() -> None:
    now = time.monotonic()
    with _lock:
        overdue = [nid for nid, st in _in_flight.items() if not st["timed_out"] and now - st["started"] > CHECK_TIMEOUT_S]
        for nid in overdue:
            _in_flight[nid]["timed_out"] = True
    for nid in overdue:
        _save(nid, _down(f"Health check did not finish within {CHECK_TIMEOUT_S} s"))


def _save(node_id: int, res: dict) -> None:
    with session_scope() as db:
        node = db.get(Node, node_id)
        if node is None or not node.enabled:
            return  # deleted or paused while it was being checked
        _store(db, node, res, dt.datetime.utcnow())


def _store(db, node: Node, res: dict, now: dt.datetime) -> None:
    metrics = dict(res["metrics"])
    if res["version"]:
        metrics["version"] = res["version"]
    if res.get("info"):
        metrics["_info"] = res["info"]  # probe details (e.g. slowest queries); "_" keys stay off the cards
    node.last_status = res["status"]
    node.last_error = res["error"]
    node.last_checked_at = now
    node.last_latency_ms = res["latency_ms"]
    node.last_metrics = metrics if res["status"] != "down" else {**(node.last_metrics or {}), "version": (node.last_metrics or {}).get("version")}
    db.add(NodeSample(node_id=node.id, captured_at=now, status=res["status"], latency_ms=res["latency_ms"],
                      metrics={k: v for k, v in metrics.items() if isinstance(v, (int, float)) and not k.startswith("_")}))

    issues = res["issues"] if res["status"] != "down" else [_down_issue(res["error"] or "unknown error")]
    keys = set()
    label = KINDS[node.kind]["label"]
    for item in issues:
        key = f"{node.kind}:{item['key']}"
        keys.add(key)
        upsert_finding(
            db, server_name=node.name, category=CATEGORY, severity=item["severity"], finding_key=key,
            title_en=f"{node.name}: {item['title_en']}", title_ar=f"{node.name}: {item['title_ar']}",
            description_en=item.get("detail_en") or item["title_en"], description_ar=item.get("detail_ar") or item["title_ar"],
            recommendation_en=item.get("rec_en", ""), recommendation_ar=item.get("rec_ar", ""),
            metric_value=item.get("value"), metric_unit=None, fix_sql=item.get("fix"),
            raw_data={"node_id": node.id, "kind": node.kind, "kind_label": label, "metric": item.get("metric"),
                      "horizon": item.get("horizon") or "now", "area": item.get("area") or "availability"},
        )
    db.flush()
    auto_resolve_stale(db, server_name=node.name, category=CATEGORY, active_keys=keys)
