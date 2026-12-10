"""
Generic SMTP (send) / POP3 (receive) email client, driven entirely by
shared.config.EmailConfig.

Deliberately NOT alert-specific - this module has no idea what a "finding"
or a "severity" is. It's a plain, reusable mail client, the same way
engine/connectors wraps SQL Server/InfluxDB/Qdrant as thin, swappable
clients around one external service. shared/notifications/alert_dispatch.py
is the only thing in this codebase today that calls send_email() for a
specific reason (new critical findings) - a future feature (a weekly
digest, a "reply to acknowledge" inbox, or even a completely different app
sharing this same mailbox) can reuse send_email()/fetch_recent_emails()
directly instead of writing a second SMTP/POP3 client from scratch.

Every function here follows the same contract as the other connectors:
never raise out into a caller's collection/analysis cycle. Failures are
logged and reported back as a plain False/[] - an email outage should
degrade this app exactly like an LLM or Qdrant outage does: gracefully,
never fatally.
"""
from __future__ import annotations

import logging
import poplib
import smtplib
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from shared.config import EmailConfig

logger = logging.getLogger(__name__)


def send_email(
    cfg: EmailConfig,
    *,
    to: list[str],
    subject: str,
    body_text: str,
    body_html: str | None = None,
) -> bool:
    """Sends one email via the configured SMTP server. Returns True on
    success, False on any failure (disabled, misconfigured, no recipients,
    or a real connection/auth error) - always logged, never raised."""
    if not cfg.enabled or not cfg.smtp:
        logger.info("Email service disabled or not configured - skipping send: %s", subject)
        return False
    if not to:
        logger.warning("send_email('%s') called with no recipients - skipping", subject)
        return False

    smtp_cfg = cfg.smtp
    msg = MIMEMultipart("alternative")
    msg["Subject"] = str(Header(subject, "utf-8"))
    msg["From"] = f"{smtp_cfg.from_name} <{smtp_cfg.from_address}>"
    msg["To"] = ", ".join(to)
    msg.attach(MIMEText(body_text, "plain", "utf-8"))
    if body_html:
        msg.attach(MIMEText(body_html, "html", "utf-8"))

    try:
        server = _connect_smtp(smtp_cfg)
        try:
            if smtp_cfg.username:
                server.login(smtp_cfg.username, smtp_cfg.password)
            server.sendmail(smtp_cfg.from_address, to, msg.as_string())
        finally:
            server.quit()
        logger.info("Email sent to %s: %s", ", ".join(to), subject)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Email send failed ('%s'): %s", subject, exc)
        return False


def check_smtp_reachable(cfg: EmailConfig) -> tuple[bool, str]:
    """Lightweight connectivity probe: connects (and logs in, if credentials
    are configured) then disconnects without sending anything. Same pattern
    as the Ollama/Qdrant reachability probes in engine/startup_checks.py and
    api/routers/meta.py - config saying 'enabled' proves nothing about
    whether the mail server is actually reachable right now."""
    if not cfg.enabled or not cfg.smtp:
        return False, "disabled"
    smtp_cfg = cfg.smtp
    try:
        server = _connect_smtp(smtp_cfg, timeout_override=5)
        try:
            if smtp_cfg.username:
                server.login(smtp_cfg.username, smtp_cfg.password)
        finally:
            server.quit()
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _connect_smtp(smtp_cfg, timeout_override: int | None = None) -> smtplib.SMTP:
    timeout = timeout_override or smtp_cfg.timeout_seconds
    if smtp_cfg.use_ssl:
        server = smtplib.SMTP_SSL(smtp_cfg.host, smtp_cfg.port, timeout=timeout)
    else:
        server = smtplib.SMTP(smtp_cfg.host, smtp_cfg.port, timeout=timeout)
        if smtp_cfg.use_tls:
            server.starttls()
    return server


def fetch_recent_emails(cfg: EmailConfig, limit: int = 10) -> list[dict]:
    """Reads the most recent messages from the configured POP3 mailbox.
    NOT used anywhere in this app today (alerts are send-only) - wired up
    so a future feature, or another app sharing this same mailbox, can read
    mail through the identical config section instead of standing up a
    second client. Returns [] and logs a warning on any failure, same
    best-effort contract as send_email()."""
    if not cfg.enabled or not cfg.pop3.enabled:
        return []
    pop_cfg = cfg.pop3
    try:
        if pop_cfg.use_ssl:
            conn = poplib.POP3_SSL(pop_cfg.host, pop_cfg.port, timeout=pop_cfg.timeout_seconds)
        else:
            conn = poplib.POP3(pop_cfg.host, pop_cfg.port, timeout=pop_cfg.timeout_seconds)
        try:
            conn.user(pop_cfg.username)
            conn.pass_(pop_cfg.password)
            count, _ = conn.stat()
            messages = []
            start = max(1, count - limit + 1)
            for i in range(start, count + 1):
                _, lines, _ = conn.retr(i)
                messages.append({"index": i, "raw": b"\n".join(lines).decode("utf-8", errors="replace")})
            return messages
        finally:
            conn.quit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("POP3 fetch failed: %s", exc)
        return []
