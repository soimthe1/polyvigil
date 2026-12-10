"""InfluxDB 3 (Core/Enterprise) over HTTP: health, databases, and activity from /metrics."""
from __future__ import annotations

import re

import requests

from engine.telemetry.probes import clock_skew_issues, http_base, http_get, influx_advice, issue

# Prometheus text lines: name{labels} value
_LINE = re.compile(r"^([a-zA-Z_:][\w:]*)(\{[^}]*\})?\s+([-\d.eE+]+|NaN|\+Inf)\s*$", re.M)


def _sum(text: str, name: str, label: str = "") -> float | None:
    """Sum of every sample of a counter, optionally only samples whose labels contain `label`."""
    total, seen = 0.0, False
    for m in _LINE.finditer(text):
        if m.group(1) == name and label in (m.group(2) or ""):
            total += float(m.group(3))
            seen = True
    return total if seen else None


def collect(conn: dict) -> dict:
    base = http_base(conn, 8181)
    token = conn.get("password")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    ping = http_get(f"{base}/ping", conn, headers=headers)
    version = ping.headers.get("x-influxdb-version") or ""
    try:
        version = version or ping.json().get("version", "")
    except ValueError:
        pass
    health_ok = http_get(f"{base}/health", conn, headers=headers).status_code == 200
    dbs = http_get(f"{base}/api/v3/configure/database?format=json", conn, headers=headers).json()
    names = [str(d.get("iox::database", "")) for d in dbs]
    metrics: dict = {"databases": len([n for n in names if n and not n.startswith("_")])}

    try:
        text = http_get(f"{base}/metrics", conn, headers=headers).text
    except Exception:  # noqa: BLE001 - /metrics can be disabled; health still counts
        text = ""
    # Cumulative counters ("_" keys): the runner turns them into per-second rates.
    counters = {
        "_write_lines": _sum(text, "influxdb3_write_lines_total"),
        "_rejected_lines": _sum(text, "influxdb3_write_lines_rejected_total"),
        "_queries": _sum(text, "influxdb_iox_query_log_end2end_duration_seconds_count"),
        "_server_errors": _sum(text, "http_requests_total", 'status="server_error"'),
    }
    metrics.update({k: v for k, v in counters.items() if v is not None})
    cached = _sum(text, "influxdb3_parquet_cache_access_total", 'status="cached"')
    missed = _sum(text, "influxdb3_parquet_cache_access_total", 'status="miss"')
    if cached is not None and missed is not None and cached + missed > 0:
        metrics["cache_hit_pct"] = round(100.0 * cached / (cached + missed), 1)

    user_dbs = [n for n in names if n and not n.startswith("_")]
    inventory = _inventory(base, conn, headers, text, user_dbs)

    queries, failed, patterns = _recent_queries(base, conn, headers, [n for n in names if n and not n.startswith("_")])
    timed = [q["max_ms"] for q in queries if q["max_ms"] is not None]  # failed queries have no duration
    if timed:
        metrics["slowest_query_ms"] = max(timed)
    metrics["failed_queries"] = failed

    issues = _advice_issues(patterns) + _storage_issues(base, conn, inventory) + clock_skew_issues(ping.headers.get("Date"))
    issues += [] if health_ok else [issue(
        "health_failed", "critical", "Health check reports a problem", "فحص الصحة يُبلغ عن مشكلة",
        "The server answers but /health does not report ok.", "الخادم يستجيب لكن /health لا يُبلغ بالسلامة.",
        "Check the InfluxDB log and the object-store / data volume.", "افحص سجل InfluxDB ووحدة التخزين.")]
    return {"version": version, "metrics": metrics, "issues": issues,
            "info": {"databases": names, "queries": queries, "inventory": inventory}}


MAX_INVENTORY = 25


