import logging
import re

import requests
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from shared.config import load_config
from shared.models import Snapshot

from api.deps import get_db

router = APIRouter(prefix="/api/state", tags=["state"])
logger = logging.getLogger(__name__)

# Trend charts on the Overview page: (chart key, measurement, field). Read from InfluxDB over
# its HTTP SQL endpoint, so the api image needs no InfluxDB client library.
HISTORY_FIELDS = [
    ("batch_requests_per_sec", "sql_counters", "batch_requests_per_sec"),
    ("cpu_percent", "sql_counters", "cpu_percent"),
    ("blocked_sessions", "sql_sessions", "blocked"),
    ("fragmentation_avg_pct", "sql_fragmentation_avg", "avg_pct"),
    ("tempdb_mb", "sql_tempdb", "user_objects_mb + internal_objects_mb + version_store_mb"),
]
HISTORY_POINTS = 180  # buckets per chart, whatever the range


def _influx_sql(sql: str) -> list[dict]:
    cfg = load_config().storage.influxdb
    resp = requests.post(
        f"{cfg.url.rstrip('/')}/api/v3/query_sql",
        json={"db": cfg.bucket, "q": sql, "format": "json"},
        headers={"Authorization": f"Bearer {cfg.token}"},
        timeout=15,
    )
    if resp.status_code >= 400 and ("not found" in resp.text.lower() or "no field named" in resp.text.lower()):
        return []  # measurement or field never written yet (fresh install)
    resp.raise_for_status()
    return resp.json()


def _series(rows: list[dict]) -> list[list]:
    # UTC without a zone suffix, same as the fleet series (the UI appends "Z").
    return [[str(r["t"]).rstrip("Z"), round(float(r["v"]), 2)] for r in rows if r.get("v") is not None]


@router.get("/history")
def get_history(hours: int = Query(6, ge=1, le=24 * 30)):
    """Bucketed history for the Overview trend charts. Empty series when InfluxDB has no data
    yet; 503 when InfluxDB cannot be reached."""
    server = load_config().sql_server.name.replace("'", "''")
    bucket_s = max(60, hours * 3600 // HISTORY_POINTS)
    window = f"time >= now() - INTERVAL '{hours} hours' AND server = '{server}'"
    bin_expr = f"date_bin(INTERVAL '{bucket_s} seconds', time)"
    series: dict = {}
    try:
        for key, measurement, field in HISTORY_FIELDS:
            rows = _influx_sql(
                f"SELECT {bin_expr} AS t, avg({field}) AS v FROM {measurement} WHERE {window} GROUP BY 1 ORDER BY 1"
            )
            series[key] = _series(rows)
        disk = _influx_sql(
            f"SELECT {bin_expr} AS t, volume, min(pct_free) AS v FROM sql_disk_free WHERE {window} GROUP BY 1, 2 ORDER BY 1"
        )
    except requests.RequestException as exc:
        logger.warning("InfluxDB unreachable: %s", exc)
        raise HTTPException(status_code=503, detail="InfluxDB unreachable") from exc
    volumes: dict[str, list] = {}
    for r in disk:
        if r.get("v") is not None:
            # Tags are stored sanitized (a drive root "C:" + backslash becomes "C:_"); show it as written.
            name = re.sub(r"^([A-Za-z]:)_$", lambda m: m.group(1) + chr(92), r["volume"])
            volumes.setdefault(name, []).extend(_series([r]))
    th = load_config().thresholds
    return {
        "hours": hours, "bucket_seconds": bucket_s, "series": series, "disk_free_pct": volumes,
        "thresholds": {
            "cpu_percent": [th.cpu_high_pct, None],
            "fragmentation_avg_pct": [th.fragmentation_warning_pct, th.fragmentation_critical_pct],
            "disk_free_pct": [th.disk_free_warning_pct, th.disk_free_critical_pct],
        },
    }


@router.get("")
def get_current_state(db: Session = Depends(get_db)):
    server_name = load_config().sql_server.name
    row = db.get(Snapshot, server_name)
    if not row:
        raise HTTPException(status_code=404, detail="No snapshot collected yet")
    return {
        "server_name": row.server_name,
        "captured_at": row.captured_at.isoformat(),
        "data": row.data,
    }
