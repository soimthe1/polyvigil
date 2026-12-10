"""
The database fleet: nodes added in the console, their latest health and history.

GET    /api/nodes/kinds          what can be added (form fields, metric meanings) - engine/telemetry/kinds.py
GET    /api/fleet                every node with status, headline metrics and a sparkline, plus the SQL Server node
GET    /api/nodes/{id}           one node: settings (never the password), history, open findings, status changes
POST   /api/nodes/test           try a connection without saving it
POST   /api/nodes                add          PUT /api/nodes/{id}  change          DELETE /api/nodes/{id}  remove
POST   /api/nodes/{id}/check-now check on the next engine tick
Changes need an admin when sign-in is on (auth.admin_users; empty = everyone signed in).
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from shared import runtime_settings, secrets
from shared.config import load_config
from shared.models import Finding, HealthSummary, Node, NodeSample, Snapshot

from api.deps import get_db
from engine.telemetry import runner
from engine.telemetry.kinds import FAMILIES, KINDS, public_catalog

router = APIRouter(tags=["fleet"])

_NAME = re.compile(r"^[\w][\w .\-]{0,63}$")
_SEV = {"critical": 0, "warning": 1, "info": 2}


def require_admin(request: Request) -> Optional[str]:
    """Adding, changing or removing monitored databases is for admins only (api/auth.py role_of)."""
    from api.auth import require_role

    return require_role(request, "admin")


def require_operator(request: Request) -> Optional[str]:
    """Running a check now and pausing / resuming monitoring: operators and admins."""
    from api.auth import require_role

    return require_role(request, "operator")


class PauseIn(BaseModel):
    enabled: bool


class NodeIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: str
    host: str = Field(min_length=1, max_length=255)
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    username: Optional[str] = None
    password: Optional[str] = None      # None: keep the saved one; "": remove it
    options: dict[str, Any] = {}
    enabled: bool = True
    interval_seconds: int = Field(default=60, ge=15, le=3600)
    tags: list[str] = []


class TestIn(NodeIn):
    name: str = "test"
    node_id: Optional[int] = None


def _validate(body: NodeIn) -> None:
    if body.kind not in KINDS:
        raise HTTPException(422, f"Unknown database type '{body.kind}'")
    if not _NAME.match(body.name):
        raise HTTPException(422, "Name: letters, digits, spaces, dot, dash or underscore; up to 64 characters")


def _conn(body: NodeIn, stored: Node | None) -> dict:
    password = body.password
    if password is None and stored is not None and stored.password_encrypted:
        password = secrets.decrypt(stored.password_encrypted)
    if body.kind == "sqlserver" and not password:
        try:
            password = load_config().sql_server.password  # fall back to config.yaml's password_env
        except RuntimeError:
            password = ""
    return {"host": body.host.strip(), "port": body.port, "username": (body.username or "").strip() or None,
            "password": password or None, "options": body.options or {}}


def _public_metrics(metrics: dict | None) -> dict:
    return {k: v for k, v in (metrics or {}).items() if not k.startswith("_")}


def _finding_counts(db: Session, server_names: list[str]) -> dict[str, dict]:
    counts: dict[str, dict] = {n: {"critical": 0, "warning": 0, "info": 0} for n in server_names}
    for f in db.query(Finding.server_name, Finding.severity).filter(
            Finding.status == "open", Finding.server_name.in_(server_names)):
        counts.setdefault(f.server_name, {"critical": 0, "warning": 0, "info": 0})[f.severity] += 1
    return counts


def _node_out(node: Node) -> dict:
    spec = KINDS.get(node.kind, {})
    return {
        "id": node.id, "name": node.name, "kind": node.kind, "kind_label": spec.get("label", node.kind),
        "family": spec.get("family"), "host": node.host, "port": node.port or spec.get("default_port"),
        "username": node.username, "has_password": bool(node.password_encrypted), "options": node.options or {},
        "enabled": node.enabled, "interval_seconds": node.interval_seconds, "tags": node.tags or [],
        "status": node.last_status if node.enabled else "paused", "error": node.last_error,
        "last_checked_at": node.last_checked_at.isoformat() if node.last_checked_at else None,
        "latency_ms": node.last_latency_ms, "metrics": _public_metrics(node.last_metrics),
        "version": (node.last_metrics or {}).get("version"), "deep": node.kind == "sqlserver",
        "updated_at": node.updated_at.isoformat() if node.updated_at else None, "updated_by": node.updated_by,
    }


def _sql_status(db: Session) -> dict:
    """The deep SQL Server node, from the analysis engine's own results."""
    cfg = load_config()
    runtime_settings.refresh_sql(cfg.sql_server)
    sql = cfg.sql_server
    stored = db.query(Node).filter(Node.kind == "sqlserver").order_by(Node.id).first()
    snap = db.get(Snapshot, sql.name)
    health = db.get(HealthSummary, sql.name)
    age = (dt.datetime.utcnow() - snap.captured_at).total_seconds() if snap else None
    stale_after = max(300, 5 * cfg.collection.current_state_interval_seconds)
    if snap is None:
        status, error = "pending", "Waiting for the first collection"
    elif age > stale_after:
        status, error = "down", f"No data collected for {int(age // 60)} minutes"
    else:
        status = {"healthy": "ok", "warning": "warning", "critical": "critical"}.get(health.status if health else "", "ok")
        error = None
    data = snap.data if snap else {}
    disk = [d.get("pct_free") for d in data.get("disk_free", []) if d.get("pct_free") is not None]
    metrics = {
        "cpu_pct": (data.get("cpu_utilization") or {}).get("SQLProcessUtilization"),
        "sessions": (data.get("sessions") or {}).get("total"),
        "blocked": (data.get("sessions") or {}).get("blocked"),
        "disk_free_pct": round(min(disk), 1) if disk else None,
        "uptime_s": (data.get("sys_info") or {}).get("uptime_seconds"),
        "databases": len({d.get("database_name") for d in data.get("db_sizes", [])}) or None,
    }
    base = _node_out(stored) if stored else {
        "id": None, "kind": "sqlserver", "kind_label": "SQL Server", "family": "relational", "has_password": True,
        "options": {"type": sql.type, "database": sql.database, "driver": sql.driver, "encrypt": sql.encrypt,
                    "trust_server_certificate": sql.trust_server_certificate},
        "enabled": True, "interval_seconds": cfg.collection.current_state_interval_seconds, "tags": [],
        "updated_at": None, "updated_by": None,
    }
    base.update({"name": sql.name, "host": sql.host, "port": sql.port, "username": sql.username,
                 "status": status, "error": error, "deep": True, "source": "console" if stored else "config",
                 "last_checked_at": snap.captured_at.isoformat() if snap else None, "latency_ms": None,
                 "metrics": metrics, "version": None})
    return base


