"""DBA advice for InfluxDB 3 queries, from the query text and the server's own measurements
(system.queries). Deterministic: every rule is a pattern with a fixed, bilingual explanation, so the
advice never depends on the AI. Pure functions; the probe feeds them, tests call them directly.

InfluxDB 3 stores each table as Parquet files partitioned by time, column by column. So the two things
that decide a query's cost are: how much TIME it covers (files opened) and how many COLUMNS it reads.
"""
from __future__ import annotations

import datetime as dt
import re

# Queries from monitoring tools (this app, the explorer) about the server itself: not the users' workload.
_INTERNAL = re.compile(r"\b(information_schema|system\.\w+)\b", re.I)
_TIME_FILTER = re.compile(r'\bwhere\b.*?"?\btime\b"?\s*(>=|>|<=|<|=|between)', re.I | re.S)
_TIME_FROM = re.compile(r'"?\btime\b"?\s*>=?\s*(?:timestamp\s*)?\'(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?)', re.I)
_NOW_MINUS = re.compile(r"now\(\)\s*-\s*interval\s*'(\d+)\s*(second|minute|hour|day|week)s?'", re.I)
_AGGREGATE = re.compile(r"\b(date_bin|date_bin_gapfill|avg|sum|count|min|max|mean|percentile|approx_\w+)\s*\(", re.I)
_LITERALS = re.compile(r"'[^']*'|\b\d+(\.\d+)?\b")

MEMORY_HEAVY = 256 * 1024 * 1024
WIDE_DAYS = 7
REPEATS = 5

