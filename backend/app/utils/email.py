import smtplib
from email.message import EmailMessage

from app.core.config import settings
from app.core.logger import get_logger

log = get_logger("app")


def send_email(to: str, subject: str, body: str) -> bool:
    """Sends via SMTP when configured; otherwise records only that an email would have been sent (body may hold tokens)."""
    if not settings.smtp_host:
        log.info("email not sent (SMTP not configured) to=%s subject=%s", to, subject, extra={"operation": "email.skipped"})
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings.smtp_from, to, subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as s:
            s.starttls()
            if settings.smtp_user:
                s.login(settings.smtp_user, settings.smtp_password)
            s.send_message(msg)
        log.info("email sent to=%s subject=%s", to, subject, extra={"operation": "email.sent", "outcome": "success"})
        return True
    except Exception:
        log.error("email delivery failed to=%s", to, exc_info=True, extra={"operation": "email.sent", "outcome": "failure"})
        return False
