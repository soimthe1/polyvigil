"""The System pages (admin): health of this application's OWN dependencies (not the monitored
databases), the AI models it talks to, and how data flows through it."""
from __future__ import annotations

import datetime as dt
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from api.auth import require_role
from api.deps import get_db
from shared import ai_providers
from shared.config import load_config
from shared.models import AppSetting, Finding, Node, NodeSample, QuerySample, User
from shared.notifications import email_client

router = APIRouter(prefix="/api/system", tags=["system"])

# Engine jobs: what each does, in the user's words, and how often it should run (seconds).
JOBS = {
    "telemetry": ("Health checks of every added database", 15),
    "node_intelligence": ("AI-DBA analysis: forecasts, anomalies, security, assessments", 900),
    "collect_current_state": ("SQL Server live state (CPU, sessions, waits, disks)", None),
    "collect_query_stats": ("SQL Server query statistics", None),
    "rule_engine": ("SQL Server findings (backups, indexes, configuration...)", None),
    "query_analyzer": ("SQL Server query analysis (plans, anti-patterns)", None),
    "trend_engine": ("Trends and capacity projections", None),
    "alert_dispatcher": ("Alert e-mails", None),
    "retention": ("Clean-up of data older than the retention limits", None),
}


def _timed(fn):
    started = time.perf_counter()
    try:
        state, detail, version = fn()
    except Exception as exc:  # noqa: BLE001 - a failed probe is a "down" row with its reason
        state, detail, version = "down", str(exc).splitlines()[0][:200] or type(exc).__name__, None
    return state, detail, version, round((time.perf_counter() - started) * 1000)


def _tcp(url_or_host: str, default_port: int) -> tuple[str, str, None]:
    u = urlparse(url_or_host if "://" in url_or_host else f"tcp://{url_or_host}")
    with socket.create_connection((u.hostname, u.port or default_port), timeout=4):
        pass
    return "ok", f"{u.hostname}:{u.port or default_port}", None


def _checks(db: Session) -> list[dict]:
    cfg = load_config()
    st = cfg.storage

    def postgres():
        version = db.execute(text("SHOW server_version")).scalar()
        size = db.execute(text("SELECT pg_database_size(current_database())")).scalar()
        return "ok", f"{st.postgres.host} / {st.postgres.db} · {size / 1048576:.0f} MB", version

    def influx():
        r = requests.get(f"{st.influxdb.url.rstrip('/')}/health", headers={"Authorization": f"Bearer {st.influxdb.token}"}, timeout=4)
        r.raise_for_status()
        ver = requests.get(f"{st.influxdb.url.rstrip('/')}/ping", headers={"Authorization": f"Bearer {st.influxdb.token}"}, timeout=4)
        return "ok", f"{st.influxdb.url} / {st.influxdb.bucket}", ver.headers.get("x-influxdb-version")

    def qdrant():
        if not st.qdrant.enabled:
            return "off", "Switched off (storage.qdrant.enabled)", None
        r = requests.get(f"{st.qdrant.url.rstrip('/')}/", timeout=4)
        r.raise_for_status()
        return "ok", f"{st.qdrant.url} / {st.qdrant.collection}", r.json().get("version")

    def llm():
        if not ai_providers.enabled("default"):
            return "off", "AI switched off: wording falls back to templates", None
        c = ai_providers.check("default")
        if c.get("ok"):
            return "ok", f"{c.get('model')} at {c.get('base_url')}", None
        if c.get("model_available") is False:
            return "warning", f"Server answers but model {c.get('model')} is not loaded", None
        return "down", c.get("error") or "Not reachable", None

    def mail():
        ok, status = email_client.check_smtp_reachable(cfg.email)
        if status == "disabled":
            return "off", "E-mail alerts switched off", None
        return ("ok" if ok else "down"), (cfg.email.smtp.host if cfg.email.smtp else status), None

    def ldap():
        from api.auth import active

        if not active():
            return "off", "Sign-in switched off (auth.enabled)", None
        if not cfg.auth.ldap.url:
            return "down", "auth.ldap.url is empty", None
        return _tcp(cfg.auth.ldap.url, 389)

    probes = [("postgres", "PostgreSQL", "Findings, settings, history", postgres),
              ("influxdb", "InfluxDB", "Metrics over time (charts, trends)", influx),
              ("qdrant", "Qdrant", "Query knowledge base (similar problems)", qdrant),
              ("llm", "AI model server", "Wording of findings, explanations, Ask AI", llm),
              ("smtp", "Mail server", "Alert e-mails", mail),
              ("ldap", "Directory (LDAP)", "Sign-in", ldap)]
    # Postgres uses this request's session, so it runs here; the others in parallel.
    results = {"postgres": _timed(postgres)}
    with ThreadPoolExecutor(5) as pool:
        futures = {key: pool.submit(_timed, fn) for key, _, _, fn in probes if key != "postgres"}
        results.update({k: f.result() for k, f in futures.items()})
    return [{"key": key, "label": label, "role": role, "state": results[key][0], "detail": results[key][1],
             "version": results[key][2], "ms": results[key][3]} for key, label, role, _ in probes]


