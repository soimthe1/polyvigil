import datetime as dt
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from shared.config import load_config
from shared.models import Finding, QuerySample
from shared.narrative import generator

from api.deps import get_db

router = APIRouter(prefix="/api/queries", tags=["queries"])

logger = logging.getLogger(__name__)


def _serialize_sample(r: QuerySample) -> dict:
    return {
        "query_hash": r.query_hash,
        "database_name": r.database_name,
        "sql_text": r.sql_text,
        "execution_count": r.execution_count,
        "avg_cpu_ms": r.avg_cpu_ms,
        "avg_duration_ms": r.avg_duration_ms,
        "avg_logical_reads": r.avg_logical_reads,
        # Cumulative CPU time since this plan was cached (sys.dm_exec_query_stats.
        # total_worker_time - see engine/collectors/query_stats.py), NOT a
        # per-cycle delta. Exposed so the frontend can rank/label "impact"
        # honestly - a query that's individually cheap but runs constantly can
        # cost the server more overall than a rare, slow one.
        "total_cpu_ms": r.total_cpu_ms,
        "captured_at": r.captured_at.isoformat() if r.captured_at else None,
    }


@router.get("")
def list_recent_queries(limit: int = 50, db: Session = Depends(get_db)):
    """Browsing list for the Query Analysis page - biased towards recent
    execution activity (top 500 most-recently-captured samples, deduped to
    `limit` distinct queries), NOT every query that's ever been captured.

    That recency bias creates a real gap the Overview page's findings
    summary tile doesn't have: `GET /api/findings/summary` counts EVERY
    open finding regardless of when its query last executed, while this
    endpoint's window is much narrower in practice - at typical capture
    volume (~7k QuerySample rows/day),
    500 rows covers under 2 hours of wall-clock history. A query that
    tripped a critical finding hours or days ago and simply hasn't run
    again since (a rare batch job, something that stopped being called)
    drops out of this narrow window long before its finding is stale
    enough to auto-resolve (analysis.query_analysis_stale_after_days,
    3 days by default) - so the Overview tile's count and this page's
    contents silently diverged: "critical: 3" but nothing shown. Confirmed
    happening in practice, not theoretical.

    Fix: after building the normal recency-based page, ALSO guarantee a row
    exists for every query_hash referenced by a currently-open
    category=query_analysis finding (query.raw_data.query_hash - see
    engine/analyzers/query_analyzer.py's _analyze_sample(), the only
    detector in that file that produces severity="critical" and always
    stamps this field), fetching just that one query's latest sample if
    it isn't already present. These are appended past `limit` - they are
    exactly the ones a DBA opened this page looking for, so they must
    never be silently dropped by the recency cap. The frontend's own
    worst-severity-first sort (QueryAnalysis.tsx) then surfaces them at
    the top of the list regardless of where they land here.

    NOTE: `_detect_adhoc_query_storm()`'s findings deliberately have no
    single `query_hash` in raw_data (they group MANY distinct hashes - see
    that function's docstring) and are never severity="critical", so they
    are correctly not part of this guarantee - they're a known, separate
    display gap (such a finding never highlights any one query row) that's
    out of scope for this fix; flag it if it becomes a problem in
    practice."""
    rows = (
        db.query(QuerySample)
        .order_by(QuerySample.captured_at.desc())
        .limit(500)
        .all()
    )
    seen: set[str] = set()
    result = []
    for r in rows:
        if r.query_hash in seen:
            continue
        seen.add(r.query_hash)
        result.append(_serialize_sample(r))
        if len(result) >= limit:
            break

    open_findings = (
        db.query(Finding)
        .filter(Finding.category == "query_analysis", Finding.status == "open")
        .all()
    )
    missing_hashes = {
        f.raw_data["query_hash"]
        for f in open_findings
        if f.raw_data and f.raw_data.get("query_hash") and f.raw_data["query_hash"] not in seen
    }
    for query_hash in missing_hashes:
        sample = (
            db.query(QuerySample)
            .filter(QuerySample.query_hash == query_hash)
            .order_by(QuerySample.captured_at.desc())
            .first()
        )
        if sample is None:
            # The finding is open but every one of its QuerySample rows has
            # since been purged by retention - shouldn't normally happen
            # (query_samples_retention_days, 14 by default, comfortably
            # outlives query_analysis_stale_after_days, 3 by default), but
            # there's nothing displayable without a sample, so skip rather
            # than error - log it, since an open finding with zero
            # supporting evidence left is itself worth knowing about.
            logger.warning(
                "Open query_analysis finding references query_hash=%s with no remaining QuerySample row",
                query_hash,
            )
            continue
        seen.add(query_hash)
        result.append(_serialize_sample(sample))

    return result


