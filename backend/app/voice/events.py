"""Vapi call events: status changes, live transcripts (safety), end-of-call reports."""

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.models import (
    Booking,
    BookingStatus,
    Call,
    Callback,
    CallOutcome,
    CallRouting,
    CallSummary,
    Lead,
    OutboxEvent,
    ProcessedWebhook,
    Speaker,
    TranscriptLine,
    Urgency,
)
from app.voice import vapi
from app.voice.calls import PROVIDER, call_ref
from app.voice.config import VoiceConfigCache
from app.voice.control import CallControl
from app.voice.safety import SAFETY_OVERRIDE, Hazard, detect_hazard
from app.voice.tools import ToolContext
from app.voice.tools.capture import (
    SAFETY_SCRIPT,
    EmergencyArgs,
    EmergencyKind,
    escalate_emergency,
)

log = structlog.get_logger("voice.events")

_HAZARD_TEXT = {Hazard.GAS_SMELL: "gas leak", Hazard.CARBON_MONOXIDE: "carbon monoxide leak"}
_SPEAKERS = {"user": Speaker.CALLER, "bot": Speaker.AGENT, "assistant": Speaker.AGENT}


async def handle_event(
    db: Database, cache: VoiceConfigCache, message: vapi.VapiMessage, control: CallControl
) -> None:
    kind = message.type
    # Cheap in-memory checks first: most events (every transcript line, most status
    # changes) need no database work at all, which matters on a slow link (D12).
    hazard: Hazard | None = None
    if kind.startswith("transcript"):
        hazard = _hazard_in(message)
        if hazard is None:
            return
    elif kind == "status-update":
        if not _status_values(message):
            return
    elif kind != "end-of-call-report":
        return
    ref = await call_ref(db, cache, message, require_ai=False)
    if ref is None or message.call is None:
        log.warning("voice_event_unknown_call", type=kind)
        return
    if kind == "status-update":
        await _status(db, ref.tenant_id, ref.call_id, message)
    elif kind == "end-of-call-report":
        await _end_of_call(db, ref.tenant_id, ref.call_id, message.call.id, message)
    elif hazard is not None:
        await _transcript(db, ref.tenant_id, ref.call_id, message, hazard, control)


def _status_values(message: vapi.VapiMessage) -> dict[str, Any]:
    values: dict[str, Any] = {}
    url = vapi.control_url(message)
    if url:
        values["control_url"] = url
    if message.status == "forwarding":
        values["transferred"] = True
    if message.status == "ended":
        values["ended_at"] = func.coalesce(Call.ended_at, func.now())
    return values


async def _status(
    db: Database, tenant_id: uuid.UUID, call_id: uuid.UUID, message: vapi.VapiMessage
) -> None:
    async with db.tenant_session(tenant_id) as session:
        await session.execute(
            update(Call).where(Call.id == call_id).values(**_status_values(message))
        )
        await session.commit()


def _hazard_in(message: vapi.VapiMessage) -> Hazard | None:
    """Keyword safety check on a final caller utterance (decision D7)."""
    final = message.transcriptType == "final" or "final" in message.type
    if not final or message.role != "user" or not message.transcript:
        return None
    return detect_hazard(message.transcript)


async def _transcript(
    db: Database,
    tenant_id: uuid.UUID,
    call_id: uuid.UUID,
    message: vapi.VapiMessage,
    hazard: Hazard,
    control: CallControl,
) -> None:
    """Force the safety script into the live call once, however often it's repeated."""
    async with db.tenant_session(tenant_id) as session:
        stored_url = (
            await session.execute(
                update(Call)
                .where(Call.id == call_id, Call.safety_triggered_at.is_(None))
                .values(safety_triggered_at=func.now())
                .returning(Call.control_url)
            )
        ).first()
        await session.commit()
    if stored_url is None:
        return  # already triggered for this call
    url = vapi.control_url(message) or stored_url[0]
    log.warning("voice_safety_triggered", tenant_id=str(tenant_id), hazard=hazard.value)
    if url is None:
        log.error("voice_safety_no_control_url", tenant_id=str(tenant_id))
        return
    instruction = SAFETY_OVERRIDE.format(
        hazard=_HAZARD_TEXT[hazard], advice=SAFETY_SCRIPT[hazard.value], kind=hazard.value
    )
    ok = await control(
        url,
        {
            "type": "add-message",
            "message": {"role": "system", "content": instruction},
            "triggerResponseEnabled": True,
        },
    )
    if not ok:
        # Fall back to speaking the advice directly.
        await control(url, {"type": "say", "content": SAFETY_SCRIPT[hazard.value]})


