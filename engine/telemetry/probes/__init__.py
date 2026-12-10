"""Shared helpers for probes."""
from __future__ import annotations

import re

import requests

TIMEOUT = 6


AREAS = ("availability", "performance", "capacity", "security", "resilience", "configuration", "queries")


def issue(key: str, severity: str, title_en: str, title_ar: str, detail_en: str = "", detail_ar: str = "",
          rec_en: str = "", rec_ar: str = "", *, fix: str | None = None, horizon: str = "now",
          area: str = "availability", value: float | None = None) -> dict:
    """One finding from a probe. fix = a complete, ready-to-run command or script (shown with a copy
    button); horizon = now | 1_3_months | 3_6_months | query_analysis; area = the DBA duty it belongs to."""
    return {"key": key, "severity": severity, "title_en": title_en, "title_ar": title_ar,
            "detail_en": detail_en, "detail_ar": detail_ar, "rec_en": rec_en, "rec_ar": rec_ar,
            "fix": fix, "horizon": horizon, "area": area, "value": value}


def http_base(conn: dict, default_port: int) -> str:
    opts = conn.get("options") or {}
    scheme = "https" if opts.get("tls") else "http"
    return f"{scheme}://{conn['host']}:{conn.get('port') or default_port}"


def http_get(url: str, conn: dict, headers: dict | None = None, auth=None, params: dict | None = None) -> requests.Response:
    opts = conn.get("options") or {}
    resp = requests.get(url, headers=headers or {}, auth=auth, timeout=TIMEOUT, params=params,
                        verify=not opts.get("tls_insecure"))
    if resp.status_code in (401, 403):
        raise PermissionError(f"Sign-in refused ({resp.status_code}) - check user name / password / key")
    resp.raise_for_status()
    return resp


_SIZE = re.compile(r"^\s*([\d.]+)\s*([KMGTP]?i?B)?\s*$", re.I)
_MULT = {"": 1, "B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12, "PB": 1e15,
         "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3, "TIB": 1024**4, "PIB": 1024**5}


def parse_size(text) -> float | None:
    """'123.4MiB' -> bytes. Numbers pass through."""
    if isinstance(text, (int, float)):
        return float(text)
    match = _SIZE.match(str(text or ""))
    if not match:
        return None
    return float(match.group(1)) * _MULT.get((match.group(2) or "").upper(), 1)


def pct(part, whole) -> float | None:
    try:
        return round(100.0 * float(part) / float(whole), 1) if whole else None
    except (TypeError, ValueError):
        return None


def clock_skew_issues(date_header: str | None) -> list[dict]:
    """A server whose clock is off: from any HTTP response's Date header (InfluxDB, Qdrant, MinIO)."""
    import datetime as dt
    from email.utils import parsedate_to_datetime

    from engine.telemetry.probes.minio_dba import clock_issue
    try:
        server = parsedate_to_datetime(date_header).replace(tzinfo=None) if date_header else None
    except (TypeError, ValueError):
        return []
    return clock_issue((server - dt.datetime.utcnow()).total_seconds()) if server else []
