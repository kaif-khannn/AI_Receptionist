"""The call log: one row per provider call, written idempotently."""

import uuid

import structlog
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from app.core.db import Database
from app.models import Call, CallRouting
from app.voice.config import VoiceConfig
from app.voice.vapi import VapiMessage, called_number

log = structlog.get_logger("voice")

PROVIDER = "vapi"


async def insert_call(
    db: Database,
    config: VoiceConfig,
    provider_call_id: str,
    caller_e164: str | None,
    routing: CallRouting,
) -> None:
    """Insert the call row; a repeat for the same provider call ID changes nothing."""
    async with db.tenant_session(config.tenant_id) as session:
        await session.execute(
            insert(Call)
            .values(
                tenant_id=config.tenant_id,
                provider=PROVIDER,
                provider_call_id=provider_call_id,
                phone_number_id=config.phone_number_id,
                caller_e164=caller_e164,
                routing=routing,
            )
            .on_conflict_do_nothing(constraint="uq_calls_provider")
        )
        await session.commit()


async def record_call(
    db: Database,
    config: VoiceConfig,
    provider_call_id: str,
    caller_e164: str | None,
    routing: CallRouting,
) -> None:
    """Background version for call setup: never raises. On a cached call setup this is
    also the query that wakes the database (D12)."""
    try:
        await insert_call(db, config, provider_call_id, caller_e164, routing)
    except Exception:
        # The call itself must never fail because of bookkeeping; a later tool call or
        # the end-of-call report creates the same row.
        log.exception("call_record_failed", provider_call_id=provider_call_id)


async def resolve_call(db: Database, provider_call_id: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(tenant_id, call_id) for a provider call ID, before any tenant context exists."""
    async with db.system_session() as session:
        row = (
            await session.execute(
                text("SELECT tenant_id, call_id FROM voice_resolve_call(:p, :c)"),
                {"p": PROVIDER, "c": provider_call_id},
            )
        ).first()
    return (row[0], row[1]) if row else None


async def business_number(db: Database, message: VapiMessage) -> str | None:
    """The business number a call is for: the dialled number on phone calls; for
    browser (web) calls, the number linked to the saved assistant that took the call."""
    number = called_number(message)
    if number or message.call is None or not message.call.assistantId:
        return number
    async with db.system_session() as session:
        row = (
            await session.execute(
                text("SELECT number_e164 FROM voice_resolve_assistant(:a)"),
                {"a": message.call.assistantId},
            )
        ).first()
    return str(row[0]) if row else None
