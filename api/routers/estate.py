"""The estate Overview's story: health over the last day (heatmap), what changed (event feed) and
where capacity runs out (outlook). Every database type, any number of instances."""
from __future__ import annotations

import datetime as dt
import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from api.deps import get_db
from api.routers import state
from engine.telemetry.kinds import KINDS
from shared.config import load_config
from shared.models import Finding, Node, NodeSample

router = APIRouter(prefix="/api/estate", tags=["estate"])
logger = logging.getLogger(__name__)

RANK = {"ok": 0, "warning": 1, "critical": 2, "down": 3}
# Capacity metrics: (key, direction the problem lies in). Projection uses the metric's crit level.
CAPACITY = ["disk_free_pct", "memory_used_pct", "heap_used_pct", "cache_used_pct", "connections_used_pct"]
MIN_POINTS = 6
HORIZON_DAYS = 90  # beyond this a projection is noise


def _worse(a: str | None, b: str) -> str:
    return b if a is None or RANK.get(b, 0) > RANK.get(a, 0) else a


def _slope_per_day(points: list[tuple[float, float]]) -> float | None:
    """Least-squares slope of (seconds, value) points, per day."""
    n = len(points)
    if n < MIN_POINTS:
        return None
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    den = sum((x - mx) ** 2 for x, _ in points)
    if den == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in points) / den * 86400


def _outlook_item(name: str, node_id, kind_label: str, spec: dict, points: list[tuple[float, float]]) -> dict | None:
    slope = _slope_per_day(points)
    if slope is None:
        return None
    current = points[-1][1]
    limit = spec["crit"] if spec["crit"] is not None else spec["warn"]
    days = None
    if limit is not None:
        gap = (current - limit) if spec["dir"] == "below" else (limit - current)
        heading = -slope if spec["dir"] == "below" else slope
        if gap <= 0:
            days = 0.0
        elif heading > 0:
            days = round(gap / heading, 1)
    return {"database": name, "id": node_id, "kind_label": kind_label, "metric": spec["key"], "label": spec["label"],
            "unit": spec["unit"], "current": round(current, 1), "limit": limit, "per_day": round(slope, 3),
            "days_left": days if days is None or days <= HORIZON_DAYS else None}


_CACHE: dict[int, tuple[float, dict]] = {}
CACHE_S = 60  # ponytail: one process-wide cache; the heatmap is hourly and the same for every viewer


@router.get("")
def estate(hours: int = 24, db: Session = Depends(get_db)):
    """Reads every check of the last day (JSON metrics, remote Postgres): seconds of work, so served
    from a 60 s cache - every page and every viewer asks for it."""
    import time

    hours = max(6, min(hours, 72))
    hit = _CACHE.get(hours)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    out = _estate(hours, db)
    _CACHE[hours] = (time.monotonic(), out)
    return out