def _jobs(db: Session) -> list[dict]:
    cfg = load_config()
    every = {"collect_current_state": cfg.collection.current_state_interval_seconds,
             "collect_query_stats": cfg.collection.query_stats_interval_seconds,
             "rule_engine": cfg.analysis.rule_engine_interval_seconds,
             "query_analyzer": cfg.analysis.query_analyzer_interval_seconds,
             "trend_engine": cfg.analysis.trend_engine_interval_seconds,
             "alert_dispatcher": cfg.alerts.check_interval_seconds,
             "retention": cfg.maintenance.interval_seconds}
    rows = {r.key[4:]: r.value for r in db.query(AppSetting).filter(AppSetting.key.like("job.%"))}
    now = dt.datetime.utcnow()
    out = []
    for name, (what, default_every) in JOBS.items():
        r = rows.get(name) or {}
        interval = every.get(name) or default_every
        last = dt.datetime.fromisoformat(r["last_run"]) if r.get("last_run") else None
        late = last is not None and interval and (now - last).total_seconds() > interval * 2 + 120
        state = "pending" if not last else "down" if not r.get("ok") else "warning" if late else "ok"
        out.append({"job": name, "what": what, "every_s": interval, "state": state, "last_run": r.get("last_run"),
                    "duration_ms": r.get("duration_ms"), "error": r.get("error"), "runs": r.get("runs", 0),
                    "failures": r.get("failures", 0), "last_ok": r.get("last_ok")})
    return out


@router.get("/health")
def health(request: Request, db: Session = Depends(get_db)):
    require_role(request, "admin")
    checks = _checks(db)
    jobs = _jobs(db)
    since = dt.datetime.utcnow() - dt.timedelta(hours=24)
    data = {
        "findings_open": db.query(func.count(Finding.id)).filter(Finding.status == "open").scalar(),
        "query_samples": db.query(func.count(QuerySample.id)).scalar(),
        "health_checks_24h": db.query(func.count(NodeSample.id)).filter(NodeSample.captured_at >= since).scalar(),
        "databases": db.query(func.count(Node.id)).scalar(),
        "users": db.query(func.count(User.username)).scalar(),
        "retention_days": load_config().maintenance.resolved_findings_retention_days,
    }
    core = [c for c in checks if c["state"] != "off"]
    return {"checked_at": dt.datetime.utcnow().isoformat(), "app_env": os.environ.get("APP_ENV", "dev"),
            "checks": checks, "jobs": jobs, "data": data,
            "summary": {"ok": sum(c["state"] == "ok" for c in core), "total": len(core),
                        "jobs_failing": sum(j["state"] == "down" for j in jobs),
                        "jobs_late": sum(j["state"] == "warning" for j in jobs)}}


@router.get("/ai")
def ai_models(request: Request):
    """Every AI profile the app is configured with, checked live, plus the local embedding model."""
    require_role(request, "admin")
    out = []
    for name in sorted(getattr(ai_providers, "_profiles", {}) or {}):
        try:
            p = ai_providers.profile(name)
        except Exception as exc:  # noqa: BLE001
            out.append({"name": name, "state": "down", "error": str(exc)})
            continue
        started = time.perf_counter()
        c = ai_providers.check(name) if p["enabled"] else {"ok": False, "enabled": False}
        out.append({
            "name": name, "provider": p["provider"], "base_url": p["base_url"], "model": p["model"] or None,
            "enabled": p["enabled"], "key_set": bool(p["api_key"]), "timeout_s": p["timeout"],
            "state": "off" if not p["enabled"] else "ok" if c.get("ok") else
                     "warning" if c.get("model_available") is False else "down",
            "model_available": c.get("model_available"), "error": c.get("error"),
            "system": c.get("system"), "ms": round((time.perf_counter() - started) * 1000),
            "purpose": {"default": "Wording of findings, explanations, Ask AI",
                        "media": "Images and media generation (ComfyUI)"}.get(name, ""),
        })
    cfg = load_config()
    out.append({"name": "embeddings", "provider": "local", "base_url": None, "model": "all-MiniLM-L6-v2",
                "enabled": cfg.storage.qdrant.enabled, "state": "ok" if cfg.storage.qdrant.enabled else "off",
                "purpose": "Similar-query search in the Qdrant knowledge base (runs inside the engine, offline)",
                "key_set": False, "timeout_s": None, "model_available": True, "error": None, "ms": None, "system": None})
    return {"profiles": out, "fallback_to_template": cfg.llm.fallback_to_template_on_error}


