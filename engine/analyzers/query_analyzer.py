from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re

from shared.config import AppConfig
from shared.db import session_scope
from shared.models import QuerySample

from engine.connectors import qdrant_client
from shared.narrative import generator
from shared.narrative.fix_sql import build_missing_index_fix_from_plan, build_nolock_removal_fix

from . import plan_analysis, query_patterns
from .common import auto_resolve_stale, upsert_finding

logger = logging.getLogger(__name__)

CATEGORY = "query_analysis"
SLOW_QUERY_MS = 1000          # only bother with Qdrant fallback above this
QDRANT_SCORE_THRESHOLD = 0.30  # cosine similarity floor for a "possible" match

# These two are a correctness/safety-risk pattern, not a performance one - an
# UPDATE/DELETE with no WHERE touches every row in the table regardless of
# how fast it happens to run, so they're always "critical," unlike every
# other pattern below where severity is duration-driven.
_ALWAYS_CRITICAL_KEYS = {"full_table_update_no_where", "full_table_delete_no_where"}

KB_BY_KEY = {item["key"]: item for item in qdrant_client.KNOWLEDGE_BASE}


def run(app_cfg: AppConfig) -> None:
    sql_cfg = app_cfg.sql_server
    qdrant_client.ensure_seeded(app_cfg.storage.qdrant)
    active_keys: set[str] = set()

    with session_scope() as db:
        # Must cover the full gap since this job last ran, not just the last
        # couple of collection cycles - query_analyzer runs on its own,
        # independent schedule (analysis.query_analyzer_interval_seconds,
        # 30 minutes by default) which is normally much LONGER than the
        # collection interval (collection.query_stats_interval_seconds, 5
        # minutes by default). A window of only "2 collection cycles" (the
        # old behavior) meant every QuerySample captured more than ~10
        # minutes before this job's next run was silently never analyzed at
        # all - not resolved, not flagged, just skipped - which could easily
        # look like "query analysis found nothing" on a server that was
        # never actually queried at exactly the right 10-minute window.
        window_start = dt.datetime.utcnow() - dt.timedelta(
            seconds=app_cfg.analysis.query_analyzer_interval_seconds + app_cfg.collection.query_stats_interval_seconds
        )
        rows = (
            db.query(QuerySample)
            .filter(QuerySample.server_name == sql_cfg.name, QuerySample.captured_at >= window_start)
            .order_by(QuerySample.captured_at.desc())
            .all()
        )
        if not rows:
            # Zero QuerySample rows in the whole window means query_stats.py's
            # collection cycle isn't populating data at all (collector
            # failure, DB connectivity gap, etc.) - NOT "the server has no
            # queries." Flag this loudly rather than silently proceeding
            # with an empty sample, which - before stale-age resolution - used
            # to also mean "close every open finding."
            logger.warning(
                "Query analyzer for %s found ZERO QuerySample rows since %s - "
                "query_stats collection may not be running; no findings will be "
                "created or resolved this cycle",
                sql_cfg.name, window_start,
            )

        seen_hashes: set[str] = set()
        latest_samples = []
        for row in rows:
            if row.query_hash in seen_hashes:
                continue
            seen_hashes.add(row.query_hash)
            latest_samples.append(row)

        null_plan_count = sum(1 for s in latest_samples if not s.plan_xml)
        matched_sample_count = 0
        for sample in latest_samples:
            before = len(active_keys)
            _analyze_sample(db, app_cfg, sample, active_keys)
            if len(active_keys) > before:
                matched_sample_count += 1

        # Scope reminder: everything below (and
        # above) only ever looks at QuerySample rows - i.e. SQL that
        # ACTUALLY EXECUTED and was captured by query_stats.collect(). This
        # never crawls sys.procedures/sys.views/sys.objects for code that
        # might run but hasn't - that would be a fundamentally different,
        # much noisier feature. See engine/collectors/query_stats.py.
        adhoc_storm_count = _detect_adhoc_query_storm(db, app_cfg, latest_samples, active_keys)
        plan_instability_count = _detect_plan_instability(db, app_cfg, active_keys)

        # See engine/analyzers/common.py: this
        # active_keys set only reflects whatever query_hash values happened
        # to land in this cycle's narrow top-N sample, NOT an exhaustive
        # scan of every query/proc on the server - so, unlike rule_engine.py,
        # an empty active_keys here must NOT be read as "nothing is wrong"
        # (empty_active_keys_resolves_all=False), and even a genuinely
        # absent finding_key must stay unseen for several consecutive
        # cycles - not just this one - before it's treated as fixed
        # (min_stale_age).
        resolved = auto_resolve_stale(
            db,
            server_name=sql_cfg.name,
            category=CATEGORY,
            active_keys=active_keys,
            empty_active_keys_resolves_all=False,
            min_stale_age=dt.timedelta(days=app_cfg.analysis.query_analysis_stale_after_days),
        )

        logger.info(
            "Query analysis cycle for %s: %d samples in window (%d distinct queries), "
            "%d with no cached execution plan (plan-XML-dependent checks skipped for those), "
            "%d flagged with >=1 anti-pattern, %d ad-hoc/unparameterized storm group(s), "
            "%d plan-instability finding(s), %d finding(s) auto-resolved (unseen >= %d days)",
            sql_cfg.name,
            len(rows),
            len(latest_samples),
            null_plan_count,
            matched_sample_count,
            adhoc_storm_count,
            plan_instability_count,
            resolved,
            app_cfg.analysis.query_analysis_stale_after_days,
        )


