"""The estate report: a manager- and auditor-friendly summary of a period (default 7 days). Used by
the console's printable Report page (GET /api/report) and by the optional weekly e-mail
(engine job `weekly_report`, reports.email in config). Deterministic: counts and lists only, no AI."""
from __future__ import annotations

import datetime as dt
import html

from shared.config import load_config
from shared.models import Finding, Node

SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}
# Finding keys that are about backups / recovery points, on any engine.
_BACKUP_HINTS = ("backup", "snapshot", "binlog_off", "binlog_retention", "no_wal_archive", "archive_",
                 "no_persistence", "oplog", "stale_save")
_SECURITY_HINTS = ("password", "auth", "security", "tls", "ssl", "sysadmin", "superuser", "orphan", "hba",
                   "open_access", "public_bucket", "api_key", "acl")


def _key(f: Finding) -> str:
    """The whole key, lower-case: node keys are "kind:key", SQL Server keys are "key:object"."""
    return f.finding_key.lower()


def area_of(f: Finding) -> str:
    area = (f.raw_data or {}).get("area") if isinstance(f.raw_data, dict) else None
    if area:
        return area
    k = _key(f).lower()
    if any(h in k for h in _BACKUP_HINTS):
        return "resilience"
    if any(h in k for h in _SECURITY_HINTS):
        return "security"
    if f.category == "query_analysis":
        return "queries"
    if f.category in ("1_3_months", "3_6_months"):
        return "capacity"
    return "performance"


def is_backup(f: Finding) -> bool:
    return any(h in _key(f).lower() for h in _BACKUP_HINTS)