@router.get("/flow")
def flow(request: Request, db: Session = Depends(get_db)):
    """The data path with live state for each stage: sources -> collectors -> stores -> AI -> outputs."""
    require_role(request, "admin")
    checks = {c["key"]: c for c in _checks(db)}
    jobs = {j["job"]: j for j in _jobs(db)}
    cfg = load_config()
    now = dt.datetime.utcnow()
    hour = now - dt.timedelta(hours=1)
    nodes = db.query(Node).all()
    nodes_down = sum(n.last_status == "down" for n in nodes if n.enabled and n.kind != "sqlserver")
    samples_1h = db.query(func.count(NodeSample.id)).filter(NodeSample.captured_at >= hour).scalar()
    qs_1h = db.query(func.count(QuerySample.id)).filter(QuerySample.captured_at >= hour).scalar()
    findings_1h = db.query(func.count(Finding.id)).filter(Finding.detected_at >= hour).scalar()
    open_findings = db.query(func.count(Finding.id)).filter(Finding.status == "open").scalar()

    def job_state(*names):
        states = [jobs[n]["state"] for n in names if n in jobs]
        if "down" in states:
            return "down"
        if "warning" in states:
            return "warning"
        return "pending" if all(s == "pending" for s in states) else "ok"

    # sub: dynamic detail (None = the console's own wording); metric: a key plus a number, worded in the UI.
    smtp_on = checks["smtp"]["state"] != "off"
    stages = [
        {"id": "sql", "lane": "source", "sub": cfg.sql_server.name, "state": job_state("collect_current_state"), "metric": "dmv", "n": None},
        {"id": "dbs", "lane": "source", "sub": None, "state": "warning" if nodes_down else "ok",
         "metric": "down" if nodes_down else "reachable", "n": nodes_down or len(nodes)},
        {"id": "collect", "lane": "collect", "sub": None, "state": job_state("collect_current_state", "collect_query_stats"),
         "metric": "samples_h", "n": qs_1h},
        {"id": "probe", "lane": "collect", "sub": None, "state": job_state("telemetry"), "metric": "checks_h", "n": samples_1h},
        {"id": "analyze", "lane": "analyze", "sub": None, "state": job_state("rule_engine", "query_analyzer", "trend_engine", "node_intelligence"),
         "metric": "findings_h", "n": findings_1h},
        {"id": "ai", "lane": "analyze", "sub": checks["llm"]["detail"], "state": checks["llm"]["state"], "metric": "ai", "n": None},
        {"id": "postgres", "lane": "store", "sub": None, "state": checks["postgres"]["state"], "metric": "open", "n": open_findings},
        {"id": "influx", "lane": "store", "sub": None, "state": checks["influxdb"]["state"], "metric": "retention",
         "n": cfg.maintenance.resolved_findings_retention_days},
        {"id": "qdrant", "lane": "store", "sub": None, "state": checks["qdrant"]["state"], "metric": "similar", "n": None},
        {"id": "console", "lane": "output", "sub": None, "state": "ok", "metric": "here", "n": None},
        {"id": "alerts", "lane": "output", "sub": None, "state": checks["smtp"]["state"] if smtp_on else "ok",
         "metric": "mail_on" if smtp_on else "mail_off", "n": None},
    ]
    edges = [("sql", "collect"), ("dbs", "probe"), ("collect", "analyze"), ("collect", "influx"), ("collect", "postgres"),
             ("probe", "postgres"), ("analyze", "postgres"), ("analyze", "ai"), ("analyze", "qdrant"), ("ai", "postgres"),
             ("postgres", "console"), ("influx", "console"), ("postgres", "alerts")]
    state_of = {s["id"]: s["state"] for s in stages}
    return {"generated_at": now.isoformat(), "stages": stages,
            "edges": [{"from": a, "to": b, "active": state_of[a] in ("ok", "warning") and state_of[b] in ("ok", "warning")}
                      for a, b in edges]}
