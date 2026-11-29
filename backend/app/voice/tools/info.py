"""Read-only tools: business details, services, prices, packages, coverage."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.uk import normalise_postcode, postcode_is_covered
from app.models import Business, BusinessHours, Package, PriceType, Service, ServiceArea
from app.voice.config import OpeningSlot, describe_hours
from app.voice.tools.base import (
    ToolArgs,
    ToolContext,
    active_service_names,
    find_services,
    format_pence,
    tool,
)

QUOTE_WORDING = "priced after a survey, so no figure can be given on the phone"


class NoArgs(ToolArgs):
    pass


class ServiceQuery(ToolArgs):
    service: str = Field(
        min_length=1,
        max_length=120,
        description="The service the caller is asking about, in their words "
        "(e.g. 'boiler service', 'new combi boiler').",
    )


class SearchQuery(ToolArgs):
    query: str | None = Field(
        default=None,
        max_length=120,
        description="What the caller needs. Leave empty to list every service.",
    )


class PostcodeQuery(ToolArgs):
    postcode: str = Field(min_length=2, max_length=12, description="The caller's full UK postcode.")


def _is_open(slots: tuple[OpeningSlot, ...], tz: str, now: datetime | None = None) -> bool:
    local = (now or datetime.now(ZoneInfo(tz))).astimezone(ZoneInfo(tz))
    return any(
        s.weekday == local.weekday() and s.opens_at <= local.time() < s.closes_at for s in slots
    )


@tool(
    "get_business_info",
    "Company details: name, area, contact number, website, opening hours, whether it is "
    "open right now, and whether Gas Safe registration is verified.",
    NoArgs,
)
async def get_business_info(ctx: ToolContext, _: NoArgs) -> dict[str, Any]:
    business = (await ctx.session.execute(select(Business))).scalar_one()
    rows = (
        await ctx.session.execute(
            select(BusinessHours).order_by(BusinessHours.weekday, BusinessHours.opens_at)
        )
    ).scalars()
    slots = tuple(OpeningSlot(h.weekday, h.opens_at, h.closes_at) for h in rows)
    return {
        "company_name": business.company_name,
        "town": business.town,
        "phone": business.phone_e164,
        "website": business.website,
        "opening_hours": describe_hours(slots),
        "open_now": _is_open(slots, business.timezone) if slots else None,
        # Only ever true once a platform admin has verified the registration.
        "gas_safe_registered": business.gas_safe_verified,
    }


@tool(
    "search_services",
    "Find which services the company offers that match the caller's need. Use before "
    "saying whether the company does something.",
    SearchQuery,
)
async def search_services(ctx: ToolContext, args: SearchQuery) -> dict[str, Any]:
    if args.query:
        matches = await find_services(ctx.session, args.query)
    else:
        matches = list(
            (
                await ctx.session.execute(
                    select(Service).where(Service.active.is_(True)).order_by(Service.name)
                )
            ).scalars()
        )
    if not matches:
        return {
            "matches": [],
            "note": "No matching service. Do not offer it. These are the services offered.",
            "available_services": await active_service_names(ctx.session),
        }
    return {
        "matches": [
            {
                "name": s.name,
                "category": s.category,
                "description": s.description,
                "typical_duration_minutes": s.default_duration_min,
            }
            for s in matches[:8]
        ]
    }


def _price(package: Package) -> str:
    if package.price_type == PriceType.QUOTE or package.price_minor is None:
        return QUOTE_WORDING
    amount = format_pence(package.price_minor)
    return f"from {amount}" if package.price_type == PriceType.FROM else amount


async def _service_packages(
    ctx: ToolContext, query: str
) -> tuple[Service | None, list[Package], dict[str, Any] | None]:
    """Resolve one service and its active packages, or a result asking to clarify."""
    matches = await find_services(ctx.session, query, best_only=True)
    if not matches:
        return (
            None,
            [],
            {
                "found": False,
                "note": "Not a service the company offers. Never guess a price.",
                "available_services": await active_service_names(ctx.session),
            },
        )
    if len(matches) > 1 and matches[0].name.lower() != query.strip().lower():
        return (
            None,
            [],
            {"found": False, "ask_which": [s.name for s in matches[:5]]},
        )
    service = matches[0]
    packages = list(
        (
            await ctx.session.execute(
                select(Package)
                .where(Package.service_id == service.id, Package.active.is_(True))
                .options(selectinload(Package.features))
                .order_by(Package.sort_order, Package.name)
            )
        ).scalars()
    )
    return service, packages, None


@tool(
    "get_service_price",
    "Approved prices for one service. Quote only the figures returned, exactly as given.",
    ServiceQuery,
)
async def get_service_price(ctx: ToolContext, args: ServiceQuery) -> dict[str, Any]:
    service, packages, problem = await _service_packages(ctx, args.service)
    if problem is not None or service is None:
        return problem or {"found": False}
    if not packages:
        return {
            "found": True,
            "service": service.name,
            "prices": [],
            "note": "No published price. Offer a callback or a quote visit.",
        }
    return {
        "found": True,
        "service": service.name,
        "prices": [{"package": p.name, "price": _price(p)} for p in packages],
        "note": "Quote these exactly. Never add, round, combine or estimate figures.",
    }


@tool(
    "compare_packages",
    "What each package of a service includes and excludes, with conditions. Use when the "
    "caller asks about the difference between options.",
    ServiceQuery,
)
async def compare_packages(ctx: ToolContext, args: ServiceQuery) -> dict[str, Any]:
    service, packages, problem = await _service_packages(ctx, args.service)
    if problem is not None or service is None:
        return problem or {"found": False}
    return {
        "found": True,
        "service": service.name,
        "packages": [
            {
                "name": p.name,
                "price": _price(p),
                "description": p.description,
                "includes": [
                    f.feature + (f" ({f.conditions})" if f.conditions else "")
                    for f in p.features
                    if f.included
                ],
                "excludes": [
                    f.feature + (f" ({f.conditions})" if f.conditions else "")
                    for f in p.features
                    if not f.included
                ],
            }
            for p in packages
        ],
    }


@tool(
    "check_service_area",
    "Whether the company covers the caller's postcode. Read the postcode back to the "
    "caller before calling this.",
    PostcodeQuery,
)
async def check_service_area(ctx: ToolContext, args: PostcodeQuery) -> dict[str, Any]:
    try:
        postcode = normalise_postcode(args.postcode)
    except ValueError:
        return {"valid": False, "note": "That isn't a full UK postcode. Ask them to repeat it."}
    exists = await ctx.validate_postcode(postcode)
    if exists is False:
        return {
            "valid": False,
            "postcode": postcode,
            "note": "That postcode doesn't exist. Read it back and ask them to check it.",
        }
    prefixes = list((await ctx.session.execute(select(ServiceArea.prefix))).scalars())
    return {
        "valid": True,
        "postcode": postcode,
        "covered": postcode_is_covered(postcode, prefixes),
        # None: the postcode lookup service was unreachable; format was checked only.
        "verified": exists is True,
    }
