"""The AI-DBA layer every database gets, whatever its engine: looks at each node's 7-day history
(node_samples) and its open findings, and does what a DBA does between incidents.

  forecast      metrics with a limit (memory %, disk free %, ...) heading for it -> "in N days"
  anomaly       latency / load far outside this database's own normal; traffic that suddenly stops
  stability     availability under 99 % in 24 h; flapping between states
  transport     connection not encrypted (security)
  assessment    a short written verdict with prioritised actions (AI, template fallback), stored as the
                node's HealthSummary row and shown on its page

Findings go in category "node_intel" (resolved here, not by the per-check runner). Deterministic rules
decide WHAT is wrong; the model only words the assessment, never decides a number.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import statistics

from engine.analyzers.common import auto_resolve_stale, upsert_finding
from engine.telemetry import correlate
from engine.telemetry.kinds import FAMILIES, KINDS
from shared.config import AppConfig
from shared.db import session_scope
from shared.models import Finding, HealthSummary, Node, NodeSample
from shared.narrative import generator

logger = logging.getLogger(__name__)
CATEGORY = "node_intel"
HISTORY_DAYS = 7
FORECAST_DAYS = 30
TLS_HELP = {
    "neo4j": ("Use bolt+s (server certificate) in the connection; enable server.bolt.tls_level=REQUIRED.",
              "استخدم bolt+s (شهادة الخادم) في الاتصال؛ فعّل server.bolt.tls_level=REQUIRED."),
    "memgraph": ("Start Memgraph with --bolt-cert-file and --bolt-key-file, then connect with bolt+s.",
                 "شغّل Memgraph مع --bolt-cert-file و--bolt-key-file ثم اتصل عبر bolt+s."),
    "qdrant": ("Set service.enable_tls: true with a certificate in Qdrant's config, then tick 'Use TLS' here.",
               "اضبط service.enable_tls: true مع شهادة في إعدادات Qdrant، ثم فعّل 'استخدام TLS' هنا."),
    "influxdb": ("Start influxdb3 with --tls-cert and --tls-key, then tick 'Use TLS' here.",
                 "شغّل influxdb3 مع --tls-cert و--tls-key، ثم فعّل 'استخدام TLS' هنا."),
    "elasticsearch": ("Turn on xpack.security.http.ssl (certificates from elasticsearch-certutil), then tick 'Use TLS' here.",
                      "فعّل xpack.security.http.ssl (شهادات من elasticsearch-certutil)، ثم فعّل 'استخدام TLS' هنا."),
    "clickhouse": ("Enable https_port with certificateFile/privateKeyFile in config.d (and close http_port), then tick 'Use TLS' here.",
                   "فعّل https_port مع certificateFile/privateKeyFile في config.d (وأغلق http_port)، ثم فعّل 'استخدام TLS' هنا."),
    "redis": ("Start Redis with tls-port, tls-cert-file and tls-key-file (port 0 to close plain text), then tick 'Use TLS' here.",
              "شغّل Redis مع tls-port وtls-cert-file وtls-key-file (port 0 لإغلاق النص الصريح)، ثم فعّل 'استخدام TLS' هنا."),
    "mysql": ("Give the server ssl_cert / ssl_key (MySQL 8 creates its own at first start), set require_secure_transport=ON, then tick 'Use TLS' here.",
              "زوّد الخادم بـ ssl_cert وssl_key (ينشئها MySQL 8 تلقائيًا عند أول تشغيل)، واضبط require_secure_transport=ON، ثم فعّل 'استخدام TLS' هنا."),
    "postgres": ("Set ssl = on with ssl_cert_file / ssl_key_file in postgresql.conf, change pg_hba.conf 'host' lines to 'hostssl', reload, then tick 'Use TLS' here.",
                 "اضبط ssl = on مع ssl_cert_file وssl_key_file في postgresql.conf، وغيّر أسطر 'host' في pg_hba.conf إلى 'hostssl'، وأعد التحميل، ثم فعّل 'استخدام TLS' هنا."),
    "mongodb": ("Configure net.tls.mode: requireTLS with certificateKeyFile in mongod.conf and restart, then tick 'Use TLS' here.",
                "اضبط net.tls.mode: requireTLS مع certificateKeyFile في mongod.conf وأعد التشغيل، ثم فعّل 'استخدام TLS' هنا."),
    "minio": ("Put public.crt and private.key in MinIO's certs folder (~/.minio/certs) and restart; then tick 'Use TLS'.",
              "ضع public.crt وprivate.key في مجلد شهادات MinIO (~/.minio/certs) وأعد التشغيل؛ ثم فعّل 'استخدام TLS'."),
}


def _issue(key, severity, t_en, t_ar, d_en, d_ar, r_en, r_ar, *, horizon="now", area="availability", fix=None, value=None):
    return {"key": key, "severity": severity, "title_en": t_en, "title_ar": t_ar, "detail_en": d_en, "detail_ar": d_ar,
            "rec_en": r_en, "rec_ar": r_ar, "horizon": horizon, "area": area, "fix": fix, "value": value}


def _hourly(samples: list[NodeSample], key: str) -> list[tuple[float, float]]:
    """(hours since first sample, hourly mean) for one metric."""
    buckets: dict[dt.datetime, list[float]] = {}
    for s in samples:
        v = (s.metrics or {}).get(key)
        if isinstance(v, (int, float)):
            buckets.setdefault(s.captured_at.replace(minute=0, second=0, microsecond=0), []).append(float(v))
    if not buckets:
        return []
    t0 = min(buckets)
    return [((t - t0).total_seconds() / 3600, sum(v) / len(v)) for t, v in sorted(buckets.items())]


def slope_per_day(points: list[tuple[float, float]]) -> float | None:
    """Least-squares slope (per day) over at least 24 hourly points spanning a day."""
    if len(points) < 24 or points[-1][0] - points[0][0] < 24:
        return None
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    den = sum((p[0] - mx) ** 2 for p in points)
    return None if den == 0 else 24 * sum((p[0] - mx) * (p[1] - my) for p in points) / den


def forecasts(spec: dict, samples: list[NodeSample], current: dict) -> list[dict]:
    out = []
    for m in spec["metrics"]:
        limit = m.get("warn") if m.get("warn") is not None else m.get("crit")
        value = current.get(m["key"])
        if limit is None or m["unit"] not in ("pct",) or not isinstance(value, (int, float)):
            continue
        above = m["dir"] == "above"
        if (value >= limit) if above else (value <= limit):
            continue  # already breached: the threshold finding covers it
        slope = slope_per_day(_hourly(samples, m["key"]))
        if not slope or (slope <= 0 if above else slope >= 0):
            continue
        days = (limit - value) / slope if above else (value - limit) / -slope
        if days > FORECAST_DAYS:
            continue
        label_en, label_ar = m["label"]["en"], m["label"]["ar"]
        out.append(_issue(
            f"forecast:{m['key']}", "warning" if days <= 7 else "info",
            f"{label_en} reaches {limit:g}% in about {days:.0f} days", f"{label_ar} يبلغ {limit:g}% خلال {days:.0f} يومًا تقريبًا",
            f"Now {value:.1f}%, moving {abs(slope):.2f} points a day over the last {HISTORY_DAYS} days.",
            f"الآن {value:.1f}%، ويتغير {abs(slope):.2f} نقطة يوميًا خلال آخر {HISTORY_DAYS} أيام.",
            m["rec"]["en"] or "Plan capacity before the limit is reached.", m["rec"]["ar"] or "خطط للسعة قبل بلوغ الحد.",
            horizon="1_3_months", area="capacity", value=round(days, 1)))
    return out


def anomalies(spec: dict, samples: list[NodeSample]) -> list[dict]:
    """Current level vs this database's own 7-day normal (median and spread), so a busy server and a
    quiet one are each judged against themselves."""
    out = []
    recent_cut = samples[-1].captured_at - dt.timedelta(minutes=30) if samples else None
    keys = [m for m in spec["metrics"] if m["unit"] in ("ms", "per_sec")]
    keys.append({"key": "latency_ms", "unit": "ms", "label": {"en": "Network latency", "ar": "زمن الشبكة"}})
    for m in keys:
        hist = [s.metrics.get(m["key"]) for s in samples if s.captured_at < recent_cut and isinstance((s.metrics or {}).get(m["key"]), (int, float))]
        now = [s.metrics.get(m["key"]) for s in samples[-5:] if isinstance((s.metrics or {}).get(m["key"]), (int, float))]
        if len(hist) < 60 or len(now) < 3:
            continue
        med = statistics.median(hist)
        mad = statistics.median(abs(v - med) for v in hist) or 0.0
        cur = statistics.median(now)
        label_en, label_ar = m["label"]["en"], m["label"]["ar"]
        unit = " ms" if m["unit"] == "ms" else " /s"
        floor = 50 if m["unit"] == "ms" else 1
        if cur > floor and cur > max(3 * med, med + 8 * mad):
            out.append(_issue(f"anomaly_high:{m['key']}", "warning",
                              f"{label_en} is far above normal", f"{label_ar} أعلى بكثير من المعتاد",
                              f"Now {cur:.1f}{unit}; normal for this database is about {med:.1f}{unit} (7-day median).",
                              f"الآن {cur:.1f}{unit}؛ المعتاد لهذه القاعدة نحو {med:.1f}{unit} (وسيط 7 أيام).",
                              "Check what changed: new workload, a batch job, a slow disk or network.",
                              "افحص ما تغيّر: حمل جديد أو مهمة دفعية أو قرص أو شبكة بطيئة.",
                              area="performance", value=cur))
        traffic = any(w in m["key"] for w in ("write", "request", "quer", "ops"))
        problem = any(w in m["key"] for w in ("fail", "error", "reject", "conflict", "timed_out", "scan", "sort", "fault", "evict"))
        if m["unit"] == "per_sec" and traffic and not problem and med >= 0.5 and cur < 0.05 * med:  # less of a problem is good news
            out.append(_issue(f"anomaly_stopped:{m['key']}", "warning",
                              f"{label_en} has almost stopped", f"{label_ar} توقف تقريبًا",
                              f"Now {cur:.2f}{unit}; normally about {med:.1f}{unit}. Clients may have lost their connection or a feed has stopped.",
                              f"الآن {cur:.2f}{unit}؛ والمعتاد نحو {med:.1f}{unit}. ربما فقد العملاء الاتصال أو توقف مصدر بيانات.",
                              "Check the applications and collectors that write to or query this database.",
                              "افحص التطبيقات والمجمِّعات التي تكتب إلى هذه القاعدة أو تستعلم منها.",
                              area="availability", value=cur))
    return out


def stability(samples: list[NodeSample], now: dt.datetime) -> list[dict]:
    day = [s for s in samples if s.captured_at >= now - dt.timedelta(hours=24)]
    out = []
    if len(day) >= 20:
        up = 100.0 * sum(1 for s in day if s.status != "down") / len(day)
        if up < 99:
            out.append(_issue("availability_24h", "critical" if up < 95 else "warning",
                              f"Reachable only {up:.1f}% of the last 24 hours", f"متاحة {up:.1f}% فقط خلال آخر 24 ساعة",
                              f"{sum(1 for s in day if s.status == 'down')} of {len(day)} checks could not connect.",
                              f"{sum(1 for s in day if s.status == 'down')} من {len(day)} فحصًا لم تتصل.",
                              "Look at the server's restarts, resource limits and the network path in that window.",
                              "راجع عمليات إعادة التشغيل وحدود الموارد ومسار الشبكة في تلك الفترة.", value=round(up, 2)))
        changes = sum(1 for a, b in zip(day, day[1:]) if a.status != b.status)
        if changes >= 8:
            out.append(_issue("flapping", "warning", f"State changed {changes} times in 24 hours",
                              f"تغيّرت الحالة {changes} مرة خلال 24 ساعة",
                              "A database that keeps switching between states usually sits right on a limit.",
                              "القاعدة التي تتبدل حالتها باستمرار تكون عادةً على حافة حد ما.",
                              "Find the metric that crosses its threshold back and forth and fix the cause, not the alert.",
                              "حدّد المقياس الذي يعبر حده ذهابًا وإيابًا وعالج السبب لا التنبيه.", value=changes))
    return out


def transport(node: Node) -> list[dict]:
    opts = node.options or {}
    encrypted = opts.get("tls") or str(opts.get("scheme", "")).endswith(("+s", "+ssc"))
    if encrypted or node.kind not in TLS_HELP:
        return []
    en, ar = TLS_HELP[node.kind]
    return [_issue("unencrypted", "info", "Connection is not encrypted", "الاتصال غير مشفَّر",
                   "Credentials and data travel in clear text between clients and this database. Under GDPR, personal "
                   "data in transit should be encrypted.",
                   "تنتقل بيانات الدخول والبيانات نصًا واضحًا بين العملاء وهذه القاعدة. وفق GDPR يجب تشفير البيانات الشخصية أثناء النقل.",
                   en, ar, horizon="3_6_months", area="security")]


_ASSESS_PROMPT = """You are a senior DBA for {engine} ({family} database). Write the assessment a DBA would hand \\
over for the database "{name}", using ONLY the facts below - no invented numbers or names.