@router.get("/{query_hash}/samples-debug")
def debug_query_samples(query_hash: str, db: Session = Depends(get_db)):
    """TEMPORARY diagnostic endpoint - added solely to root-cause why
    get_query_plan() still reports pending_analysis for query hashes whose
    findings.last_seen_at has clearly just been updated by a query_analyzer
    cycle. Returns raw per-row ground truth for every QuerySample matching
    query_hash, newest first, so we can see directly whether plan_graph is
    actually NULL in the DB or whether the /plan endpoint's query is wrong.
    REMOVE once the real root cause is found and fixed - not meant to ship."""
    rows = (
        db.query(QuerySample)
        .filter(QuerySample.query_hash == query_hash)
        .order_by(QuerySample.captured_at.desc())
        .limit(20)
        .all()
    )
    return {
        "query_hash": query_hash,
        "row_count": len(rows),
        "rows": [
            {
                "id": r.id,
                "captured_at": r.captured_at.isoformat() if r.captured_at else None,
                "plan_xml_is_null": r.plan_xml is None,
                "plan_xml_len": len(r.plan_xml) if r.plan_xml else 0,
                "plan_graph_is_null": r.plan_graph is None,
                "plan_graph_raw": r.plan_graph,
            }
            for r in rows
        ],
    }


@router.get("/{query_hash}/plan")
def get_query_plan(query_hash: str, db: Session = Depends(get_db)):
    """Powers the web UI's Execution Plan Hotspot View. Returns the
    simplified operator graph engine/analyzers/plan_analysis.py's
    build_graph() already parsed out of this query's most recent captured
    plan and stored on QuerySample.plan_graph
    - never re-parses the raw plan XML on every request. The UI joins these
    nodes against /api/findings?category=query_analysis findings whose
    raw_data.query_hash matches this query and raw_data.node_id matches a
    node here, to know which operator(s) to highlight.

    `available: false` distinguishes two very different reasons there's no
    graph to show, so the UI can say something useful instead of a generic
    empty state:
      - "no_cached_plan": this query's cached plan_xml was NULL when
        captured (evicted from the plan cache before capture, a natively
        compiled proc, etc.) - there was never anything to parse.
      - "pending_analysis": no sample of this query has EVER been analyzed
        yet - query_analyzer.py (which runs on its own, slower schedule -
        analysis.query_analyzer_interval_seconds, 30 min by default)
        genuinely hasn't gotten to it.

    IMPORTANT #1: "the parse produced no graphable nodes" is deliberately
    NOT one of the reasons above, even though it also leaves nothing to
    show - that case must come back as `available: true, nodes: []`, not
    `pending_analysis`, because there IS no future cycle that will ever
    change it (this exact QuerySample row was already looked at and truly
    has nothing worth graphing). engine/analyzers/query_analyzer.py's
    _analyze_sample() is responsible for that distinction: it always
    stores a dict (even `{"nodes": [], ...}`) once a sample has actually
    been processed, and only ever leaves QuerySample.plan_graph as SQL NULL
    when it hasn't been touched at all yet.

    IMPORTANT #2, found in production right after IMPORTANT #1
    shipped: this endpoint used to always fetch the SINGLE newest
    QuerySample row for query_hash (order by captured_at desc, first()),
    full stop. That's wrong for any query that keeps executing regularly -
    query_stats.collect() captures a brand new row for it every collection
    cycle (collection.query_stats_interval_seconds, 5 min by default),
    which is normally MORE frequent than query_analyzer's own cycle, so
    there is almost always a "newest" row that query_analyzer hasn't
    reached yet even though it fully analyzed an OLDER row of the exact
    same query moments earlier (that's how the query_analysis finding got
    created in the first place - confirmed live: a finding's detected_at
    was several minutes before the newest sample's captured_at, and the
    endpoint still reported pending_analysis for a query that unquestionably
    HAD an analyzed plan sitting right there in the table). A frequently-
    executing query could therefore show "pending" forever, no matter how
    long query_analyzer runs for. Fix: prefer the most recent ANALYZED
    sample (plan_graph is not NULL) over the most recent sample outright -
    only fall through to the two `available: false` reasons above when
    NO sample of this query_hash has ever been analyzed at all.
    """
    analyzed_sample = (
        db.query(QuerySample)
        .filter(QuerySample.query_hash == query_hash, QuerySample.plan_graph.isnot(None))
        .order_by(QuerySample.captured_at.desc())
        .first()
    )
    if analyzed_sample:
        return {
            "available": True,
            "reason": None,
            "nodes": analyzed_sample.plan_graph.get("nodes", []),
            "source": analyzed_sample.plan_graph.get("source", "cached_compiled_plan"),
            "captured_at": analyzed_sample.captured_at.isoformat() if analyzed_sample.captured_at else None,
        }

    # No analyzed sample exists yet for this query_hash at all - fall back
    # to the newest raw capture just to report WHY (no plan ever captured,
    # vs genuinely still waiting on the first analysis pass).
    sample = (
        db.query(QuerySample)
        .filter(QuerySample.query_hash == query_hash)
        .order_by(QuerySample.captured_at.desc())
        .first()
    )
    if not sample:
        raise HTTPException(status_code=404, detail="Query not found")

    return {
        "available": False,
        "reason": "no_cached_plan" if not sample.plan_xml else "pending_analysis",
        "nodes": [],
        "source": None,
        "captured_at": sample.captured_at.isoformat() if sample.captured_at else None,
    }