# key: (severity, title_en, title_ar, why+fix_en, why+fix_ar)
RULES = {
    "no_time_filter": ("warning", "No time filter", "بلا مرشح زمني",
                       "Without a time condition InfluxDB opens every file of the table, so the query slows down as data grows. "
                       "Add WHERE time >= now() - INTERVAL '1 hour' (or the range you need).",
                       "بدون شرط زمني يفتح InfluxDB كل ملفات الجدول، فيتباطأ الاستعلام مع نمو البيانات. "
                       "أضف WHERE time >= now() - INTERVAL '1 hour' (أو النطاق الذي تحتاجه)."),
    "select_star": ("info", "Reads every column", "يقرأ كل الأعمدة",
                    "SELECT * reads all columns; InfluxDB stores columns separately, so naming only the fields and tags you use reads less.",
                    "SELECT * يقرأ كل الأعمدة؛ يخزن InfluxDB الأعمدة منفصلة، لذا فإن ذكر الحقول والوسوم المطلوبة فقط يقرأ أقل."),
    "wide_range": ("warning", "Very wide time range", "نطاق زمني واسع جدًا",
                   "The query covers more than a week of raw points. Aggregate with date_bin() over larger buckets, "
                   "or keep a downsampled table for long ranges.",
                   "يغطي الاستعلام أكثر من أسبوع من النقاط الخام. اجمعها بـ date_bin() على فترات أكبر، "
                   "أو احتفظ بجدول مُلخَّص للنطاقات الطويلة."),
    "order_no_limit": ("info", "Sorts everything", "يرتب كل النتائج",
                       "ORDER BY without LIMIT sorts the whole result in memory. Add a LIMIT if you only show the first rows.",
                       "ORDER BY بدون LIMIT يرتب كل النتائج في الذاكرة. أضف LIMIT إن كنت تعرض أول الصفوف فقط."),
    "regex_filter": ("info", "Pattern match on values", "مطابقة نمط على القيم",
                     "Regular expressions and LIKE '%...' cannot use pruning and check every row. Prefer = or IN on tag values.",
                     "التعابير النمطية و LIKE '%...' لا تستفيد من الاستبعاد وتفحص كل صف. فضّل = أو IN على قيم الوسوم."),
    "memory_heavy": ("warning", "Uses a lot of memory", "يستهلك ذاكرة كبيرة",
                     "This query held more than 256 MB. Narrow the time range, aggregate earlier, or select fewer columns; "
                     "several at once can exhaust the server.",
                     "استهلك هذا الاستعلام أكثر من 256 MB. ضيّق النطاق الزمني أو اجمع مبكرًا أو اختر أعمدة أقل؛ "
                     "تشغيل عدة استعلامات منها معًا قد يستنفد الخادم."),
    "use_last_cache": ("info", "Latest value: use the Last Value Cache", "آخر قيمة: استخدم Last Value Cache",
                       "Reading the newest point per series is what InfluxDB 3's Last Value Cache answers from memory in "
                       "milliseconds. Create one (influxdb3 create last_cache) and query it with last_cache('table').",
                       "قراءة أحدث نقطة لكل سلسلة هي ما يجيب عنه Last Value Cache في InfluxDB 3 من الذاكرة خلال أجزاء من الثانية. "
                       "أنشئه (influxdb3 create last_cache) واستعلم عبر last_cache('table')."),
    "use_distinct_cache": ("info", "Tag values: use the Distinct Value Cache", "قيم الوسوم: استخدم Distinct Value Cache",
                           "Listing distinct tag values (for drop-downs) scans the table each time. The Distinct Value Cache "
                           "keeps them in memory: influxdb3 create distinct_cache, then distinct_cache('table').",
                           "سرد قيم الوسوم المميزة (للقوائم) يفحص الجدول في كل مرة. Distinct Value Cache يحفظها في الذاكرة: "
                           "influxdb3 create distinct_cache ثم distinct_cache('table')."),
    "repeated": ("info", "Same query, run again and again", "الاستعلام نفسه يتكرر",
                 "The same query shape ran many times recently - usually a dashboard refreshing. Slow the refresh, share "
                 "one panel query, or serve it from a cache.",
                 "شكل الاستعلام نفسه تكرر كثيرًا مؤخرًا - غالبًا لوحة تتحدث تلقائيًا. أبطئ التحديث أو وحّد الاستعلام أو قدّمه من ذاكرة مؤقتة."),
    "failed": ("warning", "Query failed", "فشل الاستعلام",
               "The server rejected or aborted this query. Check its syntax, the table and column names, and the memory limit.",
               "رفض الخادم هذا الاستعلام أو أوقفه. افحص صياغته وأسماء الجداول والأعمدة وحد الذاكرة."),
}


def is_internal(text: str) -> bool:
    return bool(_INTERNAL.search(text or ""))


def shape(text: str) -> str:
    """Query text with literals removed, so the same dashboard query with new times groups together."""
    return re.sub(r"\s+", " ", _LITERALS.sub("?", text or "")).strip().lower()


def _range_days(text: str, issued: dt.datetime | None) -> float | None:
    m = _NOW_MINUS.search(text)
    if m:
        per = {"second": 1 / 86400, "minute": 1 / 1440, "hour": 1 / 24, "day": 1, "week": 7}[m.group(2).lower()]
        return int(m.group(1)) * per
    m = _TIME_FROM.search(text)
    if m and issued:
        try:
            start = dt.datetime.fromisoformat(m.group(1).replace(" ", "T"))
            return (issued.replace(tzinfo=None) - start).total_seconds() / 86400
        except ValueError:
            return None
    return None


