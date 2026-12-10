from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from shared.config import load_config
from shared.models import HealthSummary

from api.deps import get_db

router = APIRouter(prefix="/api/health-summary", tags=["health-summary"])


@router.get("")
def get_health_summary(db: Session = Depends(get_db)):
    server_name = load_config().sql_server.name
    row = db.get(HealthSummary, server_name)
    if not row:
        raise HTTPException(status_code=404, detail="No health summary generated yet")
    return {
        "server_name": row.server_name,
        "status": row.status,
        "summary_en": row.summary_en,
        "summary_ar": row.summary_ar,
        "critical_count": row.critical_count,
        "warning_count": row.warning_count,
        "info_count": row.info_count,
        "narrative_source": row.narrative_source,
        "generated_at": row.generated_at.isoformat() if row.generated_at else None,
    }