def build(db, days: int = 7, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.utcnow()
    days = max(1, min(days, 30))
    start = now - dt.timedelta(days=days)
    sql_name = load_config().sql_server.name
    nodes = db.query(Node).filter(Node.kind != "sqlserver").all()
    names = [sql_name] + [n.name for n in nodes]

    open_f = db.query(Finding).filter(Finding.status == "open", Finding.server_name.in_(names)).all()
    opened = db.query(Finding).filter(Finding.detected_at >= start, Finding.server_name.in_(names)).count()
    resolved = (db.query(Finding).filter(Finding.status == "resolved", Finding.resolved_at >= start,
                                         Finding.server_name.in_(names)).count())
    by_db: dict[str, list[Finding]] = {n: [] for n in names}
    for f in open_f:
        by_db.setdefault(f.server_name, []).append(f)

    def status_of(name: str) -> str:
        node = next((n for n in nodes if n.name == name), None)
        if node is not None:
            return "paused" if not node.enabled else (node.last_status or "pending")
        sev = {f.severity for f in by_db.get(name, []) if f.severity in ("critical", "warning")}
        return "critical" if "critical" in sev else "warning" if sev else "ok"

    kinds = {n.name: n.kind for n in nodes}
    databases = []
    for name in names:
        fs = by_db.get(name, [])
        backup = [f for f in fs if is_backup(f) and f.severity in ("critical", "warning")]
        databases.append({
            "name": name, "kind": kinds.get(name, "sqlserver"), "status": status_of(name),
            "critical": sum(f.severity == "critical" for f in fs), "warning": sum(f.severity == "warning" for f in fs),
            "backup": "attention" if backup else "ok",
            "backup_issues": [{"en": f.title_en, "ar": f.title_ar} for f in backup[:3]],
        })
    databases.sort(key=lambda d: ({"down": 0, "critical": 1, "warning": 2}.get(d["status"], 3), -d["critical"], d["name"]))

    serious = [f for f in open_f if f.severity in ("critical", "warning")]
    serious.sort(key=lambda f: (SEVERITY_RANK.get(f.severity, 3), f.detected_at or now))
    by_area: dict[str, int] = {}
    for f in serious:
        by_area[area_of(f)] = by_area.get(area_of(f), 0) + 1
    forecasts = [f for f in open_f if "forecast" in f.finding_key]

    statuses = [d["status"] for d in databases]
    return {
        "generated_at": now.isoformat(), "days": days, "start": start.isoformat(), "end": now.isoformat(),
        "totals": {"databases": len(databases), **{s: statuses.count(s) for s in ("ok", "warning", "critical", "down", "paused", "pending")}},
        "findings": {"opened": opened, "resolved": resolved,
                     "open_critical": sum(f.severity == "critical" for f in open_f),
                     "open_warning": sum(f.severity == "warning" for f in open_f),
                     "with_fix": sum(bool(f.fix_sql) for f in serious)},
        "by_area": by_area,
        "backups": {"ok": sum(d["backup"] == "ok" for d in databases), "attention": sum(d["backup"] == "attention" for d in databases)},
        "databases": databases,
        "top": [{"database": f.server_name, "severity": f.severity, "title_en": f.title_en, "title_ar": f.title_ar,
                 "area": area_of(f), "has_fix": bool(f.fix_sql), "since": f.detected_at.isoformat() if f.detected_at else None}
                for f in serious[:12]],
        "forecasts": [{"database": f.server_name, "severity": f.severity, "title_en": f.title_en, "title_ar": f.title_ar}
                      for f in forecasts[:10]],
    }


def render_email(r: dict, console_url: str = "") -> tuple[str, str, str]:
    """(subject, plain text, HTML) in English; the console page has both languages."""
    t, f = r["totals"], r["findings"]
    subject = (f"Database estate report: {t['databases']} databases, {t['critical'] + t['down']} critical or down, "
               f"{f['open_critical']} critical findings")
    lines = [subject, "", f"Period: last {r['days']} days",
             f"Findings opened {f['opened']}, resolved {f['resolved']}; open now: {f['open_critical']} critical, "
             f"{f['open_warning']} warning ({f['with_fix']} with a ready-to-run fix)",
             f"Backups: {r['backups']['ok']} fine, {r['backups']['attention']} need attention", "", "Databases:"]
    lines += [f"  {d['name']} ({d['kind']}): {d['status']}, {d['critical']} critical, {d['warning']} warning, backups {d['backup']}"
              for d in r["databases"]]
    lines += ["", "Most important open findings:"] + [f"  [{x['severity']}] {x['database']}: {x['title_en']}" for x in r["top"]]
    if console_url:
        lines += ["", f"Full report: {console_url.rstrip('/')}/report"]
    text = "\n".join(lines)

    e = html.escape
    rows = "".join(f"<tr><td>{e(d['name'])}</td><td>{e(d['kind'])}</td><td>{e(d['status'])}</td><td>{d['critical']}</td>"
                   f"<td>{d['warning']}</td><td>{e(d['backup'])}</td></tr>" for d in r["databases"])
    top = "".join(f"<li><b>{e(x['severity'])}</b> {e(x['database'])}: {e(x['title_en'])}</li>" for x in r["top"])
    link = f'<p><a href="{e(console_url.rstrip("/"))}/report">Open the full report</a></p>' if console_url else ""
    body = (f"<h2>{e(subject)}</h2><p>Last {r['days']} days. Findings opened {f['opened']}, resolved {f['resolved']}. "
            f"Open now: {f['open_critical']} critical, {f['open_warning']} warning ({f['with_fix']} with a fix). "
            f"Backups: {r['backups']['ok']} fine, {r['backups']['attention']} need attention.</p>"
            f"<table border='1' cellpadding='4' cellspacing='0'><tr><th>Database</th><th>Engine</th><th>Status</th>"
            f"<th>Critical</th><th>Warning</th><th>Backups</th></tr>{rows}</table><h3>Most important open findings</h3>"
            f"<ul>{top}</ul>{link}")
    return subject, text, body


def _selftest() -> None:
    f = Finding(finding_key="mysql:binlog_off", category="node_intel", severity="warning", title_en="x", title_ar="x",
                status="open", server_name="db1")
    assert is_backup(f) and area_of(f) == "resilience"
    g = Finding(finding_key="redis:no_password", category="node", severity="critical", title_en="y", title_ar="y",
                status="open", server_name="db2", raw_data={"area": "security"})
    assert not is_backup(g) and area_of(g) == "security"
    sql = Finding(finding_key="backup_full_stale:Sales", category="immediate", severity="critical", title_en="z",
                  title_ar="z", status="open", server_name="sql1")
    assert is_backup(sql) and area_of(sql) == "resilience"
    s, text, body = render_email({"totals": {"databases": 2, "critical": 1, "down": 0}, "days": 7,
                                  "findings": {"opened": 3, "resolved": 1, "open_critical": 1, "open_warning": 1, "with_fix": 1},
                                  "backups": {"ok": 1, "attention": 1},
                                  "databases": [{"name": "db<1>", "kind": "mysql", "status": "warning", "critical": 0,
                                                 "warning": 1, "backup": "attention"}],
                                  "top": [], "forecasts": []}, "http://console")
    assert "db&lt;1&gt;" in body and "http://console/report" in text and s.startswith("Database estate report")
    print("report self-check ok")


if __name__ == "__main__":
    _selftest()