async def _end_of_call(
    db: Database,
    tenant_id: uuid.UUID,
    call_id: uuid.UUID,
    provider_call_id: str,
    message: vapi.VapiMessage,
) -> None:
    lines = _transcript_lines(message.artifact.get("messages"))
    async with db.tenant_session(tenant_id) as session:
        first = (
            await session.execute(
                insert(ProcessedWebhook)
                .values(provider=PROVIDER, event_id=f"end-of-call:{provider_call_id}")
                .on_conflict_do_nothing()
                .returning(ProcessedWebhook.event_id)
            )
        ).first()
        if first is None:
            return  # duplicate report

        call = (await session.execute(select(Call).where(Call.id == call_id))).scalar_one()
        call.ended_at = message.endedAt or call.ended_at or datetime.now(UTC)
        if message.startedAt:
            call.started_at = message.startedAt
        if message.startedAt and message.endedAt:
            call.duration_s = max(0, round((message.endedAt - message.startedAt).total_seconds()))
        call.ended_reason = (message.endedReason or "")[:80] or None
        call.cost_usd = message.cost
        call.control_url = None  # the capability is useless after the call; don't keep it
        if message.endedReason and "forward" in message.endedReason:
            call.transferred = True

        session.add_all(
            TranscriptLine(
                tenant_id=tenant_id,
                call_id=call_id,
                seq=i,
                speaker=speaker,
                content=text,
                offset_ms=offset,
            )
            for i, (speaker, text, offset) in enumerate(lines)
        )
        summary = message.analysis.get("summary")
        structured = message.artifact.get("structuredOutputs")
        session.add(
            CallSummary(
                tenant_id=tenant_id,
                call_id=call_id,
                summary=summary if isinstance(summary, str) else None,
                extracted_data={
                    str(v.get("name", k)): v.get("result")
                    for k, v in (structured or {}).items()
                    if isinstance(v, dict)
                },
            )
        )
        await session.flush()

        await _safety_net(session, tenant_id, call, lines)
        call.outcome = await _outcome(session, call)
        session.add(
            OutboxEvent(
                tenant_id=tenant_id,
                kind="call.completed",
                payload={"call_id": str(call_id), "outcome": call.outcome},
            )
        )
        await session.commit()


def _transcript_lines(raw: Any) -> list[tuple[Speaker, str, int | None]]:
    """Caller and agent speech only (tool calls and system messages are dropped)."""
    lines: list[tuple[Speaker, str, int | None]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        speaker = _SPEAKERS.get(str(item.get("role")))
        text = item.get("message")
        if speaker is None or not isinstance(text, str) or not text.strip():
            continue
        seconds = item.get("secondsFromStart")
        offset = round(seconds * 1000) if isinstance(seconds, int | float) else None
        lines.append((speaker, text.strip(), offset))
    return lines


async def _safety_net(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    call: Call,
    lines: list[tuple[Speaker, str, int | None]],
) -> None:
    """If the caller described a gas/CO hazard but no emergency was logged during the
    call (e.g. the model never called escalate_emergency), log it now."""
    hazard = next(
        (h for s, text, _ in lines if s == Speaker.CALLER and (h := detect_hazard(text))),
        None,
    )
    if hazard is None:
        return
    escalated = (
        await session.execute(
            select(Lead.id).where(Lead.source_call_id == call.id, Lead.urgency == Urgency.EMERGENCY)
        )
    ).first()
    if escalated is not None:
        return
    log.error("voice_safety_net_escalation", tenant_id=str(tenant_id), hazard=hazard.value)

    async def _no_lookup(_: str) -> bool | None:
        return None

    ctx = ToolContext(
        session=session,
        tenant_id=tenant_id,
        call_id=call.id,
        caller_e164=call.caller_e164,
        validate_postcode=_no_lookup,
    )
    await escalate_emergency(
        ctx,
        EmergencyArgs(
            kind=EmergencyKind(hazard.value),
            details="Detected after the call from the transcript; not escalated live.",
        ),
    )


async def _outcome(session: AsyncSession, call: Call) -> CallOutcome:
    if call.routing == CallRouting.FALLBACK:
        return CallOutcome.FORWARDED_TO_FALLBACK
    if call.routing == CallRouting.UNAVAILABLE:
        return CallOutcome.MISSED
    lead = (
        await session.execute(select(Lead).where(Lead.source_call_id == call.id))
    ).scalar_one_or_none()
    if lead is not None and lead.urgency == Urgency.EMERGENCY:
        return CallOutcome.EMERGENCY_ESCALATED
    booked = (
        await session.execute(
            select(Booking.id).where(
                Booking.call_id == call.id, Booking.status == BookingStatus.CONFIRMED
            )
        )
    ).first()
    if booked is not None:
        return CallOutcome.BOOKING_CONFIRMED
    if call.transferred:
        return CallOutcome.TRANSFERRED
    has_callback = (
        await session.execute(select(Callback.id).where(Callback.call_id == call.id))
    ).first()
    if has_callback is not None:
        return CallOutcome.CALLBACK_REQUESTED
    if lead is not None:
        return CallOutcome.LEAD_CREATED
    if call.ended_reason and ("error" in call.ended_reason or "failed" in call.ended_reason):
        return CallOutcome.FAILED
    return CallOutcome.INFORMATION_ONLY
