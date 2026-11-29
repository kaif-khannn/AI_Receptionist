"""What the worker does for each outbox event kind (docs/07_AUTOMATION_WORKFLOWS.md).

Every handler runs inside the event's tenant session (RLS applies) and is idempotent:
emails are recorded in email_deliveries and never sent twice for the same key.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Business,
    Call,
    Callback,
    CallOutcome,
    CallSummary,
    Contact,
    EmailDelivery,
    Lead,
    Service,
    TranscriptLine,
    User,
    UserRole,
    UserStatus,
)
from app.notify.email import EmailMessage, EmailSender
from app.voice.tools.base import national

log = structlog.get_logger("worker")

TRANSCRIPT_LINES_IN_EMAIL = 40


@dataclass(slots=True)
class EventContext:
    session: AsyncSession
    tenant_id: uuid.UUID
    event_id: uuid.UUID
    payload: dict[str, Any]
    sender: EmailSender


Handler = Callable[[EventContext], Awaitable[None]]


# ---- helpers ---------------------------------------------------------------------------


async def recipients(session: AsyncSession) -> tuple[str, ...]:
    """The business's notification email, else every active owner's login email."""
    business = (await session.execute(select(Business))).scalar_one()
    if business.email:
        return (business.email,)
    owners = await session.execute(
        select(User.email).where(User.role == UserRole.OWNER, User.status == UserStatus.ACTIVE)
    )
    return tuple(owners.scalars())


async def send_once(ctx: EventContext, dedupe_key: str, kind: str, message: EmailMessage) -> bool:
    """Send unless this key was already sent. Recorded in the caller's transaction."""
    already = (
        await ctx.session.execute(
            select(EmailDelivery.id).where(EmailDelivery.dedupe_key == dedupe_key)
        )
    ).first()
    if already is not None:
        return False
    if not message.to:
        log.warning("email_no_recipients", kind=kind, tenant_id=str(ctx.tenant_id))
        return False
    provider_id = await ctx.sender.send(message, idempotency_key=f"{ctx.tenant_id}:{dedupe_key}")
    ctx.session.add(
        EmailDelivery(
            tenant_id=ctx.tenant_id,
            dedupe_key=dedupe_key,
            kind=kind,
            recipients=len(message.to),
            provider=ctx.sender.name,
            provider_message_id=provider_id,
        )
    )
    return True


def local(dt: datetime | None, tz: str) -> str:
    if dt is None:
        return "unknown time"
    return dt.astimezone(ZoneInfo(tz)).strftime("%a %d %b %Y, %H:%M")


def phone(number: str | None) -> str:
    return national(number) if number else "withheld"


_OUTCOME_HEADLINE = {
    CallOutcome.EMERGENCY_ESCALATED: "EMERGENCY call",
    CallOutcome.TRANSFERRED: "Call transferred to you",
    CallOutcome.BOOKING_CONFIRMED: "Booking made",
    CallOutcome.CALLBACK_REQUESTED: "Callback requested",
    CallOutcome.LEAD_CREATED: "New enquiry",
    CallOutcome.INFORMATION_ONLY: "Call answered",
    CallOutcome.FORWARDED_TO_FALLBACK: "Call forwarded (AI switched off)",
    CallOutcome.MISSED: "Missed call",
    CallOutcome.FAILED: "Call failed",
}


# ---- handlers --------------------------------------------------------------------------


