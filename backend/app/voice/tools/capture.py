"""Write tools: leads, callbacks and emergency escalation.

Each runs in one transaction with its outbox event and idempotency record, so a
replayed tool call returns the stored answer and never creates a duplicate.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator
from sqlalchemy import select

from app.core.uk import normalise_postcode, normalise_uk_phone
from app.models import (
    Business,
    Callback,
    CallbackPriority,
    Lead,
    LeadStatus,
    OutboxEvent,
    Urgency,
)
from app.models.business import EmergencyPolicy
from app.voice.tools.base import (
    ToolArgs,
    ToolContext,
    find_services,
    national,
    tool,
    upsert_contact,
)

NEED_NUMBER = {
    "saved": False,
    "note": "No contact number. Ask for the best number to call them on, read it back, "
    "then try again.",
}

SAFETY_SCRIPT = {
    "gas_smell": (
        "Call the National Gas Emergency Service now on 0800 111 999. Don't use light "
        "switches, flames or anything electrical. Open doors and windows. Turn the gas off "
        "at the meter only if you know how. Leave the property if you feel unwell."
    ),
    "carbon_monoxide": (
        "Get everyone out into fresh air now and leave doors open. Call 0800 111 999, and "
        "999 if anyone has symptoms such as headache, dizziness or sickness. Don't go back "
        "in until it's been made safe."
    ),
    "other": ("If anyone is in danger, call 999. If you can smell gas, call 0800 111 999."),
}


class _Contact(ToolArgs):
    name: str | None = Field(default=None, max_length=200, description="Caller's name.")
    phone: str | None = Field(
        default=None,
        max_length=30,
        description="Best contact number, read back to the caller. Leave empty to use "
        "their caller ID.",
    )
    postcode: str | None = Field(default=None, max_length=12, description="Full UK postcode.")

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        # Models sometimes send "" for an unknown name: store nothing rather than blank.
        return value or None

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        return normalise_uk_phone(value) if value else None

    @field_validator("postcode")
    @classmethod
    def _postcode(cls, value: str | None) -> str | None:
        return normalise_postcode(value) if value else None


class LeadArgs(_Contact):
    service: str | None = Field(
        default=None, max_length=120, description="Service they want, in their words."
    )
    urgency: Urgency = Field(
        default=Urgency.ROUTINE,
        description="routine; soon (within days); urgent (no heating or hot water); "
        "emergency is only for gas smell or carbon monoxide (use escalate_emergency).",
    )
    summary: str = Field(
        min_length=3, max_length=1000, description="Short summary of what they need."
    )
    preferred_time: str | None = Field(
        default=None, max_length=200, description="When suits them, in their words."
    )


class CallbackArgs(_Contact):
    reason: str = Field(min_length=3, max_length=1000, description="What the callback is about.")
    preferred_time: str | None = Field(
        default=None, max_length=200, description="When suits them, in their words."
    )


class EmergencyKind(StrEnum):
    GAS_SMELL = "gas_smell"
    CARBON_MONOXIDE = "carbon_monoxide"
    OTHER = "other"


class EmergencyArgs(_Contact):
    kind: EmergencyKind = Field(description="gas_smell, carbon_monoxide or other.")
    details: str = Field(min_length=3, max_length=1000, description="What the caller said.")


def _phone(ctx: ToolContext, given: str | None) -> str | None:
    return given or ctx.caller_e164


async def _lead_for_call(ctx: ToolContext) -> Lead | None:
    if ctx.call_id is None:
        return None
    return (
        await ctx.session.execute(select(Lead).where(Lead.source_call_id == ctx.call_id))
    ).scalar_one_or_none()


_URGENCY_RANK = {u: i for i, u in enumerate(Urgency)}


async def _upsert_lead(
    ctx: ToolContext,
    *,
    contact_id: Any,
    urgency: Urgency,
    summary: str,
    postcode: str | None,
    service: str | None,
    preferred_time: str | None,
    status: LeadStatus | None = None,
) -> Lead:
    """One lead per call. Later calls add detail; urgency only ever goes up."""
    service_id = None
    if service:
        matches = await find_services(ctx.session, service, best_only=True)
        service_id = matches[0].id if len(matches) == 1 else None
    lead = await _lead_for_call(ctx)
    if lead is None:
        lead = Lead(
            tenant_id=ctx.tenant_id,
            contact_id=contact_id,
            source_call_id=ctx.call_id,
            urgency=urgency,
            summary=summary,
            postcode=postcode,
            service_id=service_id,
            preferred_time=preferred_time,
            status=status or LeadStatus.NEW,
        )
        ctx.session.add(lead)
    else:
        lead.contact_id = contact_id
        lead.summary = summary
        lead.postcode = postcode or lead.postcode
        lead.service_id = service_id or lead.service_id
        lead.preferred_time = preferred_time or lead.preferred_time
        if _URGENCY_RANK[urgency] > _URGENCY_RANK[Urgency(lead.urgency)]:
            lead.urgency = urgency
        if status is not None:
            lead.status = status
    await ctx.session.flush()
    return lead


def _event(ctx: ToolContext, kind: str, payload: dict[str, Any], priority: int = 0) -> None:
    ctx.session.add(
        OutboxEvent(tenant_id=ctx.tenant_id, kind=kind, payload=payload, priority=priority)
    )


@tool(
    "create_lead",
    "Save the caller's enquiry for the team once you know what they need and how to "
    "contact them. Call again to add details; it updates the same enquiry.",
    LeadArgs,
    writes=True,
)
async def create_lead(ctx: ToolContext, args: LeadArgs) -> dict[str, Any]:
    phone = _phone(ctx, args.phone)
    if phone is None:
        return NEED_NUMBER
    contact_id = await upsert_contact(ctx, name=args.name, phone_e164=phone, postcode=args.postcode)
    lead = await _upsert_lead(
        ctx,
        contact_id=contact_id,
        urgency=args.urgency,
        summary=args.summary,
        postcode=args.postcode,
        service=args.service,
        preferred_time=args.preferred_time,
    )
    _event(ctx, "lead.saved", {"lead_id": str(lead.id)})
    return {
        "saved": True,
        "contact_number": national(phone),
        "note": "Tell them the team will be in touch. Don't promise a time or price.",
    }


@tool(
    "request_callback",
    "Ask the team to call the caller back, e.g. to arrange a visit or answer something you "
    "can't. Confirm the number and a preferred time first.",
    CallbackArgs,
    writes=True,
)
async def request_callback(ctx: ToolContext, args: CallbackArgs) -> dict[str, Any]:
    phone = _phone(ctx, args.phone)
    if phone is None:
        return NEED_NUMBER
    contact_id = await upsert_contact(ctx, name=args.name, phone_e164=phone, postcode=args.postcode)
    callback = Callback(
        tenant_id=ctx.tenant_id,
        contact_id=contact_id,
        call_id=ctx.call_id,
        reason=args.reason,
        preferred_time=args.preferred_time,
    )
    ctx.session.add(callback)
    lead = await _upsert_lead(
        ctx,
        contact_id=contact_id,
        urgency=Urgency.ROUTINE,
        summary=args.reason,
        postcode=args.postcode,
        service=None,
        preferred_time=args.preferred_time,
        status=LeadStatus.CALLBACK_REQUIRED,
    )
    await ctx.session.flush()
    _event(ctx, "callback.requested", {"callback_id": str(callback.id), "lead_id": str(lead.id)})
    return {
        "saved": True,
        "contact_number": national(phone),
        "note": "Tell them the team will call back. Don't promise an exact time.",
    }


@tool(
    "escalate_emergency",
    "Use straight away if the caller mentions a gas smell, gas leak, carbon monoxide or a "
    "CO alarm. Logs an urgent alert for the team and returns the safety advice to give.",
    EmergencyArgs,
    writes=True,
    # Said the instant the tool starts: safety advice must never wait on the database.
    holding_phrase=(
        "Please call the National Gas Emergency Service on 0800 111 999 straight away, "
        "and get into fresh air."
    ),
)
async def escalate_emergency(ctx: ToolContext, args: EmergencyArgs) -> dict[str, Any]:
    business = (await ctx.session.execute(select(Business))).scalar_one()
    phone = _phone(ctx, args.phone)
    contact_id = await upsert_contact(ctx, name=args.name, phone_e164=phone, postcode=args.postcode)
    summary = f"EMERGENCY ({args.kind.value}): {args.details}"
    lead = await _upsert_lead(
        ctx,
        contact_id=contact_id,
        urgency=Urgency.EMERGENCY,
        summary=summary,
        postcode=args.postcode,
        service=None,
        preferred_time=None,
        status=LeadStatus.CALLBACK_REQUIRED,
    )
    callback = Callback(
        tenant_id=ctx.tenant_id,
        contact_id=contact_id,
        call_id=ctx.call_id,
        reason=summary,
        priority=CallbackPriority.URGENT,
        due_at=datetime.now(UTC),
    )
    ctx.session.add(callback)
    await ctx.session.flush()
    _event(
        ctx,
        "emergency.escalated",
        {"kind": args.kind.value, "lead_id": str(lead.id), "callback_id": str(callback.id)},
        priority=10,
    )
    transfer = (
        business.emergency_policy == EmergencyPolicy.TRANSFER
        and business.transfer_number_e164 is not None
    )
    return {
        "logged": True,
        "say_first": SAFETY_SCRIPT[args.kind.value],
        "next_step": (
            "After the safety advice, transfer the call to the team."
            if transfer
            else "After the safety advice, tell them the team has an urgent alert and will "
            "call back as soon as possible."
        ),
        "contact_number": national(phone) if phone else None,
        "rules": "No sales talk. No troubleshooting. Never tell them to open the boiler.",
    }
