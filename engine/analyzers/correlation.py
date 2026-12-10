"""
Deterministic root-cause correlation: identifies groups of currently-open
findings that a known pattern says are likely connected, then has the LLM
(or a template fallback) write ONE synthesized explanation for the group
instead of leaving the DBA to read N separate cards and infer the
connection themselves.

Deliberately rule-based for WHICH findings get grouped (never LLM-decided)
- the LLM's only job here is writing the connecting narrative for a group
the rules already found, not inventing the correlation itself. Keeps this
as trustworthy as everything else in the app, same principle as fix_sql
being deterministic rather than LLM-generated.
"""
from __future__ import annotations

import datetime as dt

from shared.config import AppConfig
from shared.models import Finding, FindingCorrelation
from shared.narrative import generator

_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _by_key(findings: list[Finding], key: str) -> list[Finding]:
    return [f for f in findings if f.finding_key == key or f.finding_key.startswith(key + ":")]


def _db_table_matches(a: Finding, b: Finding) -> bool:
    ra, rb = (a.raw_data or {}), (b.raw_data or {})
    return bool(
        ra.get("database_name") and rb.get("database_name")
        and ra["database_name"] == rb["database_name"]
        and ra.get("table_name") and rb.get("table_name")
        and ra["table_name"] == rb["table_name"]
    )


def _db_matches(a: Finding, b: Finding) -> bool:
    ra, rb = (a.raw_data or {}), (b.raw_data or {})
    return bool(ra.get("database_name")) and ra.get("database_name") == rb.get("database_name")


def _worst_severity(findings: list[Finding]) -> str:
    return min((f.severity for f in findings), key=lambda s: _SEVERITY_ORDER.get(s, 99))


# --- category=query_analysis helpers ---------------------------
# Rules 1-4 above only ever look at category="immediate" findings - query
# analysis findings (engine/analyzers/query_analyzer.py) were never wired
# into correlation at all, so "your CPU is high because of these specific
# queries" never got surfaced even though both pieces of data already sit in
# the same findings table. finding_key formats to parse, from
# query_analyzer.py:
#   query_pattern:{query_hash}:{pattern_key}  - per-query anti-pattern
#   plan_instability:{query_hash}             - one aggregate per query_hash
#   adhoc_storm:{shape_hash}                  - no single query_hash (a group)
# query_hash itself is a hex string (SQL Server's CONVERT(...,1) form,
# "0x...") and pattern_key is always a plain snake_case identifier - neither
# can contain ":", so splitting on ":" is safe and doesn't need raw_data.

def _pattern_key_of(f: Finding) -> str | None:
    if not f.finding_key.startswith("query_pattern:"):
        return None
    parts = f.finding_key.split(":")
    return parts[2] if len(parts) >= 3 else None


def _query_hash_of(f: Finding) -> str | None:
    if f.finding_key.startswith("query_pattern:"):
        parts = f.finding_key.split(":")
        return parts[1] if len(parts) >= 2 else None
    if f.finding_key.startswith("plan_instability:"):
        return f.finding_key.split(":", 1)[1]
    return None


def _short_query_id(query_hash: str) -> str:
    """Same idea as web/src/utils/queryDisplay.ts's shortId() (not imported
    here - this is server-authored narrative text, not UI markup) - just
    enough of the hash to be recognizable without dumping the full ~18-char
    hex string into a sentence."""
    return query_hash[-8:] if len(query_hash) > 8 else query_hash


# Patterns that plausibly burn CPU cycles directly (scans instead of seeks,
# row-by-row execution, functions/casts that block a normal index seek) -
# deliberately a narrower list than "every query_analysis pattern", so this
# rule stays a real signal rather than firing any time high_cpu happens to
# coincide with an unrelated query issue (e.g. select_star or
# insert_without_column_list, which are correctness/maintainability concerns,
# not CPU drivers).
_CPU_HEAVY_PATTERN_KEYS = {
    "scalar_udf_in_predicate",
    "cursor_rbar",
    "non_sargable_predicate",
    "leading_wildcard_like",
    "heap_table_scan",
    "large_index_scan_no_seek",
}

# How many individual query-level findings to pull into one correlation
# group - a busy server could have dozens matching; capping keeps the group
# focused on the worst offenders instead of becoming a dumping ground.
_MAX_QUERIES_PER_GROUP = 5


