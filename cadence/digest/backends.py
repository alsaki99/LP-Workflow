"""Email delivery (handover Chunk 28). File is the default; SMTP only when configured."""

from __future__ import annotations

import logging
import re
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

from cadence.digest.builder import DigestMessage

log = logging.getLogger("cadence.digest")


@dataclass
class SendResult:
    ok: bool
    backend: str
    detail: str = ""


class EmailBackend(Protocol):
    def send(self, message: DigestMessage) -> SendResult:
        ...


def to_email(m: DigestMessage) -> EmailMessage:
    em = EmailMessage()
    em["Subject"] = m.subject
    em["From"] = m.sender
    em["To"] = m.recipient
    em.set_content(m.text)
    em.add_alternative(m.html, subtype="html")
    return em


def _safe(name: str) -> str:
    """A file-name-safe version of a recipient. No separators, no leading dots."""
    cleaned = re.sub(r"[^A-Za-z0-9._@-]+", "_", name).lstrip(".")
    return cleaned or "recipient"


class FileBackend:
    name = "file"

    def __init__(self, outbox_dir: Path):
        self.outbox = Path(outbox_dir)

    def send(self, message: DigestMessage) -> SendResult:
        folder = self.outbox / message.digest_date.isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        base = _safe(message.recipient)  # append extensions: with_suffix would eat ".com"
        html_path, eml_path = folder / f"{base}.html", folder / f"{base}.eml"
        html_path.write_text(message.html, encoding="utf-8")
        eml_path.write_bytes(bytes(to_email(message)))
        return SendResult(True, self.name, str(eml_path))


class SmtpBackend:
    name = "smtp"

    def __init__(self, host: str, port: int, user: str, password: str, starttls: bool):
        if not host:
            raise ValueError("CADENCE_SMTP_HOST is required for the smtp backend")
        self.host, self.port, self.user, self.password, self.starttls = (
            host,
            port,
            user,
            password,
            starttls,
        )

    def send(self, message: DigestMessage) -> SendResult:
        try:
            with smtplib.SMTP(self.host, self.port, timeout=30) as smtp:
                if self.starttls:
                    smtp.starttls()
                if self.user:
                    smtp.login(self.user, self.password)
                smtp.send_message(to_email(message))
            return SendResult(True, self.name)
        except (OSError, smtplib.SMTPException) as e:
            log.warning("smtp send failed recipient_count=1 error=%s", type(e).__name__)
            return SendResult(False, self.name, type(e).__name__)


class DisabledBackend:
    name = "disabled"

    def send(self, message: DigestMessage) -> SendResult:
        log.info("digest not sent (backend disabled) items=%s", message.item_count)
        return SendResult(True, self.name, "disabled")


def make_backend(settings) -> EmailBackend:
    if settings.email_backend == "smtp":
        return SmtpBackend(
            settings.smtp_host,
            settings.smtp_port,
            settings.smtp_user,
            settings.smtp_password,
            settings.smtp_starttls,
        )
    if settings.email_backend == "disabled":
        return DisabledBackend()
    return FileBackend(settings.outbox_dir)
