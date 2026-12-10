"""
Decides WHICH open findings are alert-worthy and turns them into ONE
batched email, then marks them so the next cycle doesn't resend.

Deliberately separate from email_client.py (which knows nothing about
"findings" or "severity", only how to send/receive mail) and from the
in-app acknowledgement flow (api/routers/findings.py's acknowledge
endpoints), which is a fully independent concept - a user can dismiss the
in-app banner without any email ever being sent, and an email can go out
even if nobody has the web console open to acknowledge anything. The two
channels share the same underlying Finding row but track their own state
(alerted_at vs acknowledged_at - see shared/models.py).

Always batches everything due into ONE email per dispatch cycle rather
than one email per finding - several things tripping at once (e.g. a
correlated CPU+parallelism group) should read as one digest, not flood an
inbox with N separate messages.
"""
from __future__ import annotations

import datetime as dt
import html
import logging

from shared.brand import brand
from shared.config import AppConfig
from shared.models import Finding
from shared.notifications import email_client

logger = logging.getLogger(__name__)

_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}
_SEVERITY_COLOR = {"critical": "#e8562e", "warning": "#e8a93b", "info": "#5b8fc7"}


def _severities_at_or_above(min_severity: str) -> list[str]:
    threshold = _SEVERITY_ORDER.get(min_severity, 0)
    return [sev for sev, rank in _SEVERITY_ORDER.items() if rank <= threshold]


def _render_email(server_name: str, findings: list[Finding]) -> tuple[str, str, str]:
    """Returns (subject, body_text, body_html). Bilingual EN/AR shown
    side-by-side in the same message - matches this app's "always provide
    both _en and _ar" convention, and the reader's language
    preference isn't known ahead of time for an email recipient the way it
    is for a logged-in web session."""
    findings_sorted = sorted(findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 99))
    subject = f"[{server_name}] {len(findings_sorted)} new alert(s) need attention"

    text_lines = [f"{brand()['name']} - {server_name}", ""]
    html_rows = []
    for f in findings_sorted:
        text_lines.append(f"[{f.severity.upper()}] {f.server_name}: {f.title_en}")
        text_lines.append(f"  {f.description_en}")
        if f.recommendation_en:
            text_lines.append(f"  Recommendation: {f.recommendation_en}")
        text_lines.append("")

        color = _SEVERITY_COLOR.get(f.severity, "#5b8fc7")
        reco_html = (
            f'<div style="font-size:12px;color:#555;margin-top:6px;">'
            f'<b>Recommendation:</b> {f.recommendation_en}</div>'
            if f.recommendation_en
            else ""
        )
        html_rows.append(
            f'<tr><td style="padding:12px 16px;border-left:4px solid {color};'
            f'background:#f7f7f8;border-radius:4px;">'
            f'<div style="font-size:11px;text-transform:uppercase;letter-spacing:.04em;'
            f'color:{color};font-weight:600;">{f.severity} &middot; {html.escape(f.server_name)}</div>'
            f'<div style="font-size:15px;font-weight:600;margin:3px 0;color:#1a1a1a;">{f.title_en}</div>'
            f'<div style="font-size:13px;color:#333;line-height:1.5;">{f.description_en}</div>'
            f'{reco_html}'
            f'</td></tr><tr><td style="height:10px;line-height:10px;">&nbsp;</td></tr>'
        )

    body_text = "\n".join(text_lines)
    body_html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;max-width:640px;">'
        f'<h2 style="margin:0 0 4px;color:#1a1a1a;">{html.escape(brand()["name"])}</h2>'
        f'<p style="color:#666;margin:0 0 16px;font-size:13px;">'
        f'{server_name} &mdash; {len(findings_sorted)} new alert(s)</p>'
        f'<table role="presentation" style="width:100%;border-collapse:collapse;">'
        f'{"".join(html_rows)}</table>'
        '</div>'
    )
    return subject, body_text, body_html


def dispatch_new_alerts(app_cfg: AppConfig, db) -> int:
    """Finds open findings that qualify for alerting (severity at/above the
    configured threshold) and haven't been emailed yet, sends one batched
    email, and marks them so the next run doesn't resend. Call sites are
    responsible for committing the session (matches shared/db.py's
    session_scope() convention - this function itself never commits).

    Returns the number of findings just alerted on. Returns 0 (no-op) if
    alerts or the email channel are disabled, or if nothing new qualifies.
    On a send FAILURE, alerted_at is deliberately left untouched so the
    same findings are retried on the next scheduled check instead of being
    silently dropped."""
    alerts_cfg = app_cfg.alerts
    if not alerts_cfg.enabled or not alerts_cfg.channels.email:
        return 0

    severities = _severities_at_or_above(alerts_cfg.min_severity)
    now = dt.datetime.utcnow()
    cooldown = dt.timedelta(minutes=alerts_cfg.cooldown_minutes) if alerts_cfg.cooldown_minutes else None

    candidates = (
        db.query(Finding)
        .filter(
            Finding.status == "open",
            Finding.severity.in_(severities),
        )
        .all()
    )

    due = [
        f
        for f in candidates
        if f.alerted_at is None or (cooldown and (now - f.alerted_at) >= cooldown)
    ]
    if not due:
        return 0

    servers = sorted({f.server_name for f in due})
    scope = servers[0] if len(servers) == 1 else f"{len(servers)} servers"
    subject, body_text, body_html = _render_email(scope, due)
    sent = email_client.send_email(
        app_cfg.email,
        to=alerts_cfg.recipients,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
    )
    if not sent:
        return 0

    for f in due:
        f.alerted_at = now
    logger.info("Alert email dispatched for %d finding(s) on %s", len(due), scope)
    return len(due)
