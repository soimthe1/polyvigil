"""Weekly estate report by e-mail (reports.email_enabled). Uses the generic mail client and the
internal SMTP relay from `email:`; nothing leaves the network. Off by default."""
import logging

from shared.config import AppConfig
from shared.db import session_scope
from shared.notifications import email_client
from shared import report

logger = logging.getLogger(__name__)


def run(app_cfg: AppConfig) -> None:
    cfg = app_cfg.reports
    if not cfg.email_enabled or not cfg.recipients:
        return
    with session_scope() as db:
        data = report.build(db, cfg.days)
    subject, text, body = report.render_email(data, cfg.console_url)
    if email_client.send_email(app_cfg.email, to=cfg.recipients, subject=subject, body_text=text, body_html=body):
        logger.info("weekly report sent to %d recipient(s)", len(cfg.recipients))