@router.get("/api/nodes/kinds")
def kinds():
    return {"kinds": public_catalog(), "families": FAMILIES, "secrets_available": secrets.available()}


@router.get("/api/fleet")
def fleet(db: Session = Depends(get_db)):
    nodes = db.query(Node).filter(Node.kind != "sqlserver").order_by(Node.name).all()
    out = [_sql_status(db)] + [_node_out(n) for n in nodes]
    counts = _finding_counts(db, [n["name"] for n in out])
    since = dt.datetime.utcnow() - dt.timedelta(hours=2)
    spark: dict[int, list] = {}
    for s in (db.query(NodeSample.node_id, NodeSample.captured_at, NodeSample.status, NodeSample.latency_ms)
              .filter(NodeSample.captured_at >= since).order_by(NodeSample.captured_at)):
        spark.setdefault(s.node_id, []).append([s.captured_at.isoformat(), s.status, s.latency_ms])
    for item in out:
        item["findings"] = counts.get(item["name"], {"critical": 0, "warning": 0, "info": 0})
        item["recent"] = spark.get(item["id"], [])[-60:] if item["id"] and not item["deep"] else []
    summary = {s: 0 for s in ("ok", "warning", "critical", "down", "paused", "pending")}
    for item in out:
        summary[item["status"] or "pending"] = summary.get(item["status"] or "pending", 0) + 1
    return {"nodes": out, "summary": summary, "generated_at": dt.datetime.utcnow().isoformat()}


