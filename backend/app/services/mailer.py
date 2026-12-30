"""Transactional email protocol and stdlib SMTP mailer implementation."""

from __future__ import annotations

import asyncio
import smtplib
from email.message import EmailMessage
from typing import Protocol

from app.core.config import get_settings


class MailerProtocol(Protocol):
    """Protocol for sending plain-text transactional emails."""

    async def send_email(self, *, to_email: str, subject: str, body_text: str) -> None:
        """Send an email message asynchronously."""
        ...


class SmtpMailer:
    """Async wrapper around stdlib ``smtplib.SMTP`` executed via ``asyncio.to_thread``."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        from_email: str,
        timeout: float = 10.0,
    ) -> None:
        self.host = host
        self.port = port
        self.from_email = from_email
        self.timeout = timeout

    def _send_sync(self, *, to_email: str, subject: str, body_text: str) -> None:
        message = EmailMessage()
        message["From"] = self.from_email
        message["To"] = to_email
        message["Subject"] = subject
        message.set_content(body_text)

        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
            smtp.send_message(message)

    async def send_email(self, *, to_email: str, subject: str, body_text: str) -> None:
        """Send a plain-text email without blocking the event loop."""
        await asyncio.to_thread(
            self._send_sync,
            to_email=to_email,
            subject=subject,
            body_text=body_text,
        )


def get_mailer() -> MailerProtocol:
    """FastAPI dependency returning an SMTP mailer configured from application settings."""
    settings = get_settings()
    return SmtpMailer(
        host=settings.smtp_host,
        port=settings.smtp_port,
        from_email=settings.smtp_from,
    )