def advise(text: str, success: bool | None = True, memory_bytes: float | None = None,
           issued: dt.datetime | None = None) -> list[str]:
    """Rule keys that apply to one query (empty for monitoring queries)."""
    if not text or is_internal(text):
        return []
    t = text.lower()
    keys = []
    if success is False:
        keys.append("failed")
    has_from = re.search(r"\bfrom\b", t) is not None
    if has_from and not _TIME_FILTER.search(text):
        keys.append("no_time_filter")
    if re.search(r"select\s+\*", t):
        keys.append("select_star")
    days = _range_days(text, issued)
    if days is not None and days > WIDE_DAYS and not _AGGREGATE.search(text):
        keys.append("wide_range")
    if "order by" in t and not re.search(r"\blimit\s+\d+", t) and not _AGGREGATE.search(text):
        keys.append("order_no_limit")
    if re.search(r"\s~\*?\s|regexp_like|like\s+'%", t):
        keys.append("regex_filter")
    if memory_bytes and memory_bytes > MEMORY_HEAVY:
        keys.append("memory_heavy")
    if re.search(r"order\s+by\s+\"?time\"?\s+desc\s+limit\s+1\b", t) and "last_cache(" not in t:
        keys.append("use_last_cache")
    if re.search(r"select\s+distinct\b", t) and "distinct_cache(" not in t:
        keys.append("use_distinct_cache")
    return keys


def summarize(queries: list[dict]) -> tuple[list[dict], list[dict]]:
    """queries: [{text, ms, memory_bytes, success, at}] (recent, any order).
    Returns (shapes, patterns):
      shapes   - one row per query shape, slowest first: example text, runs, avg/max ms, advice keys;
      patterns - one row per rule that fired: key, how many shapes, an example (for findings)."""
    groups: dict[str, dict] = {}
    for q in queries:
        if is_internal(q.get("text", "")):
            continue
        g = groups.setdefault(shape(q["text"]), {"text": q["text"], "runs": 0, "ms": [], "failed": 0,
                                                 "memory_bytes": 0, "at": q.get("at"), "advice": set()})
        g["runs"] += 1
        if q.get("ms") is not None:
            g["ms"].append(q["ms"])
        if q.get("success") is False:
            g["failed"] += 1
        g["memory_bytes"] = max(g["memory_bytes"], q.get("memory_bytes") or 0)
        issued = None
        if q.get("at"):
            try:
                issued = dt.datetime.fromisoformat(str(q["at"])[:26])
            except ValueError:
                pass
        g["advice"].update(advise(q["text"], q.get("success"), q.get("memory_bytes"), issued))
    shapes = []
    for g in groups.values():
        if g["runs"] >= REPEATS:
            g["advice"].add("repeated")
        ms = g.pop("ms")
        shapes.append({**g, "advice": sorted(g["advice"], key=list(RULES).index),
                       "avg_ms": round(sum(ms) / len(ms), 1) if ms else None, "max_ms": max(ms) if ms else None})
    shapes.sort(key=lambda s: -(s["max_ms"] or 0))
    patterns = []
    for key in RULES:
        hits = [s for s in shapes if key in s["advice"]]
        if hits:
            worst = max(hits, key=lambda s: s["max_ms"] or 0)
            patterns.append({"key": key, "shapes": len(hits), "example": worst["text"][:300], "max_ms": worst["max_ms"]})
    return shapes, patterns


if __name__ == "__main__":
    now = dt.datetime(2026, 12, 7, 12, 0)
    assert advise("SELECT * FROM cpu") == ["no_time_filter", "select_star"]
    assert advise("SELECT count(*) FROM information_schema.tables") == []
    assert "wide_range" in advise("SELECT host, usage FROM cpu WHERE time >= '2026-11-01T00:00:00'", issued=now)
    assert advise("SELECT avg(usage) FROM cpu WHERE time >= now() - INTERVAL '30 days'") == []  # aggregated: fine
    assert "use_last_cache" in advise("SELECT usage FROM cpu WHERE time > now() - INTERVAL '1 hour' ORDER BY time DESC LIMIT 1")
    assert "failed" in advise("SELEC x", success=False)
    s, p = summarize([{"text": f"SELECT a FROM t WHERE time >= '2026-12-07T0{i}:00:00'", "ms": i, "at": None} for i in range(6)])
    assert len(s) == 1 and s[0]["runs"] == 6 and "repeated" in s[0]["advice"] and p[0]["key"] == "repeated"
    print("ok")
