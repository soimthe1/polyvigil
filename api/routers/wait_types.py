from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from shared.config import load_config
from shared.models import WaitTypeExplanation
from shared.narrative import generator
from shared.narrative.wait_types_kb import WAIT_TYPE_KB

from api.deps import get_db

router = APIRouter(prefix="/api/wait-types", tags=["wait-types"])


class ExplainRequest(BaseModel):
    wait_types: list[str]


@router.post("/explain")
def explain_wait_types(body: ExplainRequest, db: Session = Depends(get_db)):
    cfg = load_config()
    result: dict[str, dict] = {}

    # De-dup and cap - this endpoint is called with a handful of wait types
    # at a time (whatever's currently showing on Overview), never a bulk list.
    wanted = list(dict.fromkeys(body.wait_types))[:20]

    cached = {
        row.wait_type: row
        for row in db.query(WaitTypeExplanation).filter(WaitTypeExplanation.wait_type.in_(wanted)).all()
    }

    for wait_type in wanted:
        row = cached.get(wait_type)
        if row:
            result[wait_type] = {
                "explanation_en": row.explanation_en,
                "explanation_ar": row.explanation_ar,
                "guidance_en": row.guidance_en,
                "guidance_ar": row.guidance_ar,
                "source": row.narrative_source,
            }
            continue

        # Not cached yet - generate once, store forever. "wait_type" names
        # are a small, universal, closed-ish set, so this is a one-time cost
        # per unique wait type across the app's whole lifetime, not per
        # request or per server.
        baseline = WAIT_TYPE_KB.get(wait_type)
        texts, source = generator.explain_wait_type(cfg.llm, wait_type, baseline)

        new_row = WaitTypeExplanation(
            wait_type=wait_type,
            explanation_en=texts["explanation_en"],
            explanation_ar=texts["explanation_ar"],
            guidance_en=texts["guidance_en"],
            guidance_ar=texts["guidance_ar"],
            narrative_source=source,
        )
        db.add(new_row)
        db.commit()

        result[wait_type] = {**texts, "source": source}

    return result