def _analyze_sample(db, app_cfg: AppConfig, sample: QuerySample, active_keys: set[str]) -> None:
    sql_cfg = app_cfg.sql_server
    matched = query_patterns.detect(
        sample.sql_text,
        sample.plan_xml,
        scan_row_threshold=app_cfg.analysis.plan_scan_row_threshold,
        lookup_row_threshold=app_cfg.analysis.plan_lookup_row_threshold,
    )

    if not matched and (sample.avg_duration_ms or 0) >= SLOW_QUERY_MS:
        hits = qdrant_client.search_similar(app_cfg.storage.qdrant, sample.sql_text, top_k=1)
        if hits and hits[0].get("score", 0) >= QDRANT_SCORE_THRESHOLD:
            matched = [{"key": hits[0]["key"], "detail_en": "", "detail_ar": "", "node_id": None}]

    # Once per sample, independent of whether any anti-pattern matched -
    # the Hotspot View needs the full operator graph even for a query that
    # turned out clean, so a user can see WHY (e.g. everything's already
    # seeking cleanly against small tables).
    #
    # IMPORTANT: plan_graph must end up a (possibly empty-nodes) DICT here,
    # never None/NULL, whenever this sample WAS actually processed -
    # otherwise the API (api/routers/queries.py's get_query_plan()) and the
    # web UI (PlanHotspotView.tsx) can't tell "not analyzed yet" apart from
    # "analyzed, but this plan genuinely has nothing worth graphing"
    # (build_graph() returns None for either a plan with zero RelOp
    # elements, or one whose real-world XML shape didn't match what this
    # module expects - see plan_analysis.py's HONESTY CAVEAT). Before this
    # fix, both looked identical to a NULL column, and the UI permanently
    # showed "hasn't been analyzed yet - picked up on the next cycle" even
    # though there IS no next cycle that will ever change this row -
    # confirmed happening in practice, not theoretical.
    if sample.plan_xml:
        sample.plan_graph = plan_analysis.build_graph(sample.plan_xml) or {
            "nodes": [],
            "source": "cached_compiled_plan",
        }

    base_severity = "critical" if (sample.avg_duration_ms or 0) > 5000 else "warning"
    preview = " ".join(sample.sql_text.split())[:80]

    for match in matched:
        pattern_key = match["key"]
        kb_entry = KB_BY_KEY.get(pattern_key)
        if not kb_entry:
            continue
        finding_key = f"query_pattern:{sample.query_hash}:{pattern_key}"
        active_keys.add(finding_key)

        severity = "critical" if pattern_key in _ALWAYS_CRITICAL_KEYS else base_severity
        detail_en = match.get("detail_en") or ""
        detail_ar = match.get("detail_ar") or ""
        node_id = match.get("node_id")

        baseline = generator.render_baseline(
            "query_antipattern",
            pattern_title=kb_entry["pattern"],
            fix_en=kb_entry["fix_en"],
            fix_ar=kb_entry["fix_ar"],
            query_preview=preview,
            extra_detail_en=detail_en,
            extra_detail_ar=detail_ar,
        )
        context = {
            "query_hash": sample.query_hash,
            "database": sample.database_name,
            "avg_duration_ms": sample.avg_duration_ms,
            "avg_cpu_ms": sample.avg_cpu_ms,
            "execution_count": sample.execution_count,
            "plan_evidence": detail_en or None,
        }
        texts, source = generator.enhance(app_cfg.llm, "query_antipattern", baseline, context=context)

        # Only these two patterns have a genuinely mechanical, deterministic
        # fix available from what we already captured for this query - see
        # shared/narrative/fix_sql.py for why the rest (SELECT *, scalar
        # UDFs, non-SARGable predicates, implicit conversions, tempdb
        # spills, cursors, unused/duplicate indexes, heap scans, large
        # scans, key lookups, un-parameterized inserts, full-table
        # updates/deletes) don't get one: fixing those correctly requires
        # understanding the query's business intent, which can't be done
        # safely without a human reading it - they still get the
        # plain-language fix_en/fix_ar guidance above, just not a script.
        fix_sql = None
        if pattern_key == "nolock_hint":
            fix_sql = build_nolock_removal_fix(sample.sql_text)
        elif pattern_key == "missing_index":
            fix_sql = build_missing_index_fix_from_plan(sample.plan_xml)

        upsert_finding(
            db,
            server_name=sql_cfg.name,
            category=CATEGORY,
            severity=severity,
            finding_key=finding_key,
            title_en=baseline["title_en"],
            title_ar=baseline["title_ar"],
            description_en=texts["description_en"],
            description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"],
            recommendation_ar=texts["recommendation_ar"],
            metric_value=sample.avg_duration_ms,
            metric_unit="ms",
            raw_data={
                "query_hash": sample.query_hash,
                "database_name": sample.database_name,
                "sql_text": sample.sql_text[:2000],
                "execution_count": sample.execution_count,
                "avg_cpu_ms": sample.avg_cpu_ms,
                "avg_duration_ms": sample.avg_duration_ms,
                "avg_logical_reads": sample.avg_logical_reads,
                # node_id ties this finding to a specific operator in
                # sample.plan_graph - None for text-only patterns (there's
                # no single plan operator responsible) and for missing_index
                # (a plan-level, not operator-level, finding). The web UI's
                # Hotspot View uses this to highlight the exact node.
                "node_id": node_id,
            },
            fix_sql=fix_sql,
            narrative_source=source,
        )