@router.get("/api/nodes/{node_id}")
def node_detail(node_id: int, hours: int = 6, db: Session = Depends(get_db)):
    node = db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Node not found")
    hours = max(1, min(hours, 72))
    since = dt.datetime.utcnow() - dt.timedelta(hours=hours)
    samples = (db.query(NodeSample).filter(NodeSample.node_id == node_id, NodeSample.captured_at >= since)
               .order_by(NodeSample.captured_at).all())
    series: dict[str, list] = {}
    events, last = [], None
    for s in samples:
        ts = s.captured_at.isoformat()
        for key, value in (s.metrics or {}).items():
            series.setdefault(key, []).append([ts, value])
        if s.status != last:
            events.append({"at": ts, "status": s.status})
            last = s.status
    findings = (db.query(Finding).filter(Finding.server_name == node.name, Finding.status == "open").all())
    findings.sort(key=lambda f: _SEV.get(f.severity, 9))
    from api.routers.findings import _serialize

    up = [s for s in samples if s.status != "down"]
    step = max(1, len(samples) // 240)  # at most ~240 bars in the timeline
    statuses = [[s.captured_at.isoformat(), s.status] for s in samples[::step]]
    return {
        "node": _node_out(node), "series": series, "events": events[-50:], "statuses": statuses,
        "info": (node.last_metrics or {}).get("_info") or {},
        "availability_pct": round(100.0 * len(up) / len(samples), 2) if samples else None,
        "samples": len(samples), "hours": hours, "findings": [_serialize(f) for f in findings],
        "assessment": _assessment(db, node.name),
    }


def _assessment(db: Session, name: str) -> dict | None:
    """The AI-DBA verdict written by engine/telemetry/intelligence.py (template when the model is off)."""
    row = db.get(HealthSummary, name)
    if not row:
        return None
    return {"status": row.status, "en": row.summary_en, "ar": row.summary_ar, "source": row.narrative_source,
            "generated_at": row.generated_at.isoformat() if row.generated_at else None}


@router.post("/api/nodes/test")
def test_node(body: TestIn, request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    _validate(body)
    stored = db.get(Node, body.node_id) if body.node_id else None
    try:
        conn = _conn(body, stored)
    except secrets.SecretKeyMissing as exc:
        raise HTTPException(409, str(exc)) from exc
    result = runner.check(body.kind, conn)
    result["metrics"] = _public_metrics(result["metrics"])
    return result


def _apply(node: Node, body: NodeIn, user: Optional[str]) -> None:
    node.name, node.kind, node.host = body.name.strip(), body.kind, body.host.strip()
    node.port = body.port or KINDS[body.kind]["default_port"]
    node.username = (body.username or "").strip() or None
    node.options, node.enabled, node.interval_seconds = body.options or {}, body.enabled, body.interval_seconds
    node.tags = [t.strip() for t in body.tags if t.strip()][:10]
    node.updated_by = user
    node.next_check_at = None  # check right away with the new settings
    if body.password is not None:
        node.password_encrypted = secrets.encrypt(body.password) if body.password else None


def _check_unique(db: Session, body: NodeIn, node_id: Optional[int]) -> None:
    clash = db.query(Node).filter(Node.name == body.name.strip(), Node.id != (node_id or -1)).first()
    sql_name = load_config().sql_server.name
    if clash or (body.kind != "sqlserver" and body.name.strip() == sql_name):
        raise HTTPException(409, f"A node named '{body.name}' already exists")
    if body.kind == "sqlserver":
        other = db.query(Node).filter(Node.kind == "sqlserver", Node.id != (node_id or -1)).first()
        if other:
            raise HTTPException(409, "One SQL Server node per deployment: edit the existing one "
                                     "(point it at your Always On listener)")


@router.post("/api/nodes", status_code=201)
def create_node(body: NodeIn, request: Request, db: Session = Depends(get_db)):
    user = require_admin(request)
    _validate(body)
    _check_unique(db, body, None)
    if body.password and not secrets.available():
        raise HTTPException(409, f"Set {secrets.KEY_ENV} on the server before saving passwords")
    node = Node(created_at=dt.datetime.utcnow())
    _apply(node, body, user)
    db.add(node)
    db.commit()
    if node.kind == "sqlserver":
        runtime_settings.refresh_sql(load_config().sql_server, force=True)
    return _node_out(node)


@router.put("/api/nodes/{node_id}")
def update_node(node_id: int, body: NodeIn, request: Request, db: Session = Depends(get_db)):
    user = require_admin(request)
    node = db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Node not found")
    _validate(body)
    if body.kind != node.kind:
        raise HTTPException(422, "The database type of a node cannot change: add a new node instead")
    _check_unique(db, body, node_id)
    if body.password and not secrets.available():
        raise HTTPException(409, f"Set {secrets.KEY_ENV} on the server before saving passwords")
    old_name = node.name
    _apply(node, body, user)
    if old_name != node.name:  # keep its findings attached to it
        db.query(Finding).filter(Finding.server_name == old_name, Finding.category == "node").update(
            {Finding.server_name: node.name}, synchronize_session=False)
    db.commit()
    if node.kind == "sqlserver":
        runtime_settings.refresh_sql(load_config().sql_server, force=True)
    return _node_out(node)


@router.delete("/api/nodes/{node_id}")
def delete_node(node_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    node = db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Node not found")
    now = dt.datetime.utcnow()
    if node.kind != "sqlserver":
        db.query(Finding).filter(Finding.server_name == node.name, Finding.status == "open").update(
            {Finding.status: "resolved", Finding.resolved_at: now}, synchronize_session=False)
    db.query(NodeSample).filter(NodeSample.node_id == node_id).delete(synchronize_session=False)
    kind = node.kind
    db.delete(node)
    db.commit()
    if kind == "sqlserver":
        runtime_settings.refresh_sql(load_config().sql_server, force=True)
    return {"deleted": node_id}


@router.post("/api/nodes/{node_id}/pause")
def pause_node(node_id: int, body: PauseIn, request: Request, db: Session = Depends(get_db)):
    require_operator(request)
    node = db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Node not found")
    node.enabled = body.enabled
    node.next_check_at = None
    db.commit()
    return {"id": node_id, "enabled": node.enabled}


@router.post("/api/nodes/{node_id}/check-now")
def check_now(node_id: int, request: Request, db: Session = Depends(get_db)):
    require_operator(request)
    node = db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Node not found")
    node.next_check_at = None
    db.commit()
    return {"queued": node_id}
