"""Booking tools: offer real free times and book them (Phase 5).

Times go to and from the model as local wall-clock ISO strings ("2026-12-07T09:00") in
the business's timezone; the engineer is chosen by the server and never named.
"""

from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from sqlalchemy import select

from app.core.uk import normalise_postcode, postcode_is_covered
from app.models import Business, LeadStatus, Service, ServiceArea, Urgency
from app.scheduling.availability import PartOfDay, Slot, describe, pick_options
from app.scheduling.service import NOTICE, available_slots, book_slot
from app.voice.tools.base import (
    ToolArgs,
    ToolContext,
    find_services,
    national,
    tool,
    upsert_contact,
)
from app.voice.tools.capture import NEED_NUMBER, _Contact, _event, _phone, _upsert_lead

LOCAL_FORMAT = "%Y-%m-%dT%H:%M"


class AvailabilityArgs(ToolArgs):
    service: str = Field(min_length=1, max_length=120, description="The service needed.")
    preferred_date: date | None = Field(
        default=None, description="Earliest day the caller wants, as YYYY-MM-DD, if they said."
    )
    part_of_day: PartOfDay = Field(
        default=PartOfDay.ANY, description="morning, afternoon, evening or any."
    )


class BookingArgs(_Contact):
    service: str = Field(min_length=1, max_length=120, description="The service needed.")
    start: str = Field(
        description="Exactly the 'start' value of the option the caller chose "
        "(local time, e.g. 2026-12-07T09:00)."
    )
    address_line1: str = Field(
        min_length=3, max_length=200, description="First line of the address for the visit."
    )
    postcode: str = Field(max_length=12, description="Postcode for the visit.")
    notes: str | None = Field(
        default=None, max_length=1000, description="Anything the engineer should know."
    )

    @field_validator("start")
    @classmethod
    def _start(cls, value: str) -> str:
        datetime.strptime(value, LOCAL_FORMAT)  # raises ValueError if malformed
        return value


async def _one_service(ctx: ToolContext, query: str) -> Service | dict[str, Any]:
    matches = await find_services(ctx.session, query, best_only=True)
    if len(matches) == 1:
        return matches[0]
    if matches:
        return {"found": False, "ask_which": [s.name for s in matches[:5]]}
    return {"found": False, "note": "Not a service the company offers. Don't book it."}


def _option(slot: Slot, tz: str) -> dict[str, str]:
    return {
        "start": slot.start.astimezone(ZoneInfo(tz)).strftime(LOCAL_FORMAT),
        "say": describe(slot.start, tz),
    }


async def _timezone(ctx: ToolContext) -> str:
    return (await ctx.session.execute(select(Business.timezone))).scalar_one()


@tool(
    "check_availability",
    "Free appointment times for a service. Offer the returned options only; never "
    "suggest a time that isn't listed.",
    AvailabilityArgs,
)
async def check_availability(ctx: ToolContext, args: AvailabilityArgs) -> dict[str, Any]:
    service = await _one_service(ctx, args.service)
    if isinstance(service, dict):
        return service
    tz = await _timezone(ctx)
    slots = await available_slots(ctx.session, service, tz)
    options = pick_options(slots, tz=tz, preferred_day=args.preferred_date, part=args.part_of_day)
    if not options and (args.preferred_date or args.part_of_day != PartOfDay.ANY):
        options = pick_options(slots, tz=tz)  # nothing matching: offer the earliest instead
    if not options:
        return {
            "service": service.name,
            "options": [],
            "note": "No free times in the next two weeks. Offer a callback from the team.",
        }
    return {
        "service": service.name,
        "duration_minutes": service.default_duration_min,
        "options": [_option(s, tz) for s in options],
        "note": "Offer these times. When booking, pass the chosen option's 'start' exactly.",
    }


@tool(
    "book_appointment",
    "Book the time the caller chose from check_availability. Confirm name, number, address "
    "and postcode first. Only say it's booked if this returns booked: true.",
    BookingArgs,
    writes=True,
)
async def book_appointment(ctx: ToolContext, args: BookingArgs) -> dict[str, Any]:
    service = await _one_service(ctx, args.service)
    if isinstance(service, dict):
        return {**service, "booked": False}
    phone = _phone(ctx, args.phone)
    if phone is None:
        return NEED_NUMBER
    postcode = normalise_postcode(args.postcode)  # validated by _Contact
    prefixes = list((await ctx.session.execute(select(ServiceArea.prefix))).scalars())
    if not postcode_is_covered(postcode, prefixes):
        return {
            "booked": False,
            "note": "That postcode isn't in the area the company covers. Don't book; offer "
            "to pass their details to the team instead.",
        }

    tz = await _timezone(ctx)
    starts_at = datetime.strptime(args.start, LOCAL_FORMAT).replace(tzinfo=ZoneInfo(tz))
    if starts_at.astimezone(UTC) < datetime.now(UTC) + NOTICE:
        return {"booked": False, "note": "That time is too soon or has passed. Check again."}

    contact_id = await upsert_contact(ctx, name=args.name, phone_e164=phone, postcode=postcode)
    lead = await _upsert_lead(
        ctx,
        contact_id=contact_id,
        urgency=Urgency.ROUTINE,
        summary=f"Booked: {service.name}" + (f". {args.notes}" if args.notes else ""),
        postcode=postcode,
        service=service.name,
        preferred_time=describe(starts_at, tz),
        status=LeadStatus.BOOKED,
    )
    booking = await book_slot(
        ctx.session,
        ctx.tenant_id,
        service,
        starts_at,
        tz,
        contact_id=contact_id,
        lead_id=lead.id,
        call_id=ctx.call_id,
        address_line1=args.address_line1,
        postcode=postcode,
        notes=args.notes,
    )
    if booking is None:
        lead.status = LeadStatus.NEW
        slots = await available_slots(ctx.session, service, tz, start=starts_at)
        return {
            "booked": False,
            "note": "That time has just been taken. Apologise and offer these instead.",
            "options": [_option(s, tz) for s in pick_options(slots, tz=tz, max_options=3)],
        }
    _event(ctx, "booking.created", {"booking_id": str(booking.id)}, priority=5)
    return {
        "booked": True,
        "when": describe(booking.starts_at, tz),
        "address": f"{args.address_line1}, {postcode}",
        "contact_number": national(phone),
        "note": "Confirm the day, time and address back to them. The team may call to "
        "confirm. Don't name the engineer.",
    }