# --- cross-execution / aggregate detectors --------------------------------
# Everything above analyzes ONE captured sample at a time. The two functions
# below instead look ACROSS samples - within one cycle's window, and across
# this server's whole retained history - to catch patterns invisible from
# any single query in isolation. Both are still scoped strictly to SQL that
# actually ran (QuerySample rows).

_LITERAL_RE = re.compile(r"'[^']*'|\b\d+\b")


def _normalize_sql_shape(sql_text: str) -> str:
    """Strips string/numeric literals so structurally-identical ad-hoc
    statements that differ only by literal VALUES collapse to the same
    shape, even though SQL Server gave each one a different query_hash
    (query_hash is computed from the exact text, literals included, for
    anything not using sp_executesql/parameters/forced parameterization)."""
    normalized = _LITERAL_RE.sub("?", sql_text or "")
    return " ".join(normalized.split()).lower()


def _detect_adhoc_query_storm(db, app_cfg: AppConfig, latest_samples: list[QuerySample], active_keys: set[str]) -> int:
    """Flags a group of distinct query_hash values that are really the SAME
    statement, un-parameterized, differing only by literal values. Why this matters: each variant individually is
    too small/rare to rank in a normal top-N query list, so the real
    aggregate cost of "nobody parameterized this" is otherwise invisible."""
    sql_cfg = app_cfg.sql_server
    min_group = app_cfg.analysis.adhoc_storm_min_distinct_hashes

    groups: dict[str, list[QuerySample]] = {}
    for s in latest_samples:
        shape = _normalize_sql_shape(s.sql_text)
        # A very short normalized shape (e.g. "select ?") is too generic to
        # mean anything as a group signal - skip rather than create noise.
        if len(shape) < 20:
            continue
        groups.setdefault(shape, []).append(s)

    flagged = 0
    for shape, samples in groups.items():
        distinct_hashes = {s.query_hash for s in samples}
        if len(distinct_hashes) < min_group:
            continue
        flagged += 1

        shape_hash = hashlib.sha1(shape.encode("utf-8")).hexdigest()[:16]
        finding_key = f"adhoc_storm:{shape_hash}"
        active_keys.add(finding_key)

        total_executions = sum(s.execution_count or 0 for s in samples)
        total_cpu_ms = sum(s.total_cpu_ms or 0 for s in samples)
        preview = " ".join(samples[0].sql_text.split())[:120]

        baseline = generator.render_baseline(
            "query_adhoc_storm",
            distinct_variant_count=len(distinct_hashes),
            total_executions=total_executions,
            total_cpu_ms=total_cpu_ms,
            query_preview=preview,
        )
        context = {
            "distinct_variant_count": len(distinct_hashes),
            "total_executions": total_executions,
            "total_cpu_ms": total_cpu_ms,
            "sample_query_hashes": sorted(distinct_hashes)[:10],
        }
        texts, source = generator.enhance(app_cfg.llm, "query_adhoc_storm", baseline, context=context)

        upsert_finding(
            db,
            server_name=sql_cfg.name,
            category=CATEGORY,
            severity="warning",
            finding_key=finding_key,
            title_en=baseline["title_en"],
            title_ar=baseline["title_ar"],
            description_en=texts["description_en"],
            description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"],
            recommendation_ar=texts["recommendation_ar"],
            metric_value=float(len(distinct_hashes)),
            metric_unit="variants",
            raw_data={
                "normalized_shape_preview": preview,
                "distinct_query_hashes": sorted(distinct_hashes)[:25],
                "total_executions": total_executions,
                "total_cpu_ms": total_cpu_ms,
            },
            narrative_source=source,
        )
    return flagged


