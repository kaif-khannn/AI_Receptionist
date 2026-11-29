"""Call history, leads and callback tasks for the owner dashboard.

Lists use keyset pagination: pass the last item's timestamp as ``before`` for the next
page. Every role can read; owners and managers can change leads and callbacks.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.deps import CurrentUserDep, TenantSessionDep, verify_origin
from app.models import (
    Call,
    Callback,
    CallSummary,
    Contact,
    Lead,
    LeadStatus,
    Service,
    TranscriptLine,
)
from app.routers._helpers import WriterDep, get_owned
from app.schemas.activity import (
    CallbackOut,
    CallbackUpdate,
    CallDetail,
    CallOut,
    ContactOut,
    LeadCreate,
    LeadOut,
    LeadUpdate,
    TranscriptLineOut,
)
from app.services import audit
from app.services.contacts import upsert_contact

router = APIRouter(prefix="/api/v1", tags=["activity"], dependencies=[Depends(verify_origin)])

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[datetime | None, Query(description="Only items older than this")]


def _contact(c: Contact) -> ContactOut:
    return ContactOut(name=c.name, phone_e164=c.phone_e164, email=c.email, postcode=c.postcode)


async def _contacts(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, Contact]:
    if not ids:
        return {}
    rows = await session.execute(select(Contact).where(Contact.id.in_(ids)))
    return {c.id: c for c in rows.scalars()}


async def _lead_outs(session: AsyncSession, leads: list[Lead]) -> list[LeadOut]:
    contacts = await _contacts(session, {lead.contact_id for lead in leads})
    service_ids = {lead.service_id for lead in leads if lead.service_id}
    services = (
        dict(
            (
                await session.execute(
                    select(Service.id, Service.name).where(Service.id.in_(service_ids))
                )
            ).all()
        )
        if service_ids
        else {}
    )
    return [
        LeadOut(
            id=lead.id,
            status=LeadStatus(lead.status),
            urgency=lead.urgency,
            summary=lead.summary,
            postcode=lead.postcode,
            preferred_time=lead.preferred_time,
            service_id=lead.service_id,
            service_name=services.get(lead.service_id) if lead.service_id else None,
            source_call_id=lead.source_call_id,
            created_at=lead.created_at,
            contact=_contact(contacts[lead.contact_id]),
        )
        for lead in leads
    ]


async def _callback_outs(session: AsyncSession, callbacks: list[Callback]) -> list[CallbackOut]:
    contacts = await _contacts(session, {cb.contact_id for cb in callbacks})
    return [
        CallbackOut(
            id=cb.id,
            status=cb.status,
            priority=cb.priority,
            reason=cb.reason,
            preferred_time=cb.preferred_time,
            due_at=cb.due_at,
            created_at=cb.created_at,
            call_id=cb.call_id,
            contact=_contact(contacts[cb.contact_id]),
        )
        for cb in callbacks
    ]


# ---- calls -----------------------------------------------------------------------------


@router.get("/calls")
async def list_calls(
    session: TenantSessionDep, _: CurrentUserDep, limit: Limit = 50, before: Before = None
) -> list[CallOut]:
    # At most one lead per call (unique index), so the outer joins never duplicate calls.
    stmt = (
        select(Call, Contact.name, Lead.id.is_not(None))
        .outerjoin(Lead, Lead.source_call_id == Call.id)
        .outerjoin(Contact, Contact.id == Lead.contact_id)
        .order_by(Call.started_at.desc())
        .limit(limit)
    )
    if before is not None:
        stmt = stmt.where(Call.started_at < before)
    rows = (await session.execute(stmt)).all()
    return [
        CallOut(
            id=call.id,
            started_at=call.started_at,
            duration_s=call.duration_s,
            caller_e164=call.caller_e164,
            routing=call.routing,
            outcome=call.outcome,
            ended_reason=call.ended_reason,
            contact_name=name,
            has_lead=has_lead,
        )
        for call, name, has_lead in rows
    ]


@router.get("/calls/{call_id}")
async def get_call(call_id: uuid.UUID, session: TenantSessionDep, _: CurrentUserDep) -> CallDetail:
    call = await get_owned(session, Call, call_id, "Call")
    lead = (
        await session.execute(select(Lead).where(Lead.source_call_id == call.id))
    ).scalar_one_or_none()
    lead_out = (await _lead_outs(session, [lead]))[0] if lead else None
    callbacks = list(
        (
            await session.execute(
                select(Callback).where(Callback.call_id == call.id).order_by(Callback.created_at)
            )
        ).scalars()
    )
    summary = (
        await session.execute(select(CallSummary.summary).where(CallSummary.call_id == call.id))
    ).scalar_one_or_none()
    lines = (
        await session.execute(
            select(TranscriptLine)
            .where(TranscriptLine.call_id == call.id)
            .order_by(TranscriptLine.seq)
        )
    ).scalars()
    return CallDetail(
        id=call.id,
        started_at=call.started_at,
        duration_s=call.duration_s,
        caller_e164=call.caller_e164,
        routing=call.routing,
        outcome=call.outcome,
        ended_reason=call.ended_reason,
        contact_name=lead_out.contact.name if lead_out else None,
        has_lead=lead is not None,
        cost_usd=call.cost_usd,
        summary=summary,
        transcript=[
            TranscriptLineOut(speaker=t.speaker, content=t.content, offset_ms=t.offset_ms)
            for t in lines
        ],
        lead=lead_out,
        callbacks=await _callback_outs(session, callbacks),
    )


# ---- leads -----------------------------------------------------------------------------


@router.get("/leads")
async def list_leads(
    session: TenantSessionDep,
    _: CurrentUserDep,
    status_filter: Annotated[LeadStatus | None, Query(alias="status")] = None,
    limit: Limit = 50,
    before: Before = None,
) -> list[LeadOut]:
    stmt = select(Lead).order_by(Lead.created_at.desc()).limit(limit)
    if status_filter is not None:
        stmt = stmt.where(Lead.status == status_filter)
    if before is not None:
        stmt = stmt.where(Lead.created_at < before)
    return await _lead_outs(session, list((await session.execute(stmt)).scalars()))


@router.post("/leads", status_code=status.HTTP_201_CREATED)
async def create_lead(body: LeadCreate, session: TenantSessionDep, current: WriterDep) -> LeadOut:
    if body.service_id is not None:
        await get_owned(session, Service, body.service_id, "Service")
    contact_id = await upsert_contact(
        session,
        current.tenant.id,
        name=body.name,
        phone_e164=body.phone,
        postcode=body.postcode,
        email=body.email,
    )
    lead = Lead(
        tenant_id=current.tenant.id,
        contact_id=contact_id,
        service_id=body.service_id,
        urgency=body.urgency,
        summary=body.summary,
        postcode=body.postcode,
        preferred_time=body.preferred_time,
    )
    session.add(lead)
    await session.flush()
    audit.record(
        session,
        tenant_id=current.tenant.id,
        actor_user_id=current.user.id,
        action="lead.created",
        target_type="lead",
        target_id=lead.id,
    )
    await session.commit()
    await session.refresh(lead)
    return (await _lead_outs(session, [lead]))[0]


@router.patch("/leads/{lead_id}")
async def update_lead(
    lead_id: uuid.UUID, body: LeadUpdate, session: TenantSessionDep, current: WriterDep
) -> LeadOut:
    lead = await get_owned(session, Lead, lead_id, "Lead")
    changed = sorted(body.model_fields_set)
    for field in changed:
        value = getattr(body, field)
        if value is None:
            raise AppError(422, "validation_error", f"{field} cannot be empty")
        setattr(lead, field, value)
    audit.record(
        session,
        tenant_id=current.tenant.id,
        actor_user_id=current.user.id,
        action="lead.updated",
        target_type="lead",
        target_id=lead.id,
        details={"fields": changed},
    )
    await session.commit()
    await session.refresh(lead)
    return (await _lead_outs(session, [lead]))[0]


# ---- callbacks -------------------------------------------------------------------------


@router.get("/callbacks")
async def list_callbacks(
    session: TenantSessionDep,
    _: CurrentUserDep,
    status_filter: Annotated[Literal["open", "done", "cancelled"], Query(alias="status")] = "open",
    limit: Limit = 50,
    before: Before = None,
) -> list[CallbackOut]:
    """Open callbacks by default; urgent ones first, then oldest first."""
    urgent_first = case((Callback.priority == "urgent", 0), else_=1)
    stmt = (
        select(Callback)
        .where(Callback.status == status_filter)
        .order_by(urgent_first, Callback.created_at)
        .limit(limit)
    )
    if before is not None:
        stmt = stmt.where(Callback.created_at < before)
    return await _callback_outs(session, list((await session.execute(stmt)).scalars()))


@router.patch("/callbacks/{callback_id}")
async def update_callback(
    callback_id: uuid.UUID, body: CallbackUpdate, session: TenantSessionDep, current: WriterDep
) -> CallbackOut:
    callback = await get_owned(session, Callback, callback_id, "Callback")
    callback.status = body.status
    audit.record(
        session,
        tenant_id=current.tenant.id,
        actor_user_id=current.user.id,
        action=f"callback.{body.status}",
        target_type="callback",
        target_id=callback.id,
    )
    await session.commit()
    await session.refresh(callback)
    return (await _callback_outs(session, [callback]))[0]