def _make_baseline(narrative_en: str, narrative_ar: str) -> dict:
    return dict(
        description_en=narrative_en,
        description_ar=narrative_ar,
        recommendation_en="Review these related findings together on the Findings page rather than one at a time.",
        recommendation_ar="راجع هذه النتائج المترابطة معًا في صفحة النتائج بدلاً من التعامل مع كل واحدة على حدة.",
    )


def _detect_groups(findings: list[Finding]) -> list[dict]:
    groups = []

    # Rule 1: high CPU + unconfigured parallelism settings
    cpu_findings = _by_key(findings, "high_cpu")
    parallelism_findings = _by_key(findings, "maxdop_not_configured") + _by_key(findings, "cost_threshold_default")
    if cpu_findings and parallelism_findings:
        groups.append(dict(
            rule_key="cpu_parallelism",
            findings=cpu_findings + parallelism_findings,
            title_en="High CPU may be driven by parallelism configuration",
            title_ar="قد يكون ارتفاع استخدام المعالج ناتجًا عن إعدادات التوازي",
            narrative_en=(
                "High CPU usage is showing up alongside unconfigured parallelism settings "
                "(MAXDOP and/or cost threshold for parallelism). These are commonly connected "
                "- queries going parallel more than necessary can consume disproportionate CPU."
            ),
            narrative_ar=(
                "يظهر ارتفاع استخدام المعالج مصحوبًا بإعدادات توازي (parallelism) غير مضبوطة "
                "(MAXDOP و/أو cost threshold for parallelism). غالبًا ما ترتبط هذه الأمور ببعضها "
                "- الاستعلامات التي تعمل بالتوازي أكثر من اللازم قد تستهلك معالجًا غير متناسب."
            ),
        ))

    # Rule 2: IO latency + log pressure on the SAME database
    io_findings = _by_key(findings, "io_latency_high")
    log_findings = _by_key(findings, "log_used_high") + _by_key(findings, "log_vlf_high")
    for io_f in io_findings:
        matched = [lf for lf in log_findings if _db_matches(io_f, lf)]
        if matched:
            db_name = (io_f.raw_data or {}).get("database_name", "this database")
            groups.append(dict(
                rule_key=f"io_log_pressure:{db_name}",
                findings=[io_f] + matched,
                title_en=f"Storage pressure on '{db_name}' affecting IO and the log together",
                title_ar=f"ضغط على التخزين في '{db_name}' يؤثر على الإدخال/الإخراج والسجل معًا",
                narrative_en=(
                    f"High IO latency and transaction log pressure are both showing up on "
                    f"'{db_name}' at the same time - this points to the underlying storage "
                    "subsystem for this database, rather than two independent problems."
                ),
                narrative_ar=(
                    f"يظهر ارتفاع زمن استجابة الإدخال/الإخراج مع ضغط سجل المعاملات معًا في "
                    f"'{db_name}' في نفس الوقت - وهذا يشير إلى نظام التخزين الأساسي لهذه "
                    "القاعدة، وليس مشكلتين منفصلتين."
                ),
            ))

    # Rule 3: multiple indexing-health issues on the SAME table
    missing_idx = _by_key(findings, "missing_index")
    frag = _by_key(findings, "fragmentation")
    stale = _by_key(findings, "stale_stats")
    seen_tables: set[tuple] = set()
    for mi in missing_idx:
        rd = mi.raw_data or {}
        where = (rd.get("database_name"), rd.get("table_name"))
        if where in seen_tables:
            continue  # one group per table, however many missing-index findings it has
        matched = [f for f in (frag + stale) if _db_table_matches(mi, f)]
        if matched:
            seen_tables.add(where)
            same = [f for f in missing_idx if _db_table_matches(mi, f)]
            table = rd.get("table_name", "this table")
            label = f"{rd['database_name']}.{table}" if rd.get("database_name") else table
            groups.append(dict(
                rule_key=f"table_index_health:{label}",
                findings=same + matched,
                title_en=f"Multiple indexing issues on '{label}'",
                title_ar=f"عدة مشكلات في الفهرسة على '{label}'",
                narrative_en=(
                    f"'{table}' has more than one indexing-related issue at once (missing "
                    "index, fragmentation, and/or stale statistics). Worth a full indexing "
                    "review of this table rather than fixing each finding in isolation."
                ),
                narrative_ar=(
                    f"يعاني الجدول '{table}' من أكثر من مشكلة متعلقة بالفهرسة في آنٍ واحد "
                    "(فهرس مفقود، تجزّؤ، و/أو إحصائيات قديمة). يستحق مراجعة شاملة للفهرسة لهذا "
                    "الجدول بدلاً من معالجة كل نتيجة بمعزل عن الأخرى."
                ),
            ))

    # Rule 4: backup staleness across multiple databases at once - usually one shared cause
    backup_findings = _by_key(findings, "backup_full_stale") + _by_key(findings, "backup_log_stale")
    if len(backup_findings) >= 2:
        dbs = sorted({(f.raw_data or {}).get("database_name", "?") for f in backup_findings})
        db_list = ", ".join(dbs[:5]) + ("..." if len(dbs) > 5 else "")
        groups.append(dict(
            rule_key="backup_systemic",
            findings=backup_findings,
            title_en=f"Backup issues across {len(dbs)} databases - likely one root cause",
            title_ar=f"مشكلات نسخ احتياطي عبر {len(dbs)} قاعدة بيانات - على الأرجح سبب واحد",
            narrative_en=(
                f"Backup staleness is showing up on {len(dbs)} databases at the same time "
                f"({db_list}). When this many databases are affected together, the real cause "
                "is usually one shared thing - a failed backup job, agent, or a storage "
                "location that's full or unreachable - rather than each database independently."
            ),
            narrative_ar=(
                f"يظهر تأخر النسخ الاحتياطي في {len(dbs)} قاعدة بيانات في نفس الوقت ({db_list}). "
                "عندما يتأثر هذا العدد من القواعد معًا، يكون السبب الحقيقي عادةً أمرًا مشتركًا "
                "واحدًا - مهمة نسخ احتياطي فاشلة، أو عامل (agent) معطل، أو موقع تخزين ممتلئ أو "
                "غير متاح - وليس كل قاعدة بيانات على حدة."
            ),
        ))

    # Rule 5: high CPU + specific CPU-heavy queries. Unlike
    # rule 1 (CPU + a SERVER CONFIG setting), this points at the actual
    # queries plausibly responsible, using data query_analyzer.py already
    # collected but never previously connected back to the server-level
    # symptom.
    cpu_findings = _by_key(findings, "high_cpu")
    if cpu_findings:
        cpu_heavy_query_findings = [f for f in findings if _pattern_key_of(f) in _CPU_HEAVY_PATTERN_KEYS]
        if cpu_heavy_query_findings:
            top = sorted(cpu_heavy_query_findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 99))[:_MAX_QUERIES_PER_GROUP]
            groups.append(dict(
                rule_key="cpu_query_patterns",
                findings=cpu_findings + top,
                title_en="High CPU may be driven by specific inefficient queries",
                title_ar="قد يكون ارتفاع استخدام المعالج ناتجًا عن استعلامات غير فعالة محددة",
                narrative_en=(
                    "High CPU usage is showing up alongside queries flagged for CPU-heavy patterns "
                    "(scalar functions in predicates, cursors, non-sargable filters, or scans instead "
                    "of index seeks). These are plausible contributors to the current CPU pressure, "
                    "worth checking before assuming it's purely a capacity/configuration issue."
                ),
                narrative_ar=(
                    "يظهر ارتفاع استخدام المعالج مصحوبًا باستعلامات تم رصدها بأنماط تستهلك المعالج "
                    "بشكل كبير (دوال في شروط WHERE، مؤشرات cursor، عوامل تصفية غير قابلة للاستخدام مع "
                    "الفهارس، أو مسح كامل بدلاً من بحث فهرس). هذه أسباب محتملة للضغط الحالي على "
                    "المعالج، تستحق الفحص قبل افتراض أنها مجرد مشكلة سعة أو إعدادات."
                ),
            ))

    # Rule 6: tempdb under-provisioned (file count vs CPU cores) + queries
    # actually spilling into tempdb - the file-count check alone only says
    # "you have fewer tempdb files than cores," which is a much weaker signal
    # on its own than "...and here are queries actively spilling sorts/hashes
    # into it right now."
    tempdb_file_findings = _by_key(findings, "tempdb_file_count")
    if tempdb_file_findings:
        tempdb_spill_findings = [f for f in findings if _pattern_key_of(f) == "tempdb_spill"]
        if tempdb_spill_findings:
            top = sorted(tempdb_spill_findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 99))[:_MAX_QUERIES_PER_GROUP]
            groups.append(dict(
                rule_key="tempdb_pressure_spilling_queries",
                findings=tempdb_file_findings + top,
                title_en="TempDB is under-provisioned while queries are spilling into it",
                title_ar="قاعدة TempDB غير مزوّدة بما يكفي بينما تنسكب إليها استعلامات",
                narrative_en=(
                    "TempDB has fewer data files than recommended for this server's core count, and "
                    "there are queries currently spilling sorts or hashes into TempDB. Under-provisioned "
                    "TempDB makes any spilling query hurt more than it otherwise would - both are worth "
                    "addressing together rather than treating the file count as a separate housekeeping item."
                ),
                narrative_ar=(
                    "تحتوي TempDB على عدد ملفات بيانات أقل من الموصى به بالنسبة لعدد أنوية المعالج في "
                    "هذا الخادم، وهناك استعلامات تنسكب حاليًا (عمليات فرز أو تجزئة) إلى TempDB. عندما "
                    "تكون TempDB غير مزوّدة بما يكفي، فإن أي استعلام ينسكب إليها يتأثر أكثر مما لو "
                    "كانت مزوّدة بشكل كافٍ - يستحق الأمران المعالجة معًا بدلاً من التعامل مع عدد "
                    "الملفات كبند صيانة منفصل."
                ),
            ))

    # Rule 7: one query with MULTIPLE independent query_analysis signals at
    # once (an anti-pattern AND unstable plan performance) - same-category
    # correlation, but still previously invisible: query_analysis findings
    # never appeared in Root Cause Insights in any form before this rule.
    pattern_findings_by_hash: dict[str, list[Finding]] = {}
    for f in findings:
        if f.finding_key.startswith("query_pattern:"):
            qh = _query_hash_of(f)
            if qh:
                pattern_findings_by_hash.setdefault(qh, []).append(f)

    for inst in (f for f in findings if f.finding_key.startswith("plan_instability:")):
        qh = _query_hash_of(inst)
        matched = pattern_findings_by_hash.get(qh, []) if qh else []
        if not matched:
            continue
        short_id = _short_query_id(qh)
        groups.append(dict(
            rule_key=f"query_compounding_issues:{qh}",
            findings=[inst] + matched,
            title_en=f"Query …{short_id} has multiple compounding issues",
            title_ar=f"الاستعلام …{short_id} يعاني من عدة مشكلات مجتمعة",
            narrative_en=(
                "This query is both flagged for an anti-pattern and shows unstable performance "
                "across separate runs (wide swings in duration, the classic sign of parameter "
                "sniffing). The instability may itself be a symptom of the flagged pattern rather "
                "than a separate, unrelated issue - worth reviewing together."
            ),
            narrative_ar=(
                "هذا الاستعلام مُصنَّف بنمط غير جيد (anti-pattern) وفي الوقت نفسه يُظهر أداءً غير "
                "مستقر عبر عمليات التنفيذ المنفصلة (تفاوت كبير في المدة، وهي العلامة الكلاسيكية على "
                "parameter sniffing). قد يكون عدم الاستقرار في حد ذاته عرَضًا لهذا النمط بدلاً من "
                "مشكلة منفصلة وغير مرتبطة - يستحق مراجعة الأمرين معًا."
            ),
        ))

    return groups