async def call_completed(ctx: EventContext) -> None:
    """Workflow 2/5: one summary email per call, whatever its outcome."""
    session = ctx.session
    call = await session.get(Call, uuid.UUID(ctx.payload["call_id"]))
    if call is None:
        return  # call deleted (retention) before the event ran
    business = (await session.execute(select(Business))).scalar_one()
    tz = business.timezone
    lead = (
        await session.execute(select(Lead).where(Lead.source_call_id == call.id))
    ).scalar_one_or_none()
    contact = await session.get(Contact, lead.contact_id) if lead else None
    service = await session.get(Service, lead.service_id) if lead and lead.service_id else None
    callbacks = list(
        (await session.execute(select(Callback).where(Callback.call_id == call.id))).scalars()
    )
    summary = (
        await session.execute(select(CallSummary).where(CallSummary.call_id == call.id))
    ).scalar_one_or_none()
    lines = list(
        (
            await session.execute(
                select(TranscriptLine)
                .where(TranscriptLine.call_id == call.id)
                .order_by(TranscriptLine.seq)
                .limit(TRANSCRIPT_LINES_IN_EMAIL + 1)
            )
        ).scalars()
    )

    outcome = CallOutcome(call.outcome) if call.outcome else CallOutcome.INFORMATION_ONLY
    who = (contact.name if contact and contact.name else None) or phone(call.caller_e164)
    subject = f"{_OUTCOME_HEADLINE[outcome]}: {who}"
    if service:
        subject += f" - {service.name}"

    body = [
        f"{business.company_name}: {_OUTCOME_HEADLINE[outcome].lower()}",
        "",
        f"When:     {local(call.started_at, tz)}"
        + (f" ({call.duration_s // 60}m {call.duration_s % 60}s)" if call.duration_s else ""),
        f"Caller:   {phone(call.caller_e164)}",
    ]
    if lead and contact:
        body += [
            "",
            "ENQUIRY",
            f"Name:     {contact.name or 'not given'}",
            f"Contact:  {phone(contact.phone_e164)}",
            f"Postcode: {lead.postcode or contact.postcode or 'not given'}",
            f"Service:  {service.name if service else 'not matched'}",
            f"Urgency:  {lead.urgency}",
            f"When:     {lead.preferred_time or 'not given'}",
            f"Notes:    {lead.summary or '-'}",
        ]
    for cb in callbacks:
        body += [
            "",
            f"CALLBACK ({cb.priority.upper()})",
            f"Reason:   {cb.reason}",
            f"When:     {cb.preferred_time or 'as soon as possible'}",
        ]
    if summary and summary.summary:
        body += ["", "SUMMARY", summary.summary]
    if lines:
        body += ["", "TRANSCRIPT"]
        body += [
            f"{'Caller' if t.speaker == 'caller' else 'AI'}: {t.content}"
            for t in lines[:TRANSCRIPT_LINES_IN_EMAIL]
        ]
        if len(lines) > TRANSCRIPT_LINES_IN_EMAIL:
            body.append("... (full transcript in the dashboard)")
    body += ["", "-- Sent by your AI receptionist"]

    await send_once(
        ctx,
        f"call:{call.id}",
        "call.completed",
        EmailMessage(await recipients(session), subject, "\n".join(body)),
    )


_HAZARD_NAMES = {
    "gas_smell": "smell of gas",
    "carbon_monoxide": "carbon monoxide",
    "other": "emergency",
}


async def emergency_escalated(ctx: EventContext) -> None:
    """Workflow 4: urgent alert straight away, separate from the end-of-call summary."""
    session = ctx.session
    business = (await session.execute(select(Business))).scalar_one()
    callback = await session.get(Callback, uuid.UUID(ctx.payload["callback_id"]))
    contact = await session.get(Contact, callback.contact_id) if callback else None
    call = await session.get(Call, callback.call_id) if callback and callback.call_id else None
    hazard = _HAZARD_NAMES.get(str(ctx.payload.get("kind")), "emergency")
    number = (contact.phone_e164 if contact else None) or (call.caller_e164 if call else None)
    subject = f"URGENT: {hazard} reported - call {phone(number)} now"
    body = [
        f"A caller to {business.company_name} reported a {hazard}.",
        "The AI gave the safety advice (National Gas Emergency Service 0800 111 999).",
        "",
        f"Name:     {contact.name if contact and contact.name else 'not given'}",
        f"Number:   {phone(number)}",
        f"Postcode: {contact.postcode if contact and contact.postcode else 'not given'}",
        f"Reported: {local(callback.created_at if callback else None, business.timezone)}",
        f"Details:  {callback.reason if callback else '-'}",
        "",
        "Please call them back as soon as possible.",
        "",
        "-- Sent by your AI receptionist",
    ]
    await send_once(
        ctx,
        f"emergency:{ctx.event_id}",
        "emergency.escalated",
        EmailMessage(await recipients(session), subject, "\n".join(body)),
    )


async def nothing(_: EventContext) -> None:
    """Covered by another event (e.g. the call.completed summary)."""


HANDLERS: dict[str, Handler] = {
    "call.completed": call_completed,
    "emergency.escalated": emergency_escalated,
    "lead.saved": nothing,
    "callback.requested": nothing,
}
