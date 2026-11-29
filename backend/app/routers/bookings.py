"""Bookings for the dashboard: list, availability, manual booking, change status, move.

Every role can read; owners and managers can book and change bookings.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, Conflict
from app.deps import CurrentUserDep, TenantSessionDep, verify_origin
from app.models import (
    NO_OVERLAP,
    Booking,
    BookingSource,
    BookingStatus,
    Business,
    Contact,
    Engineer,
    Lead,
    LeadStatus,
    OutboxEvent,
    Service,
)
from app.routers._helpers import WriterDep, get_owned
from app.scheduling.availability import describe
from app.scheduling.service import available_slots, book_slot
from app.schemas.common import UkPhone, UkPostcode
from app.services import audit
from app.services.contacts import upsert_contact

router = APIRouter(prefix="/api/v1", tags=["bookings"], dependencies=[Depends(verify_origin)])


class BookingOut(BaseModel):
    id: uuid.UUID
    status: BookingStatus
    source: BookingSource
    starts_at: datetime
    ends_at: datetime
    when: str
    service_id: uuid.UUID
    service_name: str
    engineer_id: uuid.UUID
    engineer_name: str
    contact_name: str | None
    contact_phone_e164: str | None
    address_line1: str | None
    postcode: str | None
    notes: str | None
    call_id: uuid.UUID | None


class AvailabilityCheck(BaseModel):
    service_id: uuid.UUID
    from_date: date | None = None
    days: int = Field(default=7, ge=1, le=31)


class SlotOut(BaseModel):
    starts_at: datetime
    ends_at: datetime
    when: str
    free_engineers: int


class BookingCreate(BaseModel):
    service_id: uuid.UUID
    starts_at: datetime = Field(description="Must be a start time from /bookings/check")
    name: str = Field(min_length=1, max_length=200)
    phone: UkPhone | None = None
    email: EmailStr | None = None
    address_line1: str = Field(min_length=3, max_length=200)
    postcode: UkPostcode
    notes: str | None = Field(default=None, max_length=1000)


class BookingUpdate(BaseModel):
    status: BookingStatus | None = None
    starts_at: datetime | None = Field(default=None, description="Move to this start time")
    engineer_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=1000)


async def _tz(session: AsyncSession) -> str:
    return (await session.execute(select(Business.timezone))).scalar_one()


async def _outs(session: AsyncSession, bookings: list[Booking]) -> list[BookingOut]:
    if not bookings:
        return []
    tz = await _tz(session)
    services = dict((await session.execute(select(Service.id, Service.name))).tuples().all())
    engineers = dict((await session.execute(select(Engineer.id, Engineer.name))).tuples().all())
    contacts = {
        c.id: c
        for c in (
            await session.execute(
                select(Contact).where(Contact.id.in_({b.contact_id for b in bookings}))
            )
        ).scalars()
    }
    return [
        BookingOut(
            id=b.id,
            status=BookingStatus(b.status),
            source=BookingSource(b.source),
            starts_at=b.starts_at,
            ends_at=b.ends_at,
            when=describe(b.starts_at, tz),
            service_id=b.service_id,
            service_name=services[b.service_id],
            engineer_id=b.engineer_id,
            engineer_name=engineers[b.engineer_id],
            contact_name=contacts[b.contact_id].name,
            contact_phone_e164=contacts[b.contact_id].phone_e164,
            address_line1=b.address_line1,
            postcode=b.postcode,
            notes=b.notes,
            call_id=b.call_id,
        )
        for b in bookings
    ]


@router.get("/bookings")
async def list_bookings(
    session: TenantSessionDep,
    _: CurrentUserDep,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query()] = None,
    include_cancelled: bool = False,
) -> list[BookingOut]:
    """Bookings overlapping [from, to): defaults to the next 14 days."""
    start = from_ or datetime.now(UTC)
    end = to or start + timedelta(days=14)
    if end <= start:
        raise AppError(422, "validation_error", "'to' must be after 'from'")
    stmt = (
        select(Booking)
        .where(Booking.during.overlaps(Range(start, end, bounds="[)")))
        .order_by(Booking.during)
    )
    if not include_cancelled:
        stmt = stmt.where(Booking.status != BookingStatus.CANCELLED)
    return await _outs(session, list((await session.execute(stmt)).scalars()))


@router.post("/bookings/check")
async def check_availability(
    body: AvailabilityCheck, session: TenantSessionDep, _: CurrentUserDep
) -> list[SlotOut]:
    service = await get_owned(session, Service, body.service_id, "Service")
    tz = await _tz(session)
    start = None
    if body.from_date:
        start = datetime.combine(body.from_date, datetime.min.time(), ZoneInfo(tz))
    now = datetime.now(UTC)
    end = (start or now) + timedelta(days=body.days)
    slots = await available_slots(session, service, tz, start=start, end=end)
    return [
        SlotOut(
            starts_at=s.start,
            ends_at=s.end,
            when=describe(s.start, tz),
            free_engineers=len(s.engineer_ids),
        )
        for s in slots
    ]


@router.post("/bookings", status_code=status.HTTP_201_CREATED)
async def create_booking(
    body: BookingCreate, session: TenantSessionDep, current: WriterDep
) -> BookingOut:
    service = await get_owned(session, Service, body.service_id, "Service")
    tz = await _tz(session)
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
        service_id=service.id,
        status=LeadStatus.BOOKED,
        summary=f"Booked: {service.name}",
        postcode=body.postcode,
    )
    session.add(lead)
    await session.flush()
    booking = await book_slot(
        session,
        current.tenant.id,
        service,
        body.starts_at,
        tz,
        contact_id=contact_id,
        lead_id=lead.id,
        address_line1=body.address_line1,
        postcode=body.postcode,
        notes=body.notes,
        source=BookingSource.DASHBOARD,
    )
    if booking is None:
        raise Conflict("slot_unavailable", "That time is no longer available")
    session.add(
        OutboxEvent(
            tenant_id=current.tenant.id,
            kind="booking.created",
            payload={"booking_id": str(booking.id)},
            priority=5,
        )
    )
    audit.record(
        session,
        tenant_id=current.tenant.id,
        actor_user_id=current.user.id,
        action="booking.created",
        target_type="booking",
        target_id=booking.id,
    )
    await session.commit()
    return (await _outs(session, [booking]))[0]


@router.patch("/bookings/{booking_id}")
async def update_booking(
    booking_id: uuid.UUID, body: BookingUpdate, session: TenantSessionDep, current: WriterDep
) -> BookingOut:
    booking = await get_owned(session, Booking, booking_id, "Booking")
    changed = sorted(body.model_fields_set)
    if body.engineer_id is not None:
        await get_owned(session, Engineer, body.engineer_id, "Engineer")
        booking.engineer_id = body.engineer_id
    if body.starts_at is not None:
        length = booking.ends_at - booking.starts_at
        start = body.starts_at.astimezone(UTC)
        booking.during = Range(start, start + length, bounds="[)")
    if "notes" in body.model_fields_set:
        booking.notes = body.notes
    if body.status is not None:
        booking.status = body.status
    audit.record(
        session,
        tenant_id=current.tenant.id,
        actor_user_id=current.user.id,
        action="booking.updated",
        target_type="booking",
        target_id=booking.id,
        details={"fields": changed},
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if NO_OVERLAP in str(exc.orig):
            raise Conflict(
                "slot_unavailable", "That engineer already has a booking at that time"
            ) from exc
        raise
    await session.refresh(booking)
    return (await _outs(session, [booking]))[0]
