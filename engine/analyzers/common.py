from __future__ import annotations

import datetime as dt

from sqlalchemy import and_

from shared.json_safe import json_safe
from shared.models import Finding


def upsert_finding(
    db,
    *,
    server_name: str,
    category: str,
    severity: str,
    finding_key: str,
    title_en: str,
    title_ar: str,
    description_en: str,
    description_ar: str,
    recommendation_en: str = "",
    recommendation_ar: str = "",
    metric_value: float | None = None,
    metric_unit: str | None = None,
    raw_data: dict | None = None,
    fix_sql: str | None = None,
    narrative_source: str = "template",
) -> Finding:
    """Creates a finding, or refreshes an already-open one with the same key
    so re-detecting the same issue doesn't spam duplicate rows."""
    now = dt.datetime.utcnow()
    existing = (
        db.query(Finding)
        .filter(
            and_(
                Finding.server_name == server_name,
                Finding.category == category,
                Finding.finding_key == finding_key,
                Finding.status == "open",
            )
        )
        .first()
    )
    if existing:
        existing.severity = severity
        existing.title_en = title_en
        existing.title_ar = title_ar
        existing.description_en = description_en
        existing.description_ar = description_ar
        existing.recommendation_en = recommendation_en
        existing.recommendation_ar = recommendation_ar
        existing.metric_value = metric_value
        existing.metric_unit = metric_unit
        existing.raw_data = json_safe(raw_data) if raw_data is not None else None
        existing.fix_sql = fix_sql
        existing.narrative_source = narrative_source
        existing.last_seen_at = now
        return existing

    # Regression detection: look up the most recent
    # PRIOR row (any status - there's no currently-open one, or we'd have
    # taken the `existing` branch above) sharing this exact finding_key. If
    # it was resolved, this exact issue is coming back after someone thought
    # it was fixed - flag that loudly rather than let it look like a brand
    # new, unrelated finding. A prior row that was never resolved (e.g. one
    # that auto-resolved-then-reopened isn't possible today, but a future
    # status could exist) simply isn't a regression.
    prior = (
        db.query(Finding)
        .filter(
            and_(
                Finding.server_name == server_name,
                Finding.category == category,
                Finding.finding_key == finding_key,
            )
        )
        .order_by(Finding.detected_at.desc())
        .first()
    )
    is_regression = bool(prior and prior.status == "resolved")
    previous_resolution_at = prior.resolved_at if is_regression else None

    finding = Finding(
        server_name=server_name,
        category=category,
        severity=severity,
        finding_key=finding_key,
        title_en=title_en,
        title_ar=title_ar,
        description_en=description_en,
        description_ar=description_ar,
        recommendation_en=recommendation_en,
        recommendation_ar=recommendation_ar,
        metric_value=metric_value,
        metric_unit=metric_unit,
        raw_data=json_safe(raw_data) if raw_data is not None else None,
        fix_sql=fix_sql,
        narrative_source=narrative_source,
        detected_at=now,
        last_seen_at=now,
        # Snapshotted once, here, at creation - never touched again by the
        # `existing` refresh branch above, so it stays a fixed reference
        # point even as metric_value keeps moving on every later refresh.
        baseline_metric_value=metric_value,
        is_regression=is_regression,
        previous_resolution_at=previous_resolution_at,
    )
    db.add(finding)
    return finding


def auto_resolve_stale(
    db,
    *,
    server_name: str,
    category: str,
    active_keys: set[str],
    empty_active_keys_resolves_all: bool = True,
    min_stale_age: dt.timedelta | None = None,
) -> int:
    """Marks any open finding in this category NOT in active_keys as resolved -
    i.e. the underlying condition cleared since the last run.

    empty_active_keys_resolves_all controls what an EMPTY active_keys means,
    and this matters a lot depending on how active_keys was built:
      - True (default, original behavior, unchanged): "no active_keys this
        cycle" is treated as "nothing is wrong right now" - only safe when
        active_keys comes from an EXHAUSTIVE per-cycle scan of every
        possible condition (e.g. rule_engine.py's ~20 DMV-based checks),
        where zero matches really does mean the server is healthy.
      - False: an empty active_keys resolves NOTHING. Required whenever
        active_keys is built from a narrow, rotating SAMPLE rather than an
        exhaustive scan (e.g. query_analyzer.py's top-N query_stats window).
        There, "zero anti-patterns matched in this cycle's sample" does NOT
        mean the rest of the server's thousands of queries are clean - it
        just means this particular narrow slice didn't happen to trip a
        pattern this time. Leaving this True for that caller was silently
        wiping the ENTIRE query-analysis finding list on almost any quiet
        cycle, regardless of finding_key.

    min_stale_age, when given, additionally requires the finding to have
    gone unseen (last_seen_at older than this) for at least that long before
    it's resolved - i.e. absence for several consecutive cycles, not just
    this one. This protects against a query_hash simply
    rotating out of one cycle's top-N sample without being fixed. Leaving it
    None preserves single-cycle resolution, which is correct for exhaustive
    callers like rule_engine.py.
    """
    now = dt.datetime.utcnow()

    if not active_keys and not empty_active_keys_resolves_all:
        return 0

    conditions = [
        Finding.server_name == server_name,
        Finding.category == category,
        Finding.status == "open",
        Finding.finding_key.notin_(active_keys) if active_keys else True,
    ]
    if min_stale_age is not None:
        conditions.append(Finding.last_seen_at <= now - min_stale_age)

    stale = db.query(Finding).filter(and_(*conditions)).all()
    for f in stale:
        f.status = "resolved"
        f.resolved_at = now
    return len(stale)