def run(app_cfg: AppConfig, db) -> None:
    """Called from rule_engine.run(), same session, after the flush - so it
    sees findings written earlier in this same cycle."""
    sql_cfg = app_cfg.sql_server

    open_findings = (
        db.query(Finding)
        .filter(Finding.server_name == sql_cfg.name, Finding.status == "open")
        .all()
    )

    groups = _detect_groups(open_findings)

    # Full replace each cycle - a correlation describes the CURRENT set of
    # open findings, not something with its own independent resolve lifecycle.
    db.query(FindingCorrelation).filter(FindingCorrelation.server_name == sql_cfg.name).delete()

    for group in groups:
        baseline = _make_baseline(group["narrative_en"], group["narrative_ar"])
        if app_cfg.llm.enabled:
            texts, source = generator.enhance(
                app_cfg.llm, f"correlation:{group['rule_key']}", baseline,
                context={"related_titles_en": [f.title_en for f in group["findings"]]},
            )
        else:
            texts, source = baseline, "template"

        narrative_en = f"{texts['description_en']} {texts['recommendation_en']}".strip()
        narrative_ar = f"{texts['description_ar']} {texts['recommendation_ar']}".strip()

        db.add(FindingCorrelation(
            server_name=sql_cfg.name,
            rule_key=group["rule_key"],
            severity=_worst_severity(group["findings"]),
            title_en=group["title_en"],
            title_ar=group["title_ar"],
            narrative_en=narrative_en,
            narrative_ar=narrative_ar,
            related_finding_ids=[f.id for f in group["findings"]],
            narrative_source=source,
            generated_at=dt.datetime.utcnow(),
        ))
