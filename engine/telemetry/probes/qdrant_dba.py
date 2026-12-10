"""Qdrant DBA checks beyond health: security, backups, memory sizing, payload indexes, cluster redundancy,
and endpoint-level query timings. Each finding carries a ready-to-run fix (curl against the Qdrant API).
Pure functions over data the probe already fetched; `security` and `snapshots` make their own calls."""
from __future__ import annotations

import datetime as dt
import re

import requests

from engine.telemetry.probes import issue

BIG_RAM_BYTES = 1024 ** 3          # vectors held in RAM above this: suggest quantization / on-disk
PAYLOAD_INDEX_POINTS = 10_000      # collections this big should index the payload fields they filter on
SNAPSHOT_MAX_AGE_DAYS = 7
SLOW_SEARCH_MS = 100


def _dims(info: dict) -> int:
    vec = ((info.get("config") or {}).get("params") or {}).get("vectors") or {}
    return vec.get("size") or sum((v or {}).get("size") or 0 for v in vec.values() if isinstance(v, dict))


def security(base: str, conn: dict) -> list[dict]:
    """Anyone on the network can read and delete vectors when no API key is enforced."""
    try:
        open_without_key = requests.get(f"{base}/collections", timeout=5,
                                        verify=not (conn.get("options") or {}).get("tls_insecure")).status_code == 200
    except requests.RequestException:
        return []
    if not open_without_key:
        return []
    return [issue("no_api_key", "warning", "No API key required", "لا يُطلب مفتاح API",
                  "Qdrant answers without an API key: anyone who can reach port 6333 can read, change or delete every collection.",
                  "يستجيب Qdrant دون مفتاح API: أي شخص يصل إلى المنفذ 6333 يمكنه قراءة كل المجموعات أو تغييرها أو حذفها.",
                  "Set an API key (and a read-only key for applications that only search), restart, then enter it here.",
                  "اضبط مفتاح API (ومفتاحًا للقراءة فقط للتطبيقات التي تبحث فقط)، وأعد التشغيل، ثم أدخله هنا.",
                  fix="# config/production.yaml (or environment variables) on the Qdrant server, then restart:\n"
                      "service:\n  api_key: <long-random-secret>\n  read_only_api_key: <another-secret>\n"
                      "# or: QDRANT__SERVICE__API_KEY=<long-random-secret>",
                  horizon="now", area="security")]


def snapshots(base: str, conn: dict, headers: dict, infos: dict[str, dict], now: dt.datetime) -> list[dict]:
    """Collections with data but no snapshot, or only old ones: nothing to restore from."""
    missing, stale = [], []
    for name, info in infos.items():
        if not info.get("points_count"):
            continue
        try:
            snaps = requests.get(f"{base}/collections/{name}/snapshots", headers=headers, timeout=5,
                                 verify=not (conn.get("options") or {}).get("tls_insecure")).json().get("result") or []
        except (requests.RequestException, ValueError):
            continue
        times = [dt.datetime.fromisoformat(s["creation_time"][:19]) for s in snaps if s.get("creation_time")]
        if not times:
            missing.append(name)
        elif (now - max(times)).days > SNAPSHOT_MAX_AGE_DAYS:
            stale.append((name, (now - max(times)).days))
    out = []
    if missing:
        cmds = "\n".join(f"curl -X POST '{base}/collections/{n}/snapshots'" for n in missing[:20])
        out.append(issue("no_snapshots", "warning", f"{len(missing)} collection(s) have never been backed up",
                         f"{len(missing)} مجموعة لم تُنسخ احتياطيًا قط",
                         "No snapshot exists for: " + ", ".join(missing[:20]) + ". If the disk or the collection is lost, the vectors must be re-embedded from source.",
                         "لا توجد لقطة لـ: " + "، ".join(missing[:20]) + ". عند فقد القرص أو المجموعة يجب إعادة توليد المتجهات من المصدر.",
                         "Take a snapshot now and schedule one daily; copy snapshots off the server.",
                         "خذ لقطة الآن وجدولها يوميًا؛ وانسخ اللقطات خارج الخادم.",
                         fix=cmds + "\n# then download: curl -O '" + base + "/collections/<name>/snapshots/<snapshot-name>'",
                         horizon="now", area="resilience", value=len(missing)))
    if stale:
        out.append(issue("stale_snapshots", "info", f"{len(stale)} collection(s) have only old snapshots",
                         f"{len(stale)} مجموعة لديها لقطات قديمة فقط",
                         "Newest snapshot older than a week: " + ", ".join(f"{n} ({d} days)" for n, d in stale[:20]) + ".",
                         "أحدث لقطة أقدم من أسبوع: " + "، ".join(f"{n} ({d} يومًا)" for n, d in stale[:20]) + ".",
                         "Schedule snapshots at least daily for collections that change.", "جدول اللقطات يوميًا على الأقل للمجموعات المتغيرة.",
                         fix="\n".join(f"curl -X POST '{base}/collections/{n}/snapshots'" for n, _ in stale[:20]),
                         horizon="1_3_months", area="resilience", value=len(stale)))
    return out


