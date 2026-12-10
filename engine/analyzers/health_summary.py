"""
The single plain-language verdict shown at the top of Overview - built from
whatever findings currently exist across ALL categories (immediate, 1-3mo,
3-6mo, query analysis), not a raw metric dump. This is the "for dummies"
layer: one paragraph, one color, nothing to interpret yourself.

Called at the end of rule_engine.run() (not on its own schedule) so it
always reflects the very latest write to the findings table, in the same
transaction.
"""
from __future__ import annotations

import datetime as dt

from shared.config import AppConfig
from shared.models import Finding, HealthSummary

from shared.narrative import generator


def _build_baseline(status: str, critical: list[Finding], warning: list[Finding]) -> dict:
    """Deliberately does NOT state the total count here - the LLM has shown
    it will restate a count unreliably (e.g. counting the few example titles
    shown rather than the true total), so the count is instead built as a
    separate, code-only sentence in compute_and_store() that never passes
    through the model at all."""
    if status == "critical":
        top = critical[:3]
        titles_en = "; ".join(f.title_en for f in top)
        titles_ar = "؛ ".join(f.title_ar for f in top)
        return dict(
            description_en=f"Some of the top issues: {titles_en}.",
            description_ar=f"من أبرز هذه المشكلات: {titles_ar}.",
            recommendation_en="Open the Findings page and resolve the critical items first - everything else can wait.",
            recommendation_ar="افتح صفحة النتائج وعالج المشكلات الحرجة أولاً - يمكن تأجيل أي أمر آخر.",
        )
    if status == "warning":
        top = warning[:3]
        titles_en = "; ".join(f.title_en for f in top)
        titles_ar = "؛ ".join(f.title_ar for f in top)
        return dict(
            description_en=f"No critical issues right now. Some of the top warnings: {titles_en}.",
            description_ar=f"لا توجد مشكلات حرجة حاليًا. من أبرز التحذيرات: {titles_ar}.",
            recommendation_en="Review the Findings page and plan fixes for these soon.",
            recommendation_ar="راجع صفحة النتائج وخطط لمعالجة هذه الأمور قريبًا.",
        )
    return dict(
        description_en="Everything is healthy right now.",
        description_ar="كل شيء سليم حاليًا.",
        recommendation_en="No action required.",
        recommendation_ar="لا حاجة لاتخاذ أي إجراء.",
    )


def compute_and_store(app_cfg: AppConfig, db) -> None:
    sql_cfg = app_cfg.sql_server

    open_findings = (
        db.query(Finding)
        .filter(Finding.server_name == sql_cfg.name, Finding.status == "open")
        .all()
    )
    critical = sorted([f for f in open_findings if f.severity == "critical"], key=lambda f: f.detected_at)
    warning = sorted([f for f in open_findings if f.severity == "warning"], key=lambda f: f.detected_at)
    info = [f for f in open_findings if f.severity == "info"]

    status = "critical" if critical else ("warning" if warning else "healthy")
    baseline = _build_baseline(status, critical, warning)

    if status == "healthy":
        # Nothing to enhance - "all clear" doesn't need LLM polish.
        texts, source = baseline, "template"
    else:
        context = {
            "status": status,
            "critical_titles": [f.title_en for f in critical[:5]],
            "warning_titles": [f.title_en for f in warning[:5]],
            "critical_count": len(critical),
            "warning_count": len(warning),
        }
        texts, source = generator.enhance(app_cfg.llm, "overall_health_summary", baseline, context=context)

    # The exact count is ALWAYS stated by us, never the model - built here,
    # never sent to or received from the LLM, so it can't be miscounted.
    if status == "critical":
        count_en = f"{len(critical)} critical issue(s) need attention right now."
        count_ar = f"يوجد {len(critical)} مشكلة حرجة تحتاج إلى معالجة فورية."
    elif status == "warning":
        count_en = f"{len(warning)} warning(s) need attention soon."
        count_ar = f"يوجد {len(warning)} تحذير يحتاج إلى معالجة قريبًا."
    else:
        count_en = ""
        count_ar = ""

    summary_en = " ".join(filter(None, [count_en, texts["description_en"], texts["recommendation_en"]])).strip()
    summary_ar = " ".join(filter(None, [count_ar, texts["description_ar"], texts["recommendation_ar"]])).strip()

    row = db.get(HealthSummary, sql_cfg.name)
    if row is None:
        row = HealthSummary(server_name=sql_cfg.name)
        db.add(row)

    row.status = status
    row.summary_en = summary_en
    row.summary_ar = summary_ar
    row.critical_count = len(critical)
    row.warning_count = len(warning)
    row.info_count = len(info)
    row.narrative_source = source
    row.generated_at = dt.datetime.utcnow()
