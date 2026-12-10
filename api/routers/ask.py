"""Ask AI: questions about ANY database in the estate, or about this application.

The model gets facts only from the context assembled here (never invents estate facts); it may add
general DBA knowledge of the engine to explain and advise. Context is built per question:
  - estate: every database, its health and headline numbers (with what they mean), open findings count;
  - focus: full detail for databases the question names (by name, engine or type): every metric with
    thresholds, inventory, query advice, open findings with their fixes;
  - sql_server: the in-depth SQL Server snapshot when the question is about it (or nothing is named);
  - app: pages, background jobs, retention - so "how do I..." questions about the console are answerable.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.deps import get_db

from engine.telemetry.kinds import CHECK_MS, FAMILIES, KINDS, LATENCY
from shared.brand import brand
from shared.config import MAX_RETENTION_DAYS, load_config
from shared.models import AppSetting, Finding, HealthSummary, Node, Snapshot
from shared.narrative import generator

router = APIRouter(prefix="/api/ask", tags=["ask"])

MAX_CONTEXT_CHARS = 24000
PAGES = {
    "Overview": "whole estate: verdict, 24 h heatmap, what changed, capacity outlook, one lane per database type",
    "Findings": "every open issue across all databases, filter by type, database, severity, horizon",
    "Query analysis": "per engine: SQL Server query plans and anti-patterns; InfluxDB recent queries with advice",
    "Databases": "all monitored databases; add, edit, pause, delete; each has a page with metrics and inventory",
    "System health": "this app's own services (Postgres, InfluxDB, Qdrant, AI model, mail, directory) and jobs (admins)",
    "Data flow": "live pipeline: sources -> collect -> analyze -> store -> use (admins)",
    "AI & models": "which AI models the app uses and whether they answer (admins)",
    "Users & roles": "viewer / operator / admin (admins)",
    "Settings": "SQL Server connection, AI settings, language (admins)",
}


class AskRequest(BaseModel):
    question: str
    lang: str = "en"


def _metric_lines(node: Node, full: bool) -> dict:
    """Metric label -> value (+unit), from the kind's registry. Full adds meaning and thresholds."""
    spec = KINDS.get(node.kind) or {}
    values = node.last_metrics or {}
    out = {}
    for m in (*spec.get("metrics", []), LATENCY, CHECK_MS):
        if not full and not m.get("primary"):
            continue
        v = values.get(m["key"])
        if v is None:
            continue
        unit = {"pct": "%", "ms": " ms", "s": " s", "bytes": " bytes", "per_sec": " /s"}.get(m["unit"], "")
        text = f"{round(v, 2) if isinstance(v, float) else v}{unit}"
        if full:
            limits = ", ".join(f"{k} {'<' if m['dir'] == 'below' else '>'} {m[k]}" for k in ("warn", "crit") if m.get(k) is not None)
            out[m["label"]["en"]] = {"value": text, "meaning": m["hint"]["en"] or None, "limits": limits or None}
        else:
            out[m["label"]["en"]] = text
    return out


def _findings(db: Session, server: str, limit: int, detail: bool) -> list[dict]:
    rows = (db.query(Finding).filter(Finding.server_name == server, Finding.status == "open")
            .order_by(Finding.severity, Finding.last_seen_at.desc()).limit(limit).all())
    return [{"severity": f.severity, "area": (f.raw_data or {}).get("area"), "title": f.title_en,
             **({"description": f.description_en, "recommendation": f.recommendation_en,
                 "fix": (f.fix_sql or "")[:400] or None} if detail else {})} for f in rows]


def _mentioned(question: str, nodes: list[Node]) -> list[Node]:
    """Databases the question is about: by name, engine (kind or label) or type (family, EN/AR)."""
    q = question.lower()
    words = set(re.findall(r"[\w\-]+", q))
    hit = []
    for n in nodes:
        spec = KINDS.get(n.kind) or {}
        fam = FAMILIES.get(spec.get("family", ""), {})
        terms = {n.name.lower(), n.kind, spec.get("label", "").lower().split(" ")[0], fam.get("en", "").lower(), fam.get("ar", "")}
        # Engine and database names also match by prefix ("influx" -> influxdb, "neo" no: 4+ letters).
        names = {n.name.lower(), n.kind, spec.get("label", "").lower().split(" ")[0]}
        prefix = any(len(w) >= 4 and any(t.startswith(w) for t in names) for w in words)
        if n.name.lower() in q or prefix or any(t and (t in words or (" " in t and t in q) or (len(t) > 3 and t in q)) for t in terms):
            hit.append(n)
    return hit