def sizing(base: str, infos: dict[str, dict], peers: int | None) -> list[dict]:
    out, heavy, unindexed, single = [], [], [], []
    for name, info in infos.items():
        cfg = info.get("config") or {}
        params = cfg.get("params") or {}
        points = info.get("points_count") or 0
        ram = points * _dims(info) * 4
        vec = params.get("vectors") or {}
        on_disk = vec.get("on_disk") if "size" in vec else all((v or {}).get("on_disk") for v in vec.values() if isinstance(v, dict))
        if ram >= BIG_RAM_BYTES and not cfg.get("quantization_config") and not on_disk:
            heavy.append((name, ram))
        if points >= PAYLOAD_INDEX_POINTS and not info.get("payload_schema"):
            unindexed.append(name)
        if (peers or 1) > 1 and (params.get("replication_factor") or 1) < 2:
            single.append(name)
    if heavy:
        out.append(issue("vectors_in_ram", "info", "Large collections keep full-size vectors in memory",
                         "مجموعات كبيرة تحتفظ بالمتجهات كاملة في الذاكرة",
                         "; ".join(f"{n}: about {r / 1024 ** 3:.1f} GiB of float32 vectors" for n, r in heavy[:10]) + ".",
                         "؛ ".join(f"{n}: نحو {r / 1024 ** 3:.1f} GiB من المتجهات" for n, r in heavy[:10]) + ".",
                         "Scalar quantization cuts vector memory about 4x with little loss in recall; keep originals on disk.",
                         "التكميم العددي يقلل ذاكرة المتجهات نحو 4 مرات مع خسارة طفيفة في الدقة؛ احتفظ بالأصل على القرص.",
                         fix="\n".join(f"curl -X PATCH '{base}/collections/{n}' -H 'Content-Type: application/json' -d "
                                       "'{\"quantization_config\": {\"scalar\": {\"type\": \"int8\", \"always_ram\": true}}, "
                                       "\"vectors\": {\"\": {\"on_disk\": true}}}'" for n, _ in heavy[:10]),
                         horizon="1_3_months", area="capacity", value=len(heavy)))
    if unindexed:
        out.append(issue("no_payload_index", "info", "Big collections have no payload index",
                         "مجموعات كبيرة بلا فهرس حمولة",
                         "Filtered searches on " + ", ".join(unindexed[:10]) + " check the payload of every candidate point.",
                         "عمليات البحث المرشَّحة في " + "، ".join(unindexed[:10]) + " تفحص حمولة كل نقطة مرشحة.",
                         "Index the payload fields your applications filter on (keyword, integer, datetime...).",
                         "افهرس حقول الحمولة التي تُرشِّح عليها تطبيقاتك (keyword وinteger وdatetime...).",
                         fix="\n".join(f"curl -X PUT '{base}/collections/{n}/index' -H 'Content-Type: application/json' -d "
                                       "'{\"field_name\": \"<field-you-filter-on>\", \"field_schema\": \"keyword\"}'" for n in unindexed[:10]),
                         horizon="3_6_months", area="performance", value=len(unindexed)))
    if single:
        out.append(issue("single_replica", "warning", "Cluster collections have one copy only",
                         "مجموعات العنقود بنسخة واحدة فقط",
                         "In a cluster, " + ", ".join(single[:10]) + " keep one replica: losing that peer loses the data.",
                         "في العنقود، تحتفظ " + "، ".join(single[:10]) + " بنسخة واحدة: فقد تلك العقدة يُفقد البيانات.",
                         "Raise replication_factor to 2 or more and let Qdrant copy the shards.",
                         "ارفع replication_factor إلى 2 أو أكثر ودع Qdrant ينسخ الأجزاء.",
                         fix="\n".join(f"curl -X PATCH '{base}/collections/{n}' -H 'Content-Type: application/json' -d "
                                       "'{\"params\": {\"replication_factor\": 2}}'" for n in single[:10]),
                         horizon="now", area="resilience", value=len(single)))
    return out


