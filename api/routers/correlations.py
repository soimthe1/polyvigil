from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from shared.config import load_config
from shared.models import FindingCorrelation

from api.deps import get_db

router = APIRouter(prefix="/api/correlations", tags=["correlations"])

_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _serialize(c: FindingCorrelation) -> dict:
    return {
        "id": c.id,
        "server_name": c.server_name,
        "rule_key": c.rule_key,
        "severity": c.severity,
        "title_en": c.title_en,
        "title_ar": c.title_ar,
        "narrative_en": c.narrative_en,
        "narrative_ar": c.narrative_ar,
        "related_finding_ids": c.related_finding_ids,
        "narrative_source": c.narrative_source,
        "generated_at": c.generated_at.isoformat() if c.generated_at else None,
    }


@router.get("")
def list_correlations(server: str | None = None, scope: str | None = None, db: Session = Depends(get_db)):
    """Default: the SQL Server deep target (unchanged). server=<name>: one database (plus estate-wide groups
    that include it). scope=all: every group, estate-wide ones included."""
    query = db.query(FindingCorrelation)
    if scope != "all":
        name = server or load_config().sql_server.name
        query = query.filter(FindingCorrelation.server_name.in_([name, "estate"] if server else [name]))
    rows = query.all()
    if server:  # an estate group only belongs on this database's page when it involves it
        from shared.models import Finding
        mine = {f.id for f in db.query(Finding.id).filter(Finding.server_name == server, Finding.status == "open")}
        rows = [c for c in rows if c.server_name == server or mine & set(c.related_finding_ids or [])]
    rows.sort(key=lambda c: _SEVERITY_ORDER.get(c.severity, 99))
    return [_serialize(c) for c in rows]
