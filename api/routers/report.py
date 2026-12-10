"""GET /api/report: the estate report for the printable Report page (shared/report.py)."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from api.deps import get_db
from shared import report

router = APIRouter(prefix="/api/report", tags=["report"])


@router.get("")
def get_report(days: int = 7, db: Session = Depends(get_db)):
    return report.build(db, days)