_ENDPOINT = re.compile(r'^rest_responses_(avg|max)_duration_seconds\{method="(\w+)",endpoint="([^"]+)",status="(\d+)"\}\s+([\d.eE+-]+)', re.M)
_COUNT = re.compile(r'^rest_responses_(total|fail_total)\{method="(\w+)",endpoint="([^"]+)",status="(\d+)"\}\s+([\d.eE+-]+)', re.M)


def endpoints(metrics_text: str) -> tuple[list[dict], list[dict]]:
    """Per API endpoint: calls, failures, average and slowest time (since the server started).
    Returns (rows for Query analysis, findings for slow or failing endpoints)."""
    rows: dict[tuple, dict] = {}
    for kind, method, ep, _status, value in _ENDPOINT.findall(metrics_text):
        r = rows.setdefault((method, ep), {"text": f"{method} {ep}", "runs": 0, "failed": 0, "avg_ms": None, "max_ms": None,
                                           "memory_bytes": None, "at": None, "advice": []})
        ms = round(float(value) * 1000, 2)
        if kind == "avg":
            r["avg_ms"] = max(r["avg_ms"] or 0, ms)
        else:
            r["max_ms"] = max(r["max_ms"] or 0, ms)
    for kind, method, ep, _status, value in _COUNT.findall(metrics_text):
        r = rows.get((method, ep))
        if r:
            r["runs" if kind == "total" else "failed"] += int(float(value))
    out = sorted(rows.values(), key=lambda r: -(r["max_ms"] or 0))
    issues = []
    for r in out:
        searchy = re.search(r"search|query|recommend|discover", r["text"])
        if searchy and (r["avg_ms"] or 0) > SLOW_SEARCH_MS:
            r["advice"].append({"key": "slow_search", "severity": "warning",
                                "title": {"en": "Slow searches", "ar": "بحث بطيء"},
                                "fix": {"en": "Average above 100 ms. Check the collection is indexed (green, indexed vectors), lower hnsw_ef for speed, enable quantization, and index the payload fields used in filters.",
                                        "ar": "المتوسط فوق 100 ms. تأكد أن المجموعة مفهرسة، وخفّض hnsw_ef للسرعة، وفعّل التكميم، وافهرس حقول الحمولة المستخدمة في الترشيح."}})
        if r["runs"] and r["failed"] / r["runs"] > 0.01:
            r["advice"].append({"key": "failing", "severity": "warning", "title": {"en": "Calls failing", "ar": "استدعاءات تفشل"},
                                "fix": {"en": f"{r['failed']} of {r['runs']} calls failed. Check the client's request body and the Qdrant log.",
                                        "ar": f"فشل {r['failed']} من {r['runs']} استدعاء. افحص جسم الطلب لدى العميل وسجل Qdrant."}})
    slow = [r for r in out if any(a["key"] == "slow_search" for a in r["advice"])]
    if slow:
        issues.append(issue("slow_searches", "warning", "Searches are slow", "عمليات البحث بطيئة",
                            "; ".join(f"{r['text']}: {r['avg_ms']:.0f} ms average" for r in slow[:5]) + ".",
                            "؛ ".join(f"{r['text']}: متوسط {r['avg_ms']:.0f} ms" for r in slow[:5]) + ".",
                            slow[0]["advice"][0]["fix"]["en"], slow[0]["advice"][0]["fix"]["ar"], horizon="query_analysis", area="queries"))
    return out[:15], issues
