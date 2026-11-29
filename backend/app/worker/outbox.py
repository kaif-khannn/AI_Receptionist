"""Outbox processing: claim due events, run their handlers, retry with backoff.

Claiming uses a lease (status 'processing' + locked_until) so no transaction is held
open while an email is sent; a crashed worker's events come back when the lease ends.
"""

import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import text, update

from app.core.db import Database
from app.models import OutboxEvent, OutboxStatus
from app.notify.email import EmailSender
from app.worker.handlers import HANDLERS, EventContext

log = structlog.get_logger("worker")

LEASE_SECONDS = 120
BATCH = 20


@dataclass(frozen=True, slots=True)
class Claimed:
    id: uuid.UUID
    tenant_id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    attempts: int
    priority: int


def backoff(attempts: int) -> timedelta:
    """30 s, 1 min, 2 min ... capped at 1 h, with +/-20% jitter."""
    base = min(30 * 2 ** max(attempts - 1, 0), 3600)
    return timedelta(seconds=base * random.uniform(0.8, 1.2))  # noqa: S311 (not crypto)


async def claim(db: Database, limit: int = BATCH) -> list[Claimed]:
    async with db.system_session() as session:
        rows = (
            await session.execute(
                text("SELECT * FROM outbox_claim(:limit, :lease)"),
                {"limit": limit, "lease": LEASE_SECONDS},
            )
        ).all()
        await session.commit()
    claimed = [
        Claimed(r.id, r.tenant_id, r.kind, dict(r.payload or {}), r.attempts, r.priority)
        for r in rows
    ]
    # UPDATE ... RETURNING has no guaranteed order: urgent events (e.g. a gas alert) first.
    return sorted(claimed, key=lambda e: -e.priority)


async def process(
    db: Database, event: Claimed, sender: EmailSender, max_attempts: int
) -> OutboxStatus:
    handler = HANDLERS.get(event.kind)
    error: str | None = None
    if handler is None:
        error = f"no handler for {event.kind}"
    else:
        try:
            async with db.tenant_session(event.tenant_id) as session:
                await handler(
                    EventContext(session, event.tenant_id, event.id, event.payload, sender)
                )
                await session.execute(
                    update(OutboxEvent)
                    .where(OutboxEvent.id == event.id)
                    .values(status=OutboxStatus.DONE, locked_until=None, last_error=None)
                )
                await session.commit()
            log.info("outbox_done", kind=event.kind, tenant_id=str(event.tenant_id))
            return OutboxStatus.DONE
        except Exception as exc:
            # Type and message only; never the payload (it can hold personal data).
            error = f"{type(exc).__name__}: {str(exc)[:300]}"

    dead = handler is None or event.attempts >= max_attempts
    status = OutboxStatus.DEAD if dead else OutboxStatus.PENDING
    async with db.tenant_session(event.tenant_id) as session:
        await session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == event.id)
            .values(
                status=status,
                locked_until=None,
                last_error=error,
                next_attempt_at=datetime.now(UTC) + backoff(event.attempts),
            )
        )
        await session.commit()
    if dead:
        # Error level: reaches Sentry when configured. Needs a human (replay or fix).
        log.error("outbox_dead", kind=event.kind, tenant_id=str(event.tenant_id), error=error)
    else:
        log.warning("outbox_retry", kind=event.kind, attempts=event.attempts, error=error)
    return status


async def run_once(db: Database, sender: EmailSender, max_attempts: int) -> int:
    """Process one batch. Returns how many events were claimed."""
    events = await claim(db)
    for event in events:
        await process(db, event, sender, max_attempts)
    return len(events)
