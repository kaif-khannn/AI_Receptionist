"""Outgoing email: a console/file backend for development and Resend for real sending.

Senders take an idempotency key: Resend deduplicates on it (24 h), and the worker's
email_deliveries table deduplicates for good.
"""

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import structlog
from fastapi.concurrency import run_in_threadpool

from app.core.config import Settings

log = structlog.get_logger("email")


@dataclass(frozen=True, slots=True)
class EmailMessage:
    to: tuple[str, ...]
    subject: str
    text: str


class EmailError(Exception):
    """Sending failed; the worker retries the event later."""


class EmailSender(Protocol):
    name: str

    async def send(self, message: EmailMessage, idempotency_key: str) -> str | None:
        """Send and return the provider's message ID (if any). Raises EmailError."""
        ...


class ConsoleSender:
    """Writes each email to MAIL_DIR as a .txt file. For development: nothing leaves
    the machine, so no email account is needed."""

    name = "console"

    def __init__(self, mail_dir: str) -> None:
        self._dir = Path(mail_dir)

    async def send(self, message: EmailMessage, idempotency_key: str) -> str | None:
        self._dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        safe_key = re.sub(r"[^A-Za-z0-9_.-]", "_", idempotency_key)[:80]
        path = self._dir / f"{stamp}_{safe_key}.txt"
        path.write_text(
            f"To: {', '.join(message.to)}\nSubject: {message.subject}\n\n{message.text}\n",
            encoding="utf-8",
        )
        # Subject and recipient count only: bodies hold callers' personal data.
        log.info("email_written", subject=message.subject, recipients=len(message.to))
        return None


class ResendSender:
    name = "resend"
    _URL = "https://api.resend.com/emails"

    def __init__(self, api_key: str, sender: str) -> None:
        self._key = api_key
        self._from = sender

    async def send(self, message: EmailMessage, idempotency_key: str) -> str | None:
        body = {
            "from": self._from,
            "to": list(message.to),
            "subject": message.subject,
            "text": message.text,
        }

        def _post() -> str | None:
            request = urllib.request.Request(  # noqa: S310 (fixed https URL)
                self._URL,
                data=json.dumps(body).encode(),
                headers={
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                    "Idempotency-Key": idempotency_key,
                    "User-Agent": "hvac-receptionist/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310
                result = json.load(response)
            message_id = result.get("id")
            return str(message_id) if message_id else None

        try:
            return await run_in_threadpool(_post)
        except urllib.error.HTTPError as exc:
            raise EmailError(f"Resend returned HTTP {exc.code}") from exc
        except OSError as exc:
            raise EmailError(f"Resend unreachable: {type(exc).__name__}") from exc


def make_sender(settings: Settings) -> EmailSender:
    if settings.email_backend == "resend":
        if settings.resend_api_key is None:
            raise RuntimeError("EMAIL_BACKEND=resend needs RESEND_API_KEY")
        return ResendSender(settings.resend_api_key.get_secret_value(), settings.email_from)
    return ConsoleSender(settings.mail_dir)