def _sql_server(db: Session, server: str) -> dict:
    snap = (db.get(Snapshot, server).data if db.get(Snapshot, server) else {}) or {}
    health = db.get(HealthSummary, server)
    return {
        "server": server,
        "verdict": health.status if health else "unknown",
        "cpu_percent": snap.get("cpu_utilization", {}).get("SQLProcessUtilization"),
        "page_life_expectancy_s": snap.get("counters", {}).get("Page life expectancy"),
        "batch_requests_per_sec": snap.get("counters", {}).get("Batch Requests/sec"),
        "sessions": snap.get("sessions", {}),
        "tempdb": snap.get("tempdb", {}),
        "top_waits": snap.get("top_waits", [])[:8],
        "open_findings": _findings(db, server, 25, True),
    }


def assemble_context(db: Session, question: str) -> dict:
    cfg = load_config()
    nodes = db.query(Node).order_by(Node.name).all()
    sql_name = cfg.sql_server.name
    counts: dict[str, dict[str, int]] = {}
    for server, severity, n in (db.query(Finding.server_name, Finding.severity, Finding.id)
                                .filter(Finding.status == "open").all()):
        counts.setdefault(server, {}).setdefault(severity, 0)
        counts[server][severity] += 1

    estate = []
    for n in nodes:
        spec = KINDS.get(n.kind) or {}
        estate.append({
            "name": n.name, "engine": spec.get("label", n.kind),
            "type": FAMILIES.get(spec.get("family", ""), {}).get("en"),
            "status": "paused" if not n.enabled else (n.last_status or "waiting for first check"),
            "error": n.last_error, "version": (n.last_metrics or {}).get("version") or None,
            "last_checked": n.last_checked_at.isoformat(timespec="minutes") if n.last_checked_at else None,
            "headline": _metric_lines(n, full=False),
            "dba_assessment": (lambda h: h.summary_en[:500] if h else None)(db.get(HealthSummary, n.name)),
            "open_findings": counts.get(n.name if n.kind != "sqlserver" else sql_name, {}),
        })
    if not any(n.kind == "sqlserver" for n in nodes):
        estate.append({"name": sql_name, "engine": "SQL Server (deep analysis)", "type": "Relational",
                       "open_findings": counts.get(sql_name, {})})

    focus_nodes = _mentioned(question, nodes)
    focus = []
    for n in focus_nodes[:4]:
        if n.kind == "sqlserver":
            continue
        info = (n.last_metrics or {}).get("_info") or {}
        item = {"name": n.name, "metrics": _metric_lines(n, full=True),
                "open_findings": _findings(db, n.name, 15, True),
                "inventory": (info.get("inventory") or [])[:15]}
        if info.get("queries"):
            item["recent_queries"] = [{"query": q.get("text", "")[:300], "runs": q.get("runs"), "avg_ms": q.get("avg_ms"),
                                       "slowest_ms": q.get("max_ms"),
                                       "advice": [a["title"]["en"] + ": " + a["fix"]["en"] for a in q.get("advice", [])]}
                                      for q in info["queries"][:6]]
        focus.append(item)

    about_sql = any(n.kind == "sqlserver" for n in focus_nodes) or bool(re.search(r"\bsql\b|sql server|mssql|t-sql|tsql", question, re.I))
    context = {
        "app": {"name": brand()["name"], "pages": PAGES, "data_kept_days": MAX_RETENTION_DAYS,
                "now_utc": dt.datetime.utcnow().isoformat(timespec="minutes"),
                "background_jobs": {r.key[4:]: {k: r.value.get(k) for k in ("ok", "last_run", "error")}
                                    for r in db.query(AppSetting).filter(AppSetting.key.like("job.%"))}},
        "estate": estate,
    }
    if focus:
        context["focus"] = focus
    if about_sql or not focus:
        context["sql_server"] = _sql_server(db, sql_name)
    # Keep the prompt bounded: drop detail from the biggest parts first.
    while len(json.dumps(context, default=str)) > MAX_CONTEXT_CHARS:
        if context.get("sql_server", {}).get("open_findings"):
            context["sql_server"]["open_findings"] = context["sql_server"]["open_findings"][:-5] or []
            if not context["sql_server"]["open_findings"]:
                context["sql_server"].pop("open_findings")
        elif any(f.get("inventory") for f in context.get("focus", [])):
            for f in context["focus"]:
                f["inventory"] = f.get("inventory", [])[:3]
                f.pop("inventory") if len(f["inventory"]) <= 3 else None
        else:
            break
    return context


@router.post("")
def ask(body: AskRequest, db: Session = Depends(get_db)):
    cfg = load_config()
    context = assemble_context(db, body.question)
    answer, source = generator.answer_question(cfg.llm, body.question, context, body.lang)
    return {"answer": answer, "source": source, "generated_at": dt.datetime.utcnow().isoformat()}