def _estate(hours: int, db: Session) -> dict:
    now = dt.datetime.utcnow().replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
    start = now - dt.timedelta(hours=hours)
    buckets = [start + dt.timedelta(hours=i) for i in range(hours)]
    nodes = db.query(Node).filter(Node.kind != "sqlserver").all()
    sql_name = load_config().sql_server.name

    # Heatmap: worst status per database per hour (None = no check in that hour).
    rows: dict[str, list] = {n.name: [None] * hours for n in nodes}
    by_id = {n.id: n for n in nodes}
    samples = (db.query(NodeSample.node_id, NodeSample.captured_at, NodeSample.status, NodeSample.metrics)
               .filter(NodeSample.captured_at >= start).order_by(NodeSample.captured_at).all())
    events, last_status, series = [], {}, {}
    for s in samples:
        node = by_id.get(s.node_id)
        if node is None:
            continue
        i = int((s.captured_at - start).total_seconds() // 3600)
        if 0 <= i < hours:
            rows[node.name][i] = _worse(rows[node.name][i], s.status)
        prev = last_status.get(node.name)
        if prev is not None and prev != s.status:
            events.append({"at": s.captured_at.isoformat(), "database": node.name, "type": "status",
                           "from": prev, "to": s.status})
        last_status[node.name] = s.status
        for key in CAPACITY:
            v = (s.metrics or {}).get(key)
            if isinstance(v, (int, float)):
                series.setdefault((node.id, key), []).append((s.captured_at.timestamp(), float(v)))

    # SQL Server: an hour is as bad as the worst of its findings open during that hour.
    sql_row: list = [None] * hours
    findings = (db.query(Finding).filter(Finding.server_name == sql_name, Finding.category != "node",
                                         Finding.detected_at <= now)
                .filter((Finding.resolved_at.is_(None)) | (Finding.resolved_at >= start)).all())
    for f in findings:
        level = {"critical": "critical", "warning": "warning"}.get(f.severity, "ok")
        for i, b in enumerate(buckets):
            if f.detected_at < b + dt.timedelta(hours=1) and (f.resolved_at is None or f.resolved_at >= b):
                sql_row[i] = _worse(sql_row[i], level)
    heatmap = [{"database": sql_name, "id": None, "cells": sql_row}] + [
        {"database": n.name, "id": n.id, "cells": rows[n.name]} for n in sorted(nodes, key=lambda n: n.name)]

    # Findings opened or resolved in the window (warnings and worse), every database.
    for f in (db.query(Finding).filter(Finding.severity.in_(["critical", "warning"]))
              .filter((Finding.detected_at >= start) | (Finding.resolved_at >= start)).limit(500)):
        if f.detected_at >= start:
            events.append({"at": f.detected_at.isoformat(), "database": f.server_name, "type": "opened",
                           "severity": f.severity, "title_en": f.title_en, "title_ar": f.title_ar})
        if f.resolved_at and f.resolved_at >= start:
            events.append({"at": f.resolved_at.isoformat(), "database": f.server_name, "type": "resolved",
                           "severity": f.severity, "title_en": f.title_en, "title_ar": f.title_ar})
    events.sort(key=lambda e: e["at"], reverse=True)

    # Capacity outlook from the sampled history (node_samples keep 72 h by default).
    outlook = []
    for (node_id, key), points in series.items():
        node = by_id[node_id]
        spec = next((m for m in KINDS[node.kind]["metrics"] if m["key"] == key), None)
        if spec:
            item = _outlook_item(node.name, node.id, KINDS[node.kind]["label"], spec, points)
            if item:
                outlook.append(item)
    outlook += _sql_disk_outlook(sql_name)
    outlook.sort(key=lambda o: (o["days_left"] is None, o["days_left"] if o["days_left"] is not None else 0))

    return {"hours": hours, "buckets": [b.isoformat() for b in buckets], "heatmap": heatmap,
            "events": events[:60], "outlook": outlook}


def _sql_disk_outlook(sql_name: str) -> list[dict]:
    """SQL Server volumes from InfluxDB (30 days, 6-hour steps), projected like the other capacity metrics."""
    th = load_config().thresholds
    spec = {"key": "disk_free_pct", "label": {"en": "Disk free", "ar": "المساحة الحرة"}, "unit": "pct",
            "warn": th.disk_free_warning_pct, "crit": th.disk_free_critical_pct, "dir": "below"}
    try:
        rows = state._influx_sql(
            "SELECT date_bin(INTERVAL '21600 seconds', time) AS t, volume, min(pct_free) AS v FROM sql_disk_free "
            f"WHERE time >= now() - INTERVAL '30 days' AND server = '{sql_name.replace(chr(39), chr(39) * 2)}' "
            "GROUP BY 1, 2 ORDER BY 1")
    except Exception as exc:  # noqa: BLE001 - outlook is best effort; InfluxDB may be unreachable
        logger.warning("SQL disk outlook unavailable: %s", exc)
        return []
    per_volume: dict[str, list] = {}
    for r in rows:
        if r.get("v") is not None:
            t = dt.datetime.fromisoformat(str(r["t"]).rstrip("Z")[:26])
            per_volume.setdefault(r["volume"], []).append((t.timestamp(), float(r["v"])))
    out = []
    for volume, points in per_volume.items():
        item = _outlook_item(sql_name, None, "SQL Server", {**spec, "label": {
            "en": f"Disk free {volume.replace('_', chr(92))}", "ar": f"المساحة الحرة {volume.replace('_', chr(92))}"}}, points)
        if item:
            out.append(item)
    return out