def _by_db(text: str, name: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for m in _LINE.finditer(text):
        if m.group(1) == name:
            db = re.search(r'db="([^"]*)"', m.group(2) or "")
            if db:
                out[db.group(1)] = out.get(db.group(1), 0.0) + float(m.group(3))
    return out


def _inventory(base: str, conn: dict, headers: dict, text: str, databases: list[str]) -> list[dict]:
    """One row per database: tables, and the server's write counters for it (rates added by the runner)."""
    lines = _by_db(text, "influxdb3_write_lines_total")
    rejected = _by_db(text, "influxdb3_write_lines_rejected_total")
    written = _by_db(text, "influxdb3_write_bytes_total")
    rows = []
    for db in databases[:MAX_INVENTORY]:
        try:
            tables = http_get(f"{base}/api/v3/query_sql", conn, headers=headers, params={
                "db": db, "format": "json",
                "q": "SELECT count(*) AS n FROM information_schema.tables WHERE table_schema = 'iox'"}).json()[0]["n"]
        except Exception:  # noqa: BLE001 - an empty database has no tables yet
            tables = 0
        files = _q(base, conn, headers, db, "SELECT count(*) AS files, sum(row_count) AS rows, sum(size_bytes) AS bytes "
                                           "FROM system.parquet_files")
        widest = _q(base, conn, headers, db, "SELECT table_name, count(*) AS cols FROM information_schema.columns "
                                            "WHERE table_schema = 'iox' GROUP BY table_name ORDER BY cols DESC LIMIT 1")
        f = files[0] if files else {}
        rows.append({"name": db, "tables": tables, "files": f.get("files"), "size_bytes": f.get("bytes"),
                     "rows_per_file": round(f["rows"] / f["files"]) if f.get("files") and f.get("rows") else None,
                     "widest_table": f"{widest[0]['table_name']} ({widest[0]['cols']})" if widest else None,
                     "_widest_cols": widest[0]["cols"] if widest else 0,
                     "_lines": lines.get(db, 0.0), "_rejected": rejected.get(db, 0.0), "_bytes": written.get(db, 0.0)})
    return rows


def _q(base: str, conn: dict, headers: dict, db: str, sql: str) -> list[dict]:
    try:
        return http_get(f"{base}/api/v3/query_sql", conn, headers=headers, params={"db": db, "format": "json", "q": sql}).json()
    except Exception:  # noqa: BLE001 - table missing on older servers, or empty database
        return []


SMALL_FILE_ROWS = 1000
SMALL_FILE_COUNT = 500
WIDE_TABLE_COLS = 200


def _storage_issues(base: str, conn: dict, inventory: list[dict]) -> list[dict]:
    """InfluxDB 3 DBA checks over storage and access: small Parquet files, very wide tables, open access."""
    out = []
    small = [r for r in inventory if (r.get("files") or 0) >= SMALL_FILE_COUNT and (r.get("rows_per_file") or SMALL_FILE_ROWS) < SMALL_FILE_ROWS]
    if small:
        out.append(issue("small_files", "info", "Data is split into many tiny files", "البيانات مقسمة إلى ملفات صغيرة كثيرة",
                         "; ".join(f"{r['name']}: {r['files']:,} files, about {r['rows_per_file']:,} rows each" for r in small[:10])
                         + ". Every query has to open many files, so queries slow down as data grows.",
                         "؛ ".join(f"{r['name']}: {r['files']:,} ملف، نحو {r['rows_per_file']:,} صف لكل ملف" for r in small[:10])
                         + ". كل استعلام يفتح ملفات كثيرة فيتباطأ مع نمو البيانات.",
                         "Make each file cover a longer time span (InfluxDB 3 Core does not merge files later; Enterprise compacts them).",
                         "اجعل كل ملف يغطي فترة زمنية أطول (InfluxDB 3 Core لا يدمج الملفات لاحقًا؛ Enterprise يدمجها).",
                         fix="# restart the server with longer generation-1 files (default 10m):\ninfluxdb3 serve ... --gen1-duration 1h",
                         horizon="3_6_months", area="performance", value=len(small)))
    wide = [r for r in inventory if r.get("_widest_cols", 0) > WIDE_TABLE_COLS]
    if wide:
        out.append(issue("wide_tables", "info", "Very wide tables", "جداول عريضة جدًا",
                         "; ".join(f"{r['name']}: {r['widest_table']} columns" for r in wide[:10])
                         + ". Hundreds of columns usually mean values were written as tag or field names.",
                         "؛ ".join(f"{r['name']}: {r['widest_table']} عمود" for r in wide[:10])
                         + ". مئات الأعمدة تعني غالبًا أن القيم كُتبت كأسماء وسوم أو حقول.",
                         "Write varying values as tag VALUES, not as new column names.", "اكتب القيم المتغيرة كقيم وسوم لا كأسماء أعمدة جديدة.",
                         horizon="3_6_months", area="configuration", value=len(wide)))
    try:
        open_access = requests.get(f"{base}/api/v3/configure/database?format=json", timeout=5,
                                   verify=not (conn.get("options") or {}).get("tls_insecure")).status_code == 200
    except requests.RequestException:
        open_access = False
    if open_access:
        out.append(issue("no_auth", "warning", "No token required", "لا يُطلب رمز",
                         "The server answers API calls without a token: anyone on the network can read, write or delete data.",
                         "يجيب الخادم دون رمز: أي شخص على الشبكة يمكنه القراءة أو الكتابة أو الحذف.",
                         "Start the server without --without-auth, create an admin token, and use per-database tokens for clients.",
                         "شغّل الخادم دون --without-auth، وأنشئ رمز مسؤول، واستخدم رموزًا لكل قاعدة للعملاء.",
                         fix="influxdb3 create token --admin\n# Enterprise: influxdb3 create token --permission \"db:<name>:read,write\" --name <client>",
                         area="security"))
    return out


_DUR = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?")
TOP_QUERIES = 10
RECENT_QUERIES = 300


def _ms(iso: str | None) -> float | None:
    """ISO-8601 duration ("PT0.104S") to milliseconds."""
    m = _DUR.fullmatch(iso or "")
    if not m:
        return None
    h, mi, sec = (float(x) if x else 0.0 for x in m.groups())
    return round((h * 3600 + mi * 60 + sec) * 1000, 1)


def _recent_queries(base: str, conn: dict, headers: dict, databases: list[str]) -> tuple[list[dict], int, list[dict]]:
    """Recent queries from system.queries (server-wide, the last ~1000 in memory; one database is enough
    to read it), grouped by shape with DBA advice (influx_advice). Monitoring queries - this app's own,
    the explorer's - are left out. Returns (slowest shapes first, failed user queries, patterns)."""
    if not databases:
        return [], 0, []
    try:
        data = http_get(f"{base}/api/v3/query_sql", conn, headers=headers, params={
            "db": databases[0], "format": "json",
            "q": "SELECT query_text, end2end_duration, compute_duration, max_memory, success, issue_time "
                 f"FROM system.queries ORDER BY issue_time DESC LIMIT {RECENT_QUERIES}"}).json()
    except Exception:  # noqa: BLE001 - older servers without system.queries
        return [], 0, []
    rows = [{"text": (r.get("query_text") or "")[:600], "ms": _ms(r.get("end2end_duration")),
             "compute_ms": _ms(r.get("compute_duration")), "memory_bytes": r.get("max_memory"),
             "success": r.get("success"), "at": r.get("issue_time")} for r in data]
    shapes, patterns = influx_advice.summarize(rows)
    failed = sum(s["failed"] for s in shapes)
    for row in shapes[:TOP_QUERIES]:
        row["advice"] = [{"key": k, "severity": influx_advice.RULES[k][0],
                          "title": {"en": influx_advice.RULES[k][1], "ar": influx_advice.RULES[k][2]},
                          "fix": {"en": influx_advice.RULES[k][3], "ar": influx_advice.RULES[k][4]}} for k in row["advice"]]
    return shapes[:TOP_QUERIES], failed, patterns


def _advice_issues(patterns: list[dict]) -> list[dict]:
    """One finding per advice rule that fired, with the slowest example query."""
    out = []
    for p in patterns:
        sev, t_en, t_ar, fix_en, fix_ar = influx_advice.RULES[p["key"]]
        many_en = f"{p['shapes']} recent query shape(s)"
        many_ar = f"{p['shapes']} من أشكال الاستعلامات الأخيرة"
        out.append(issue(f"query_advice:{p['key']}", sev, f"Queries: {t_en.lower()}", f"الاستعلامات: {t_ar}",
                         f"{many_en}. Example: {p['example']}", f"{many_ar}. مثال: {p['example']}", fix_en, fix_ar,
                         horizon="query_analysis", area="queries"))
    return out