Facts (JSON): {facts}

Return JSON only: {{"summary_en": "...", "summary_ar": "..."}}. Each summary: first sentence = overall state; \\
then the 1-3 most important actions in priority order, each concrete (what to do, why). 3-5 sentences, plain \\
language, no headings, no markdown. summary_ar is the same in Arabic."""


def assessment(node: Node, findings: list[Finding], growth: dict) -> tuple[str, str, str, str]:
    """(status, summary_en, summary_ar, source)."""
    spec = KINDS[node.kind]
    crit = [f for f in findings if f.severity == "critical"]
    warn = [f for f in findings if f.severity == "warning"]
    status = "critical" if crit or node.last_status == "down" else "warning" if warn or node.last_status == "warning" else "healthy"
    order = sorted(findings, key=lambda f: {"critical": 0, "warning": 1}.get(f.severity, 2))
    top = order[:3]
    if node.last_status == "down":
        base_en = f"{node.name} cannot be reached: {node.last_error or 'no answer'}. Restore the service before anything else."
        base_ar = f"تعذر الوصول إلى {node.name}: {node.last_error or 'لا استجابة'}. أعد الخدمة قبل أي شيء آخر."
    elif top:
        base_en = f"{node.name} needs attention. First: " + "; then ".join(f"{f.title_en.split(': ', 1)[-1]} - {f.recommendation_en or ''}".strip(" -") for f in top) + "."
        base_ar = f"{node.name} يحتاج إلى اهتمام. أولًا: " + "؛ ثم ".join(f"{f.title_ar.split(': ', 1)[-1]} - {f.recommendation_ar or ''}".strip(" -") for f in top) + "."
    else:
        base_en = f"{node.name} is healthy: every check is within its limits and nothing needs action."
        base_ar = f"{node.name} سليمة: كل الفحوص ضمن حدودها ولا شيء يحتاج إلى إجراء."
    if not findings and node.last_status != "down":
        return status, base_en, base_ar, "template"
    metrics = {k: v for k, v in (node.last_metrics or {}).items() if not k.startswith("_") and isinstance(v, (int, float, str))}
    facts = {"state": node.last_status, "error": node.last_error, "metrics": metrics, "growth_per_week": growth,
             "open_issues": [{"severity": f.severity, "area": (f.raw_data or {}).get("area"), "title": f.title_en,
                              "detail": f.description_en, "recommendation": f.recommendation_en} for f in order[:10]]}
    try:
        raw = generator._complete(_ASSESS_PROMPT.format(engine=spec["label"], family=FAMILIES[spec["family"]]["en"],
                                                       name=node.name, facts=json.dumps(facts, default=str)[:12000]))
        data = generator._extract_json(generator._strip_reasoning(raw))
        if data.get("summary_en") and data.get("summary_ar"):
            return status, data["summary_en"].strip(), data["summary_ar"].strip(), "llm"
    except Exception as exc:  # noqa: BLE001 - the template stands
        logger.info("Assessment for %s fell back to the template: %s", node.name, exc)
    return status, base_en, base_ar, "template"


def _growth(spec: dict, samples: list[NodeSample]) -> dict:
    out = {}
    for m in spec["metrics"]:
        if m["key"] in ("data_bytes", "points", "objects", "graph_nodes", "relationships", "docs", "rows", "keys"):
            s = slope_per_day(_hourly(samples, m["key"]))
            if s:
                out[m["label"]["en"]] = round(7 * s, 1)
    return out


def run(app_cfg: AppConfig) -> None:
    now = dt.datetime.utcnow()
    since = now - dt.timedelta(days=HISTORY_DAYS)
    with session_scope() as db:
        for node in db.query(Node).filter(Node.enabled.is_(True)).all():
            spec = KINDS.get(node.kind)
            if not spec or node.kind == "sqlserver":
                continue  # SQL Server has its own analyzers and verdict
            samples = (db.query(NodeSample).filter(NodeSample.node_id == node.id, NodeSample.captured_at >= since)
                       .order_by(NodeSample.captured_at).all())
            issues = []
            if node.last_status != "down":
                issues += forecasts(spec, samples, node.last_metrics or {})
                issues += anomalies(spec, samples)
            issues += stability(samples, now) + transport(node)
            keys = set()
            for item in issues:
                key = f"{node.kind}:{item['key']}"
                keys.add(key)
                upsert_finding(
                    db, server_name=node.name, category=CATEGORY, severity=item["severity"], finding_key=key,
                    title_en=f"{node.name}: {item['title_en']}", title_ar=f"{node.name}: {item['title_ar']}",
                    description_en=item["detail_en"], description_ar=item["detail_ar"],
                    recommendation_en=item["rec_en"], recommendation_ar=item["rec_ar"],
                    metric_value=item.get("value"), fix_sql=item.get("fix"),
                    raw_data={"node_id": node.id, "kind": node.kind, "kind_label": spec["label"],
                              "horizon": item["horizon"], "area": item["area"]})
            db.flush()
            auto_resolve_stale(db, server_name=node.name, category=CATEGORY, active_keys=keys)
            db.flush()

            open_findings = db.query(Finding).filter(Finding.server_name == node.name, Finding.status == "open").all()
            row = db.get(HealthSummary, node.name)
            counts = [sum(1 for f in open_findings if f.severity == s) for s in ("critical", "warning", "info")]
            if row and row.generated_at and now - row.generated_at < dt.timedelta(minutes=55)                     and [row.critical_count, row.warning_count, row.info_count] == counts:
                continue  # nothing changed: keep the last assessment (saves a model call)
            status, en, ar, source = assessment(node, open_findings, _growth(spec, samples))
            row = row or HealthSummary(server_name=node.name)
            db.add(row)
            row.status, row.summary_en, row.summary_ar, row.narrative_source = status, en, ar, source
            row.critical_count = sum(1 for f in open_findings if f.severity == "critical")
            row.warning_count = sum(1 for f in open_findings if f.severity == "warning")
            row.info_count = sum(1 for f in open_findings if f.severity == "info")
            row.generated_at = now
            db.commit()
        db.flush()
        logger.info("node intelligence: %d root-cause group(s)", correlate.run(db, now))
