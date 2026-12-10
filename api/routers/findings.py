import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from shared.config import load_config
from shared.models import Finding

from api.deps import get_db

router = APIRouter(prefix="/api/findings", tags=["findings"])

_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _severities_at_or_above(min_severity: str) -> list[str]:
    threshold = _SEVERITY_ORDER.get(min_severity, 0)
    return [sev for sev, rank in _SEVERITY_ORDER.items() if rank <= threshold]


def _serialize(f: Finding) -> dict:
    return {
        "id": f.id,
        "server_name": f.server_name,
        "category": f.category,
        "severity": f.severity,
        "finding_key": f.finding_key,
        "title_en": f.title_en,
        "title_ar": f.title_ar,
        "description_en": f.description_en,
        "description_ar": f.description_ar,
        "recommendation_en": f.recommendation_en,
        "recommendation_ar": f.recommendation_ar,
        "metric_value": f.metric_value,
        "metric_unit": f.metric_unit,
        "raw_data": f.raw_data,
        "fix_sql": f.fix_sql,
        "narrative_source": f.narrative_source,
        "status": f.status,
        "detected_at": f.detected_at.isoformat() if f.detected_at else None,
        "last_seen_at": f.last_seen_at.isoformat() if f.last_seen_at else None,
        "resolved_at": f.resolved_at.isoformat() if f.resolved_at else None,
        "alerted_at": f.alerted_at.isoformat() if f.alerted_at else None,
        "acknowledged_at": f.acknowledged_at.isoformat() if f.acknowledged_at else None,
        "baseline_metric_value": f.baseline_metric_value,
        "is_regression": bool(f.is_regression),
        "previous_resolution_at": f.previous_resolution_at.isoformat() if f.previous_resolution_at else None,
    }


@router.get("")
def list_findings(
    category: str | None = None,
    severity: str | None = None,
    status: str = "open",
    server: str | None = None,
    scope: str = "sql",
    db: Session = Depends(get_db),
):
    """scope=all: every database's findings (the estate Findings page). Otherwise the SQL Server
    pages: node telemetry findings only when asked for a server or for category "node"."""
    query = db.query(Finding)
    if server:
        query = query.filter(Finding.server_name == server)
    elif category != "node" and scope != "all":
        query = query.filter(Finding.category != "node")
    if category:
        query = query.filter(Finding.category == category)
    if severity:
        query = query.filter(Finding.severity == severity)
    if status:
        query = query.filter(Finding.status == status)
    rows = query.order_by(Finding.detected_at.desc()).limit(1000).all()
    rows.sort(key=lambda f: _SEVERITY_ORDER.get(f.severity, 99))
    return [_serialize(f) for f in rows]


@router.get("/summary")
def findings_summary(db: Session = Depends(get_db)):
    """Counts by category/severity for open findings - powers the Overview
    cards. Also tallies `with_fix`: how many open findings in that category
    carry a ready-to-run fix_sql script, so the UI can surface "N fixes
    available" right on the summary tile, before anyone opens the category -
    see FindingsSummaryCard.tsx."""
    rows = db.query(Finding).filter(Finding.status == "open", Finding.category != "node").all()
    summary: dict[str, dict[str, int]] = {}
    for f in rows:
        summary.setdefault(f.category, {"critical": 0, "warning": 0, "info": 0, "with_fix": 0})
        summary[f.category][f.severity] = summary[f.category].get(f.severity, 0) + 1
        if f.fix_sql:
            summary[f.category]["with_fix"] = summary[f.category].get("with_fix", 0) + 1
    return summary


@router.get("/unacknowledged-alerts")
def unacknowledged_alerts(db: Session = Depends(get_db)):
    """Powers the in-app alert banner. Uses the SAME severity threshold as
    the email channel (alerts.min_severity) so both channels agree on
    what counts as "alert-worthy" - but tracks its own independent
    acknowledged_at state, so dismissing this in the UI never touches
    whether an email was sent (and vice versa). Returns enabled: false
    (with an empty list) whenever alerts or the in-app channel are turned
    off, so the frontend can just hide the banner without a second config
    round-trip."""
    cfg = load_config()
    alerts_cfg = cfg.alerts
    if not alerts_cfg.enabled or not alerts_cfg.channels.in_app:
        return {"enabled": False, "count": 0, "findings": []}

    severities = _severities_at_or_above(alerts_cfg.min_severity)
    rows = (
        db.query(Finding)
        .filter(
            Finding.status == "open",
            Finding.severity.in_(severities),
            Finding.acknowledged_at.is_(None),
        )
        .order_by(Finding.detected_at.desc())
        .limit(20)
        .all()
    )
    rows.sort(key=lambda f: _SEVERITY_ORDER.get(f.severity, 99))
    return {"enabled": True, "count": len(rows), "findings": [_serialize(f) for f in rows]}


@router.post("/acknowledge-all")
def acknowledge_all(db: Session = Depends(get_db)):
    """Dismisses every currently-unacknowledged alert-worthy finding at
    once - the "Dismiss all" button on the in-app banner. Does NOT resolve
    or otherwise change the finding itself; a dismissed finding still shows
    up everywhere else in the app (Findings page, etc.), it just stops
    appearing in the banner until it re-qualifies (e.g. resolved then
    re-detected, which creates a fresh row with acknowledged_at reset)."""
    cfg = load_config()
    alerts_cfg = cfg.alerts
    severities = _severities_at_or_above(alerts_cfg.min_severity)
    now = dt.datetime.utcnow()

    rows = (
        db.query(Finding)
        .filter(
            Finding.status == "open",
            Finding.severity.in_(severities),
            Finding.acknowledged_at.is_(None),
        )
        .all()
    )
    for f in rows:
        f.acknowledged_at = now
    db.commit()
    return {"acknowledged": len(rows)}


@router.post("/{finding_id}/resolve")
def resolve_finding(finding_id: int, request: Request, db: Session = Depends(get_db)):
    from api.auth import require_role

    require_role(request, "operator")
    finding = db.get(Finding, finding_id)
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found")
    finding.status = "resolved"
    finding.resolved_at = dt.datetime.utcnow()
    db.commit()
    return _serialize(finding)


@router.post("/{finding_id}/acknowledge")
def acknowledge_finding(finding_id: int, db: Session = Depends(get_db)):
    finding = db.get(Finding, finding_id)
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found")
    finding.acknowledged_at = dt.datetime.utcnow()
    db.commit()
    return _serialize(finding)