class ExplainQueryRequest(BaseModel):
    lang: str = "en"


@router.post("/{query_hash}/explain")
def explain_query(query_hash: str, body: ExplainQueryRequest, db: Session = Depends(get_db)):
    """On-demand "explain this query" AI action - deliberately NOT auto-fetched
    when a query is opened (see QueryDetailDrawer.tsx), so opening the drawer
    never itself triggers an LLM call. This is the second legitimate exception
    to this app's "always template-first" convention (the first being
    /api/ask's answer_question()) - a free-form explanation of what a specific
    query's plan/stats mean genuinely needs the model, and there's no
    deterministic template that could stand in for it. See
    shared/narrative/generator.py's explain_query() for the honest
    "unavailable" fallback when the LLM can't be reached.

    Unlike /api/ask, this is grounded in ONE query's own real data (its SQL
    text, its latest captured stats, and its own open query_analysis
    findings) rather than the whole server's current state - a narrower,
    more specific context the generic /api/ask endpoint has no access to."""
    cfg = load_config()

    sample = (
        db.query(QuerySample)
        .filter(QuerySample.query_hash == query_hash)
        .order_by(QuerySample.captured_at.desc())
        .first()
    )
    if not sample:
        raise HTTPException(status_code=404, detail="Query not found")

    findings = (
        db.query(Finding)
        .filter(
            Finding.category == "query_analysis",
            Finding.status == "open",
            Finding.raw_data.isnot(None),
        )
        .all()
    )
    related_findings = [f for f in findings if f.raw_data.get("query_hash") == query_hash]

    context = {
        "sql_text": sample.sql_text[:4000],
        "database_name": sample.database_name,
        "execution_count": sample.execution_count,
        "avg_cpu_ms": sample.avg_cpu_ms,
        "avg_duration_ms": sample.avg_duration_ms,
        "avg_logical_reads": sample.avg_logical_reads,
        "total_cpu_ms": sample.total_cpu_ms,
        "findings": [
            {
                "severity": f.severity,
                "title": f.title_en,
                "description": f.description_en,
                "recommendation": f.recommendation_en,
            }
            for f in related_findings
        ],
    }

    answer, source = generator.explain_query(cfg.llm, sample.sql_text, context, body.lang)
    return {
        "answer": answer,
        "source": source,
        "generated_at": dt.datetime.utcnow().isoformat(),
    }