def _detect_plan_instability(db, app_cfg: AppConfig, active_keys: set[str]) -> int:
    """Flags a query_hash whose avg_duration_ms swings wildly across
    separate captures over the last several days - the classic signature of
    parameter sniffing (a plan optimized for one parameter value performing
    badly for another). Uses QuerySample history directly, independent of
    this cycle's short window."""
    sql_cfg = app_cfg.sql_server
    lookback_days = min(
        app_cfg.analysis.plan_instability_lookback_days,
        app_cfg.maintenance.query_samples_retention_days,
    )
    since = dt.datetime.utcnow() - dt.timedelta(days=lookback_days)
    rows = (
        db.query(QuerySample)
        .filter(QuerySample.server_name == sql_cfg.name, QuerySample.captured_at >= since)
        .all()
    )

    by_hash: dict[str, list[QuerySample]] = {}
    for r in rows:
        if r.avg_duration_ms is None:
            continue
        by_hash.setdefault(r.query_hash, []).append(r)

    ratio_threshold = app_cfg.analysis.plan_instability_ratio_threshold
    flagged = 0
    for query_hash, samples in by_hash.items():
        if len(samples) < 3:
            continue  # need several captures to distinguish real instability from one-off noise

        durations = [s.avg_duration_ms for s in samples]
        lo, hi = min(durations), max(durations)
        if lo <= 0:
            continue
        # Floor guard: ignore sub-50ms baselines - a jump from 2ms to 40ms
        # is a 20x ratio but operationally meaningless; this only matters
        # once the FAST end is already something a user would notice.
        if lo < 50:
            continue
        ratio = hi / lo
        if ratio < ratio_threshold:
            continue
        flagged += 1

        finding_key = f"plan_instability:{query_hash}"
        active_keys.add(finding_key)
        latest = max(samples, key=lambda s: s.captured_at)
        preview = " ".join(latest.sql_text.split())[:120]

        baseline = generator.render_baseline(
            "query_plan_instability",
            min_duration_ms=lo,
            max_duration_ms=hi,
            ratio=ratio,
            sample_count=len(samples),
            query_preview=preview,
        )
        context = {
            "query_hash": query_hash,
            "min_duration_ms": lo,
            "max_duration_ms": hi,
            "ratio": round(ratio, 1),
            "sample_count": len(samples),
            "lookback_days": lookback_days,
        }
        texts, source = generator.enhance(app_cfg.llm, "query_plan_instability", baseline, context=context)

        upsert_finding(
            db,
            server_name=sql_cfg.name,
            category=CATEGORY,
            severity="warning",
            finding_key=finding_key,
            title_en=baseline["title_en"],
            title_ar=baseline["title_ar"],
            description_en=texts["description_en"],
            description_ar=texts["description_ar"],
            recommendation_en=texts["recommendation_en"],
            recommendation_ar=texts["recommendation_ar"],
            metric_value=round(ratio, 1),
            metric_unit="x variance",
            raw_data={
                "query_hash": query_hash,
                "min_duration_ms": lo,
                "max_duration_ms": hi,
                "sample_count": len(samples),
                "lookback_days": lookback_days,
            },
            narrative_source=source,
        )
    return flagged
