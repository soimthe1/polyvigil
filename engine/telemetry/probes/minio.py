"""MinIO (S3-compatible object storage) over HTTP: liveness, write quorum, capacity, buckets, objects,
offline drives/nodes and S3 request rates from its Prometheus endpoint (/minio/v2/metrics/*).

The metrics endpoint wants a bearer token: a JWT (HS512) signed with the secret key, subject = access key,
issuer "prometheus" - the same token `mc admin prometheus generate` prints. Without keys it works only
when the server sets MINIO_PROMETHEUS_AUTH_TYPE=public.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time

from engine.telemetry.probes import http_base, http_get, issue, minio_dba

MAX_BUCKETS = 100
_LINE = re.compile(r"^([a-zA-Z_:][\w:]*)(\{[^}]*\})?\s+([\d.eE+-]+|NaN)", re.M)
_LABEL = re.compile(r'(\w+)="([^"]*)"')


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def prometheus_token(access_key: str, secret_key: str, ttl_s: int = 3600) -> str:
    # ponytail: 1 h lifetime tolerates server clocks running ahead (seen: 15 min); made fresh every check.
    header = _b64(json.dumps({"alg": "HS512", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"exp": int(time.time()) + ttl_s, "sub": access_key, "iss": "prometheus"}).encode())
    sig = hmac.new(secret_key.encode(), f"{header}.{claims}".encode(), hashlib.sha512).digest()
    return f"{header}.{claims}.{_b64(sig)}"


def parse(text: str) -> list[tuple[str, dict, float]]:
    """Prometheus text format -> [(name, labels, value)]."""
    out = []
    for name, labels, value in _LINE.findall(text):
        if value != "NaN":
            out.append((name, dict(_LABEL.findall(labels or "")), float(value)))
    return out


def _sum(rows, name, **match) -> float | None:
    vals = [v for n, lab, v in rows if n == name and all(lab.get(k) == x for k, x in match.items())]
    return sum(vals) if vals else None


def collect(conn: dict) -> dict:
    base = http_base(conn, 9000)
    http_get(f"{base}/minio/health/live", conn)  # raises when the server is down
    headers = {}
    if conn.get("username") and conn.get("password"):
        headers["Authorization"] = f"Bearer {prometheus_token(conn['username'], conn['password'])}"
    rows = parse(http_get(f"{base}/minio/v2/metrics/cluster", conn, headers=headers).text)
    try:
        bucket_rows = parse(http_get(f"{base}/minio/v2/metrics/bucket", conn, headers=headers).text)
    except Exception:  # noqa: BLE001 - older servers report buckets in the cluster set
        bucket_rows = rows

    # Write quorum: 200 = the cluster can take writes safely, 503 = it cannot.
    import requests
    try:
        quorum_ok = requests.get(f"{base}/minio/health/cluster", timeout=6,
                                 verify=not (conn.get("options") or {}).get("tls_insecure")).status_code == 200
    except requests.RequestException:
        quorum_ok = None

    total = _sum(rows, "minio_cluster_capacity_usable_total_bytes")
    free = _sum(rows, "minio_cluster_capacity_usable_free_bytes")
    version = next((lab.get("version", "") for n, lab, _ in rows if n == "minio_software_version_info"), "")
    metrics = {
        "buckets": _sum(rows, "minio_cluster_bucket_total"),
        "objects": _sum(rows, "minio_cluster_usage_object_total"),
        "data_bytes": _sum(rows, "minio_cluster_usage_total_bytes"),
        "capacity_bytes": total,
        "disk_free_pct": round(100.0 * free / total, 1) if total and free is not None else None,
        "drives_offline": _sum(rows, "minio_cluster_drive_offline_total"),
        "nodes_offline": _sum(rows, "minio_cluster_nodes_offline_total"),
        "uptime_s": max((v for n, _, v in rows if n == "minio_node_process_uptime_seconds"), default=None),
        "_requests": _sum(rows, "minio_s3_requests_total"),
        # 5xx only: 4xx (missing key, denied) are the client's business, not the server's health.
        "_server_errors": _sum(rows, "minio_s3_requests_5xx_errors_total") or 0.0,
    }
    metrics = {k: v for k, v in metrics.items() if v is not None}

    inventory = []
    for name in sorted({lab["bucket"] for n, lab, _ in bucket_rows if "bucket" in lab})[:MAX_BUCKETS]:
        inventory.append({
            "name": name,
            "objects": _sum(bucket_rows, "minio_bucket_usage_object_total", bucket=name),
            "size_bytes": _sum(bucket_rows, "minio_bucket_usage_total_bytes", bucket=name),
            "quota_bytes": _sum(bucket_rows, "minio_bucket_quota_total_bytes", bucket=name),
            "_requests": _sum(bucket_rows, "minio_bucket_requests_total", bucket=name),
        })

    issues = []
    if quorum_ok is False:
        issues.append(issue("write_quorum", "critical", "Object storage has lost write quorum",
                            "فقد تخزين الكائنات نصاب الكتابة",
                            "Too many drives or nodes are offline: new uploads fail or are not stored safely.",
                            "عدد كبير من الأقراص أو العقد غير متصل: تفشل عمليات الرفع الجديدة أو لا تُخزَّن بأمان.",
                            "Bring the offline drives or nodes back (mc admin info shows which) before adding load.",
                            "أعد الأقراص أو العقد غير المتصلة (يعرضها mc admin info) قبل زيادة الحمل."))
    for item in minio_dba.bucket_checks(base, conn, inventory):
        if (item.get("fix") or "").startswith("mc "):  # every mc command needs the alias once
            item["fix"] = minio_dba.setup_alias(base, conn.get("username")) + "\n" + item["fix"]
        issues.append(item)
    return {"version": version, "metrics": metrics, "issues": issues,
            "info": {"inventory": sorted(inventory, key=lambda r: -(r["size_bytes"] or 0))}}
