"""Availability and booking against the database (tenant session, RLS applies)."""

import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    NO_OVERLAP,
    Booking,
    BookingSource,
    BookingStatus,
    Engineer,
    EngineerHours,
    EngineerService,
    EngineerTimeOff,
    Service,
)
from app.scheduling.availability import (
    EngineerSchedule,
    Interval,
    Slot,
    WeeklyWindow,
    free_slots,
)

NOTICE = timedelta(hours=2)  # earliest bookable time from now
HORIZON = timedelta(days=14)  # how far ahead availability is offered


async def schedules(
    session: AsyncSession, service_id: uuid.UUID, start: datetime, end: datetime
) -> list[EngineerSchedule]:
    """Active engineers qualified for the service, with hours and busy times in range."""
    engineer_ids = list(
        (
            await session.execute(
                select(Engineer.id)
                .join(EngineerService, EngineerService.engineer_id == Engineer.id)
                .where(Engineer.active.is_(True), EngineerService.service_id == service_id)
            )
        ).scalars()
    )
    if not engineer_ids:
        return []
    hours = (
        await session.execute(
            select(EngineerHours).where(EngineerHours.engineer_id.in_(engineer_ids))
        )
    ).scalars()
    time_off = (
        await session.execute(
            select(EngineerTimeOff).where(
                EngineerTimeOff.engineer_id.in_(engineer_ids),
                EngineerTimeOff.starts_at < end,
                EngineerTimeOff.ends_at > start,
            )
        )
    ).scalars()
    window = Range(start, end, bounds="[)")
    bookings = (
        await session.execute(
            select(Booking).where(
                Booking.engineer_id.in_(engineer_ids),
                Booking.status == BookingStatus.CONFIRMED,
                Booking.during.overlaps(window),
            )
        )
    ).scalars()

    weekly: dict[uuid.UUID, list[WeeklyWindow]] = {e: [] for e in engineer_ids}
    busy: dict[uuid.UUID, list[Interval]] = {e: [] for e in engineer_ids}
    for h in hours:
        weekly[h.engineer_id].append(WeeklyWindow(h.weekday, h.starts_at, h.ends_at))
    for t in time_off:
        busy[t.engineer_id].append(Interval(t.starts_at, t.ends_at))
    for b in bookings:
        busy[b.engineer_id].append(Interval(b.starts_at, b.ends_at))
    return [EngineerSchedule(e, tuple(weekly[e]), tuple(busy[e])) for e in engineer_ids]


async def available_slots(
    session: AsyncSession,
    service: Service,
    tz: str,
    *,
    now: datetime | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[Slot]:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    earliest = max(start or now, now + NOTICE)
    latest = end or now + HORIZON
    if earliest >= latest:
        return []
    duration = timedelta(minutes=service.default_duration_min)
    engineers = await schedules(session, service.id, earliest, latest)
    return free_slots(engineers, duration=duration, tz=tz, earliest=earliest, latest=latest)


async def book_slot(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    service: Service,
    starts_at: datetime,
    tz: str,
    *,
    contact_id: uuid.UUID,
    lead_id: uuid.UUID | None = None,
    call_id: uuid.UUID | None = None,
    address_line1: str | None = None,
    postcode: str | None = None,
    notes: str | None = None,
    source: BookingSource = BookingSource.VOICE,
    now: datetime | None = None,
) -> Booking | None:
    """Book the slot starting at ``starts_at`` with the least-busy free engineer that day.

    The exclusion constraint is the real guard: if another booking wins the race for an
    engineer, that insert fails and the next free engineer is tried. Returns None if
    nobody is free (the caller then offers alternatives).
    """
    duration = timedelta(minutes=service.default_duration_min)
    starts_at = starts_at.astimezone(UTC)
    ends_at = starts_at + duration
    slots = await available_slots(session, service, tz, now=now, start=starts_at, end=ends_at)
    slot = next((s for s in slots if s.start == starts_at), None)
    if slot is None:
        return None

    day_start = datetime.combine(
        starts_at.astimezone(ZoneInfo(tz)).date(), datetime.min.time(), ZoneInfo(tz)
    )
    day = Range(day_start, day_start + timedelta(days=1), bounds="[)")
    load = Counter(
        dict(
            (
                await session.execute(
                    select(Booking.engineer_id, func.count())
                    .where(
                        Booking.engineer_id.in_(slot.engineer_ids),
                        Booking.status == BookingStatus.CONFIRMED,
                        Booking.during.overlaps(day),
                    )
                    .group_by(Booking.engineer_id)
                )
            ).all()
        )
    )
    for engineer_id in sorted(slot.engineer_ids, key=lambda e: load[e]):
        booking = Booking(
            tenant_id=tenant_id,
            engineer_id=engineer_id,
            service_id=service.id,
            contact_id=contact_id,
            lead_id=lead_id,
            call_id=call_id,
            during=Range(starts_at, ends_at, bounds="[)"),
            address_line1=address_line1,
            postcode=postcode,
            notes=notes,
            source=source,
        )
        try:
            async with session.begin_nested():
                session.add(booking)
        except IntegrityError as exc:
            if NO_OVERLAP not in str(exc.orig):
                raise
            continue  # taken a moment ago: try the next free engineer
        return booking
    return None
