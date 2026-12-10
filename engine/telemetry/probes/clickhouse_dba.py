"""ClickHouse DBA checks, benchmarked against SQL Server: query analysis from system.query_log (grouped by
normalized_query_hash, with the data-skipping index / sorting key fix for full scans - the ClickHouse
counterpart of a missing-index CREATE INDEX), table design (no sorting key, too many parts or partitions,
poor compression, no TTL on system logs), mutations, detached parts, replication queue, backups, security
and version support. Pure functions over rows the probe read; fixes are ready-to-run SQL."""
from __future__ import annotations

import datetime as dt
import re

from engine.telemetry.probes import issue

FULL_SCAN_SHARE = 0.8
FULL_SCAN_MIN_ROWS = 1_000_000
SMALL_INSERT_ROWS = 1000
SMALL_INSERT_RUNS_PER_H = 30
SLOW_MS = 1000
BIG_MEMORY = 2 * 1024 ** 3
SUPPORT_MONTHS = 12          # LTS releases (x.3 / x.8) get a year of fixes; regular ones less


def _q(name: str) -> str:
    return ".".join(f"`{p}`" if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", p) else p for p in name.split(".", 1))


# ------------------------------------------------------------------ queries

def _where_columns(sql: str) -> tuple[list[str], list[str]]:
    """(equality / IN columns, LIKE '%...' columns) of the first WHERE clause."""
    m = re.search(r"\bwhere\b(.*?)(\bgroup by\b|\border by\b|\blimit\b|\bformat\b|\bsettings\b|$)", sql, re.I | re.S)
    if not m:
        return [], []
    where = m.group(1)
    eq = [c for c, _ in re.findall(r"\b([a-z_][\w.]*)\s*(=|\bin\b)\s*[^=]", where, re.I) if c.lower() not in ("and", "or", "not")]
    like = re.findall(r"\b([a-z_][\w.]*)\s+(?:i?like)\s+'%", where, re.I)
    return [c.split(".")[-1] for c in dict.fromkeys(eq)], [c.split(".")[-1] for c in dict.fromkeys(like)]


_ADVICE = {
    "full_scan": ("warning", "Reads the whole table", "يقرأ الجدول كاملًا",
                  "The filter does not match the table's sorting key (ORDER BY) or partition key, so every granule is read. Add a data-skipping index on the filtered columns (below) or a projection ordered by them.",
                  "الشرط لا يطابق مفتاح الترتيب (ORDER BY) أو مفتاح التقسيم فتُقرأ كل الكتل. أضف فهرس تخطٍ على أعمدة الشرط (أدناه) أو projection مرتبًا بها."),
    "select_star": ("info", "SELECT * on a column store", "SELECT * على مخزن أعمدة",
                    "ClickHouse stores each column separately: SELECT * reads every column from disk. Name only the columns you need.",
                    "يخزن ClickHouse كل عمود منفصلًا: SELECT * يقرأ كل الأعمدة من القرص. اختر الأعمدة المطلوبة فقط."),
    "final": ("warning", "FINAL merges at read time", "FINAL يدمج عند القراءة",
              "FINAL deduplicates every matching row while reading, often 5-10x slower. Use argMax/GROUP BY on the version column, or make the table's merges keep up.",
              "FINAL يزيل التكرار لكل صف مطابق أثناء القراءة، وغالبًا أبطأ 5-10 مرات. استخدم argMax/GROUP BY على عمود الإصدار."),
    "leading_like": ("warning", "LIKE '%...' scans every value", "LIKE '%...' يفحص كل القيم",
                     "A pattern starting with % cannot skip granules. Add an ngram/token bloom filter index on the column (below).",
                     "النمط الذي يبدأ بـ % لا يتخطى أي كتلة. أضف فهرس ngram/token bloom filter على العمود (أدناه)."),
    "heavy_join": ("info", "Heavy JOIN", "ربط ثقيل",
                   "The right-hand table is loaded into memory. Put the smaller table on the right, filter both sides first, or use a dictionary / IN subquery.",
                   "يُحمَّل الجدول الأيمن إلى الذاكرة. ضع الجدول الأصغر يمينًا ورشّح الطرفين أولًا أو استخدم قاموسًا / IN."),
    "small_inserts": ("warning", "Many tiny inserts", "إدراجات صغيرة كثيرة",
                      "Each INSERT creates a part; thousands of tiny parts make merges fall behind until inserts are delayed or rejected (Too many parts). Batch to 10k+ rows or enable async_insert.",
                      "كل INSERT ينشئ جزءًا؛ آلاف الأجزاء الصغيرة تؤخر الدمج حتى تُبطأ الإدراجات أو تُرفض (Too many parts). اجمع 10 آلاف صف أو فعّل async_insert."),
    "memory": ("info", "Uses a lot of memory", "يستهلك ذاكرة كبيرة",
               "Peak memory above 2 GB. Large GROUP BY / JOIN state: add filters, or let it spill (max_bytes_before_external_group_by).",
               "ذروة الذاكرة فوق 2 GB. حالة GROUP BY / JOIN كبيرة: أضف شروطًا أو اسمح بالكتابة للقرص (max_bytes_before_external_group_by)."),
    "failing": ("warning", "Fails", "يفشل", "Some runs end with an error (shown below).", "بعض التنفيذات تنتهي بخطأ (موضح أدناه)."),
    "slow": ("warning", "Slow", "بطيء", "Averages over a second.", "المتوسط أكثر من ثانية."),
}


def _advice(keys: list[str]) -> list[dict]:
    return [{"key": k, "severity": _ADVICE[k][0], "title": {"en": _ADVICE[k][1], "ar": _ADVICE[k][2]},
             "fix": {"en": _ADVICE[k][3], "ar": _ADVICE[k][4]}} for k in dict.fromkeys(keys)]


def skip_index_fix(table: str, eq: list[str], like: list[str]) -> str | None:
    lines = []
    for c in eq[:3]:
        lines.append(f"ALTER TABLE {_q(table)} ADD INDEX IF NOT EXISTS idx_{c} {c} TYPE bloom_filter GRANULARITY 4;")
    for c in like[:2]:
        lines.append(f"ALTER TABLE {_q(table)} ADD INDEX IF NOT EXISTS idx_{c}_ngram {c} TYPE ngrambf_v1(3, 65536, 3, 0) GRANULARITY 4;")
    if not lines:
        return None
    names = [f"idx_{c}" for c in eq[:3]] + [f"idx_{c}_ngram" for c in like[:2]]
    lines += [f"ALTER TABLE {_q(table)} MATERIALIZE INDEX {n};  -- builds it for existing parts, in the background" for n in names]
    return "\n".join(lines)


def query_rows(log: list[dict], table_rows: dict[str, int], table_cols: dict[str, set[str]] | None = None) -> list[dict]:
    """system.query_log grouped by normalized_query_hash -> Query analysis rows with advice and fix.
    table_cols: the real columns per table, so an index is only suggested on a column of that table."""
    out = []
    for r in log:
        raw, kind = r.get("sample") or "", (r.get("kind") or "").lower()
        runs = int(r.get("runs") or 0)
        avg_ms, read = float(r.get("avg_ms") or 0), float(r.get("read_rows") or 0)
        tables = [t for t in (r.get("tables") or []) if not t.startswith(("system.", "INFORMATION_SCHEMA", "information_schema"))]
        keys, fix = [], None
        total = sum(table_rows.get(t, 0) for t in tables)
        eq, like = _where_columns(raw)
        own = (table_cols or {}).get(tables[0]) if tables else None
        if own is not None:
            eq, like = [c for c in eq if c in own], [c for c in like if c in own]
        joined = bool(re.search(r"join", raw, re.I))
        if kind == "select" and total >= FULL_SCAN_MIN_ROWS and read >= FULL_SCAN_SHARE * total and re.search(r"\bwhere\b", raw, re.I):
            keys.append("full_scan")
            fix = skip_index_fix(tables[0], eq, like) if tables and not joined else None
        if re.search(r"\bselect\s+\*", raw, re.I):
            keys.append("select_star")
        if re.search(r"\bfinal\b", raw, re.I):
            keys.append("final")
        if like:
            keys.append("leading_like")
            fix = fix or (skip_index_fix(tables[0], [], like) if tables and not joined else None)
        if re.search(r"\bjoin\b", raw, re.I) and (float(r.get("max_memory") or 0) >= 256 * 1024 ** 2 or read >= 5_000_000):
            keys.append("heavy_join")
        if kind == "insert" and float(r.get("written_rows") or 0) < SMALL_INSERT_ROWS and runs >= SMALL_INSERT_RUNS_PER_H:
            keys.append("small_inserts")
            fix = "SET async_insert = 1, wait_for_async_insert = 1;  -- per session or in the user profile\n" \
                  "-- or batch on the client: one INSERT per 10k+ rows / per second"
        if float(r.get("max_memory") or 0) >= BIG_MEMORY:
            keys.append("memory")
        if int(r.get("failed") or 0):
            keys.append("failing")
        if avg_ms >= SLOW_MS:
            keys.append("slow")
        out.append({"text": (r.get("normalized") or raw)[:600], "runs": runs, "failed": int(r.get("failed") or 0),
                    "avg_ms": round(avg_ms, 1), "max_ms": float(r.get("max_ms") or 0), "memory_bytes": float(r.get("max_memory") or 0) or None,
                    "at": str(r.get("at") or "").replace(" ", "T") or None, "examined": int(read * runs), "returned": int(float(r.get("result_rows") or 0) * runs),
                    "plan": ", ".join(tables[:3]) or None, "index_cmd": fix, "error": r.get("error") or None, "advice": _advice(keys)})
    return out


def query_issues(rows: list[dict]) -> list[dict]:
    out = []
    scans = [r for r in rows if any(a["key"] in ("full_scan", "leading_like") for a in r["advice"]) and r.get("index_cmd")]
    if scans:
        top = scans[0]
        out.append(issue("missing_skip_index", "warning", f"{len(scans)} query shape(s) read whole tables",
                         f"{len(scans)} من أشكال الاستعلامات تقرأ جداول كاملة",
                         f"Heaviest: {top['text'][:240]} - ran {top['runs']}x, {top['avg_ms']:.0f} ms average, about "
                         f"{top['examined'] // max(top['runs'], 1):,} rows read per run.",
                         f"الأثقل: {top['text'][:240]} - نُفّذ {top['runs']} مرة بمتوسط {top['avg_ms']:.0f} ms ونحو "
                         f"{top['examined'] // max(top['runs'], 1):,} صفًا مقروءًا في كل تنفيذ.",
                         "Add the data-skipping indexes below (or a projection / a sorting key that starts with the filtered column).",
                         "أضف فهارس التخطي أدناه (أو projection / مفتاح ترتيب يبدأ بعمود الشرط).",
                         fix="\n".join(dict.fromkeys(l for r in scans[:3] for l in r["index_cmd"].splitlines())),
                         horizon="query_analysis", area="queries", value=len(scans)))
    inserts = [r for r in rows if any(a["key"] == "small_inserts" for a in r["advice"])]
    if inserts:
        out.append(issue("small_inserts", "warning", f"{sum(r['runs'] for r in inserts):,} tiny inserts in the last hour",
                         f"{sum(r['runs'] for r in inserts):,} إدراجًا صغيرًا في الساعة الأخيرة",
                         "e.g. " + inserts[0]["text"][:200] + ". Each creates a part that merges must catch up with.",
                         "مثل " + inserts[0]["text"][:200] + ". كل واحد ينشئ جزءًا يجب أن يلحق به الدمج.",
                         _ADVICE["small_inserts"][3], _ADVICE["small_inserts"][4], fix=inserts[0]["index_cmd"],
                         horizon="query_analysis", area="queries"))
    flagged = [r for r in rows if any(a["severity"] == "warning" and a["key"] not in ("full_scan", "small_inserts") for a in r["advice"])]
    if flagged:
        top = flagged[0]
        out.append(issue("query_patterns", "warning", f"{len(flagged)} query shape(s) have problem patterns",
                         f"{len(flagged)} من أشكال الاستعلامات بها أنماط مشكلة",
                         "Heaviest: " + top["text"][:300] + " - " + ", ".join(a["title"]["en"] for a in top["advice"]),
                         "الأثقل: " + top["text"][:300] + " - " + "، ".join(a["title"]["ar"] for a in top["advice"]),
                         top["advice"][0]["fix"]["en"], top["advice"][0]["fix"]["ar"], horizon="query_analysis", area="queries",
                         value=len(flagged)))
    return out


# ------------------------------------------------------------------ tables

def table_issues(tables: list[dict]) -> list[dict]:
    out = []
    unsorted = [t for t in tables if not t.get("sorting_key") and int(t.get("rows") or 0) >= FULL_SCAN_MIN_ROWS and "MergeTree" in (t.get("engine") or "")]
    if unsorted:
        t = unsorted[0]
        cols = t.get("columns") or []
        out.append(issue("no_sorting_key", "warning", f"{len(unsorted)} big table(s) have no sorting key", f"{len(unsorted)} جدول كبير بلا مفتاح ترتيب",
                         "ORDER BY tuple() on " + ", ".join(x["name"] for x in unsorted[:6]) + ": the primary index cannot skip anything, so every filter reads the whole table.",
                         "ORDER BY tuple() في " + "، ".join(x["name"] for x in unsorted[:6]) + ": لا يتخطى الفهرس الأساسي شيئًا فيقرأ كل شرط الجدول كاملًا.",
                         "Recreate the table ordered by the columns queries filter on (lowest cardinality first), copy, then swap.",
                         "أعد إنشاء الجدول مرتبًا بالأعمدة المستخدمة في الشروط (الأقل تنوعًا أولًا) وانسخ ثم بدّل.",
                         fix=f"CREATE TABLE {_q(t['name'])}_new AS {_q(t['name'])} ENGINE = MergeTree "
                             f"{('PARTITION BY ' + t['partition_key'] + ' ') if t.get('partition_key') else ''}"
                             f"ORDER BY ({', '.join(cols[:2]) or '<filter columns>'});\n"
                             f"INSERT INTO {_q(t['name'])}_new SELECT * FROM {_q(t['name'])};\n"
                             f"EXCHANGE TABLES {_q(t['name'])} AND {_q(t['name'])}_new;\n"
                             f"-- check the new table, then: DROP TABLE {_q(t['name'])}_new;",
                         horizon="1_3_months", area="performance", value=len(unsorted)))
    fine = [t for t in tables if int(t.get("partitions") or 0) >= 1000]
    if fine:
        out.append(issue("too_many_partitions", "warning", f"{len(fine)} table(s) with 1000+ partitions", f"{len(fine)} جدول بأكثر من 1000 قسم",
                         "; ".join(f"{t['name']}: {t['partitions']:,} partitions by {t.get('partition_key')}" for t in fine[:5])
                         + ". Partitions should be coarse (usually by month); each one multiplies parts, files and merges.",
                         "؛ ".join(f"{t['name']}: {t['partitions']:,} قسمًا حسب {t.get('partition_key')}" for t in fine[:5])
                         + ". يجب أن تكون الأقسام كبيرة (عادة شهرية)؛ فكل قسم يضاعف الأجزاء والملفات والدمج.",
                         "Recreate with PARTITION BY toYYYYMM(<date column>).", "أعد الإنشاء مع PARTITION BY toYYYYMM(<عمود التاريخ>).",
                         horizon="1_3_months", area="capacity", value=len(fine)))
    poor = [t for t in tables if int(t.get("bytes") or 0) >= 1024 ** 3 and 0 < float(t.get("ratio") or 0) < 2]
    if poor:
        out.append(issue("poor_compression", "info", f"{len(poor)} big table(s) compress poorly", f"{len(poor)} جدول كبير ضعيف الضغط",
                         "; ".join(f"{t['name']}: {float(t['ratio']):.1f}x" for t in poor[:6]) + ". Column stores normally reach 5-10x.",
                         "؛ ".join(f"{t['name']}: {float(t['ratio']):.1f}x" for t in poor[:6]) + ". مخازن الأعمدة تصل عادة إلى 5-10x.",
                         "Use LowCardinality for repetitive strings, Delta/DoubleDelta codecs for timestamps and counters, and ZSTD.",
                         "استخدم LowCardinality للنصوص المتكررة وترميز Delta/DoubleDelta للأوقات والعدادات وZSTD.",
                         fix=f"ALTER TABLE {_q(poor[0]['name'])} MODIFY COLUMN <timestamp_col> DateTime CODEC(Delta, ZSTD(3));\n"
                             f"ALTER TABLE {_q(poor[0]['name'])} MODIFY COLUMN <repetitive_string> LowCardinality(String);",
                         horizon="3_6_months", area="capacity", value=len(poor)))
    logs = [t for t in tables if t["name"].startswith("system.") and t["name"].endswith("_log") and int(t.get("bytes") or 0) >= 1024 ** 3 and not t.get("ttl")]
    if logs:
        out.append(issue("system_logs_no_ttl", "info", "System log tables grow without limit", "جداول سجلات النظام تكبر بلا حد",
                         "; ".join(f"{t['name']}: {int(t['bytes']) / 1024 ** 3:.1f} GB" for t in logs[:6]) + " - no TTL.",
                         "؛ ".join(f"{t['name']}: {int(t['bytes']) / 1024 ** 3:.1f} GB" for t in logs[:6]) + " - بلا TTL.",
                         "Keep 30 days (also the GDPR-friendly choice for query texts).", "احتفظ بـ 30 يومًا (وهو الخيار الملائم لـ GDPR لنصوص الاستعلامات).",
                         fix="\n".join(f"ALTER TABLE {t['name']} MODIFY TTL event_date + INTERVAL 30 DAY;" for t in logs[:6])
                             + "\n-- permanent: <ttl>event_date + INTERVAL 30 DAY</ttl> in each log's server config",
                         horizon="1_3_months", area="capacity", value=len(logs)))
    return out


# ------------------------------------------------------------------ operations / resilience / security

def operations(mutations: list[dict], detached: list[dict], repl_queue: list[dict], dictionaries: list[dict]) -> list[dict]:
    out = []
    failing = [m for m in mutations if m.get("fail")]
    if failing or len(mutations) >= 5:
        m = (failing or mutations)[0]
        out.append(issue("mutations", "warning" if failing else "info",
                         f"{len(mutations)} mutation(s) unfinished" + (f", {len(failing)} failing" if failing else ""),
                         f"{len(mutations)} تعديل غير مكتمل" + (f"، {len(failing)} يفشل" if failing else ""),
                         f"ALTER UPDATE/DELETE rewrites whole parts in the background. Oldest: {m['table']} {m['command'][:160]}"
                         + (f" - {m['fail'][:200]}" if m.get("fail") else "") + ".",
                         f"ALTER UPDATE/DELETE يعيد كتابة أجزاء كاملة في الخلفية. الأقدم: {m['table']} {m['command'][:160]}"
                         + (f" - {m['fail'][:200]}" if m.get("fail") else "") + ".",
                         "Kill the failing ones and use lightweight DELETE / partition drops for routine removals.",
                         "أوقف الفاشلة واستخدم DELETE الخفيف أو حذف الأقسام للإزالة الروتينية.",
                         fix="\n".join(f"KILL MUTATION WHERE database = '{x['table'].split('.')[0]}' AND table = '{x['table'].split('.', 1)[1]}' "
                                       f"AND mutation_id = '{x['id']}';" for x in failing[:5]) or
                             "SELECT database, table, mutation_id, command, parts_to_do, latest_fail_reason FROM system.mutations WHERE NOT is_done;",
                         area="performance", value=len(mutations)))
    if detached:
        out.append(issue("detached_parts", "warning", f"{sum(int(d['n']) for d in detached):,} detached part(s)", f"{sum(int(d['n']) for d in detached):,} جزء منفصل",
                         "; ".join(f"{d['table']}: {d['n']} ({d['reason'] or 'manual'})" for d in detached[:6])
                         + ". Detached parts are data the server stopped using - often after corruption or a failed fetch.",
                         "؛ ".join(f"{d['table']}: {d['n']} ({d['reason'] or 'يدوي'})" for d in detached[:6])
                         + ". الأجزاء المنفصلة بيانات توقف الخادم عن استخدامها - غالبًا بعد تلف أو فشل جلب.",
                         "Inspect them; re-attach what is valid, drop the rest to reclaim disk.",
                         "افحصها؛ أعد ربط السليم واحذف الباقي لاستعادة المساحة.",
                         fix="SELECT database, table, name, reason, disk FROM system.detached_parts;\n"
                             "-- ALTER TABLE <db.table> ATTACH PART '<name>';\n"
                             "-- ALTER TABLE <db.table> DROP DETACHED PART '<name>' SETTINGS allow_drop_detached = 1;",
                         area="resilience"))
    stuck = [q for q in repl_queue if int(q.get("tries") or 0) >= 10]
    if stuck:
        out.append(issue("replication_stuck", "critical", f"{len(stuck)} replication task(s) keep failing", f"{len(stuck)} مهمة نسخ تفشل باستمرار",
                         "; ".join(f"{q['table']} {q['type']}: {q['tries']} tries - {(q.get('error') or '')[:120]}" for q in stuck[:4]),
                         "؛ ".join(f"{q['table']} {q['type']}: {q['tries']} محاولة - {(q.get('error') or '')[:120]}" for q in stuck[:4]),
                         "Replicas are diverging. Check Keeper connectivity and the error; restart replication for the table if needed.",
                         "النسخ تتباعد. افحص الاتصال بـ Keeper والخطأ؛ وأعد تشغيل النسخ للجدول إن لزم.",
                         fix="\n".join(f"SYSTEM RESTART REPLICA {q['table']};" for q in stuck[:4]), area="availability", value=len(stuck)))
    broken = [d for d in dictionaries if (d.get("status") or "").upper() not in ("LOADED", "LOADING", "NOT_LOADED")]
    if broken:
        out.append(issue("dictionaries_failed", "warning", f"{len(broken)} dictionary(ies) failed to load", f"{len(broken)} قاموس فشل تحميله",
                         "; ".join(f"{d['name']}: {(d.get('error') or '')[:160]}" for d in broken[:5]),
                         "؛ ".join(f"{d['name']}: {(d.get('error') or '')[:160]}" for d in broken[:5]),
                         "Queries using them fail. Fix the source connection, then reload.", "الاستعلامات التي تستخدمها تفشل. أصلح اتصال المصدر ثم أعد التحميل.",
                         fix="\n".join(f"SYSTEM RELOAD DICTIONARY {d['name']};" for d in broken[:5]), area="availability"))
    return out


def resilience(tables: list[dict], backups: list[dict] | None, persistent_log: bool, uptime_s: float, now: dt.datetime) -> list[dict]:
    out = []
    data = [t for t in tables if not t["name"].startswith(("system.", "INFORMATION_SCHEMA", "information_schema")) and int(t.get("rows") or 0)]
    if data and not any("Replicated" in (t.get("engine") or "") for t in data):
        out.append(issue("no_replication", "info", "No replicated tables: one copy of the data", "لا جداول منسوخة: نسخة واحدة من البيانات",
                         "If this server or its disk fails, the data is gone until restored from a backup.",
                         "عند تعطل هذا الخادم أو قرصه تضيع البيانات حتى الاستعادة من نسخة احتياطية.",
                         "Run two replicas with ClickHouse Keeper (ReplicatedMergeTree), or keep backups current.",
                         "شغّل نسختين مع ClickHouse Keeper (ReplicatedMergeTree) أو حافظ على حداثة النسخ الاحتياطية.",
                         horizon="1_3_months", area="resilience"))
    if backups is None or not data:
        return out
    ok = [b for b in backups if b.get("status") == "BACKUP_CREATED" and b.get("end")]
    last = max((dt.datetime.fromisoformat(str(b["end"]).replace(" ", "T")) for b in ok), default=None)
    if last and (now - last).total_seconds() <= 26 * 3600:
        return out
    trusted = persistent_log or uptime_s >= 26 * 3600
    dbs = sorted({t["name"].split(".")[0] for t in data})
    out.append(issue("no_recent_backup", "warning" if trusted else "info",
                     "No backup in the last day" if trusted else "No backup seen since the server started",
                     "لا نسخة احتياطية خلال آخر يوم" if trusted else "لم تُرصد نسخة احتياطية منذ بدء الخادم",
                     (f"Last successful BACKUP: {last:%Y-%m-%d %H:%M} UTC." if last else "No successful BACKUP is recorded.")
                     + ("" if persistent_log else " (system.backups only remembers since the last restart; ignore this if an external tool such as clickhouse-backup runs.)"),
                     (f"آخر BACKUP ناجح: {last:%Y-%m-%d %H:%M} UTC." if last else "لا يوجد BACKUP ناجح مسجّل.")
                     + ("" if persistent_log else " (يتذكر system.backups منذ آخر إعادة تشغيل فقط؛ تجاهل هذا إن كانت أداة خارجية مثل clickhouse-backup تعمل.)"),
                     "Back up every database daily to a disk or S3/MinIO and keep the copies off this server.",
                     "انسخ كل قاعدة يوميًا إلى قرص أو S3/MinIO واحتفظ بالنسخ خارج هذا الخادم.",
                     fix="-- config.d/backups.xml: <backups><allowed_disk>backups</allowed_disk></backups> plus a 'backups' disk\n"
                         + "\n".join(f"BACKUP DATABASE {d} TO Disk('backups', '{d}-{now:%Y%m%d}.zip');" for d in dbs[:5])
                         + "\n-- or S3/MinIO: BACKUP DATABASE <db> TO S3('http://minio:9000/backups/<db>-<date>', '<key>', '<secret>');",
                     area="resilience"))
    return out


def security(users: list[dict] | None, open_default: bool) -> list[dict]:
    nopass = [u["name"] for u in users or [] if "no_password" in str(u.get("auth"))]
    if not nopass and not open_default:
        return []
    names = nopass or ["default"]
    return [issue("no_password", "critical", f"User {', '.join(names[:3])} has no password", f"المستخدم {', '.join(names[:3])} بلا كلمة مرور",
                  "Anyone who reaches the HTTP or native port can read, change or drop every table.",
                  "أي شخص يصل إلى منفذ HTTP أو المنفذ الأصلي يمكنه قراءة كل الجداول أو تغييرها أو حذفها.",
                  "Set a password (sha256) and restrict the user's networks; give applications their own users.",
                  "اضبط كلمة مرور (sha256) وقيّد شبكات المستخدم؛ وامنح التطبيقات مستخدمين خاصين بها.",
                  fix="\n".join(f"ALTER USER {n} IDENTIFIED WITH sha256_password BY '<long-random-secret>' HOST IP '<application-subnet>';" for n in names[:3])
                      + "\n-- users defined in users.xml: set <password_sha256_hex> there instead",
                  area="security")]


def version_support(version: str, today: dt.date | None = None) -> list[dict]:
    m = re.match(r"(\d+)\.(\d+)", version or "")
    if not m:
        return []
    today = today or dt.date.today()
    year, month = 2000 + int(m.group(1)), int(m.group(2))
    age = (today.year - year) * 12 + today.month - month
    if age <= SUPPORT_MONTHS:
        return []
    return [issue("eol_version", "warning", f"ClickHouse {m.group(1)}.{m.group(2)} is out of support", f"ClickHouse {m.group(1)}.{m.group(2)} خارج الدعم",
                  f"Released about {age} months ago; even LTS lines get fixes for 12 months.",
                  f"صدر قبل نحو {age} شهرًا؛ حتى إصدارات LTS تتلقى إصلاحات لمدة 12 شهرًا.",
                  "Upgrade to the current LTS (x.3 or x.8) - replicas one at a time.", "رقِّ إلى LTS الحالي (x.3 أو x.8) - نسخة بعد أخرى.",
                  fix="SELECT version();  -- then the package or image for the newest LTS, one replica at a time",
                  horizon="1_3_months", area="configuration")]


def _selftest():
    eq, like = _where_columns("SELECT * FROM shop.events WHERE user_id = 7 AND url LIKE '%/p/1%' FORMAT Null")
    assert eq == ["user_id"] and like == ["url"]
    rows = query_rows([{"sample": "SELECT * FROM shop.events WHERE user_id = 7", "normalized": "SELECT * FROM shop.events WHERE user_id = ?",
                        "kind": "Select", "runs": 6, "avg_ms": 64, "read_rows": 5_000_000, "tables": ["shop.events"]}],
                      {"shop.events": 5_000_000})
    assert [a["key"] for a in rows[0]["advice"]] == ["full_scan", "select_star"]
    join = query_rows([{"sample": "SELECT o.c FROM shop.orders o JOIN shop.events e ON e.u = o.u WHERE o.status = 'p'", "kind": "Select",
                        "runs": 5, "read_rows": 7_000_000, "tables": ["shop.events", "shop.orders"]}],
                      {"shop.events": 5_000_000, "shop.orders": 2_000_000}, {"shop.events": {"u", "ts"}, "shop.orders": {"status", "u"}})
    assert join[0]["index_cmd"] is None and "full_scan" in [a["key"] for a in join[0]["advice"]]
    assert "ADD INDEX IF NOT EXISTS idx_user_id user_id TYPE bloom_filter" in rows[0]["index_cmd"]
    ins = query_rows([{"sample": "INSERT INTO shop.clicks VALUES", "kind": "Insert", "runs": 900, "written_rows": 1, "tables": ["shop.clicks"]}], {})
    assert [i["key"] for i in query_issues(ins)] == ["small_inserts"]
    t = [{"name": "shop.events", "engine": "MergeTree", "sorting_key": "", "rows": 5_000_000, "partitions": 40,
          "partition_key": "toYYYYMMDD(ts)", "columns": ["user_id", "ts"]}]
    assert table_issues(t)[0]["key"] == "no_sorting_key"
    assert version_support("23.8.1", dt.date(2026, 12, 8))[0]["key"] == "eol_version" and not version_support("26.3.1", dt.date(2026, 12, 8))
    assert security([{"name": "default", "auth": "['no_password']"}], False)[0]["severity"] == "critical"
    r = resilience(t, [], False, 3600, dt.datetime(2026, 12, 8))
    assert [(i["key"], i["severity"]) for i in r] == [("no_replication", "info"), ("no_recent_backup", "info")]
    print("clickhouse_dba self-check ok")


if __name__ == "__main__":
    _selftest()
