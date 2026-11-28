"""Shared plumbing for voice tools: context, registry, and helpers.

Rules every tool follows (docs/04_VOICE_AGENT_DESIGN.md):
- The tenant comes from the call, never from the model's arguments.
- Arguments are validated; the model's input is untrusted.
- Results never contain internal IDs or secrets; they only hold what the agent may say.
- Prices, services and coverage come from the database only, never from the model.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import phonenumbers
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Contact, Service

PostcodeValidator = Callable[[str], Awaitable[bool | None]]


@dataclass(slots=True)
class ToolContext:
    session: AsyncSession
    tenant_id: uuid.UUID
    call_id: uuid.UUID | None
    caller_e164: str | None  # caller ID, offered as the default contact number
    validate_postcode: PostcodeValidator


class ToolArgs(BaseModel):
    """Base for tool arguments. Unknown keys from the model are ignored."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


Handler = Callable[[ToolContext, Any], Awaitable[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    args: type[ToolArgs]
    handler: Handler
    writes: bool  # writes are idempotent per tool call ID

    def schema(self) -> dict[str, Any]:
        """OpenAI-style JSON schema for the model, without pydantic's titles."""
        schema: dict[str, Any] = _strip_titles(self.args.model_json_schema())
        return schema


def _strip_titles(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _strip_titles(v) for k, v in node.items() if k != "title"}
    if isinstance(node, list):
        return [_strip_titles(v) for v in node]
    return node


REGISTRY: dict[str, Tool] = {}


def tool[A: ToolArgs](
    name: str, description: str, args: type[A], *, writes: bool = False
) -> Callable[
    [Callable[[ToolContext, A], Awaitable[dict[str, Any]]]],
    Callable[[ToolContext, A], Awaitable[dict[str, Any]]],
]:
    def register(
        fn: Callable[[ToolContext, A], Awaitable[dict[str, Any]]],
    ) -> Callable[[ToolContext, A], Awaitable[dict[str, Any]]]:
        if name in REGISTRY:
            raise RuntimeError(f"duplicate tool {name}")
        REGISTRY[name] = Tool(name, description, args, fn, writes)
        return fn

    return register


# ---- helpers ---------------------------------------------------------------------------


def format_pence(pence: int) -> str:
    """185000 -> '£1,850', 12550 -> '£125.50'."""
    pounds = pence / 100
    return f"£{pounds:,.0f}" if pence % 100 == 0 else f"£{pounds:,.2f}"


def national(number_e164: str) -> str:
    """+447400123456 -> '07400 123456', for reading back to the caller."""

    return phonenumbers.format_number(
        phonenumbers.parse(number_e164), phonenumbers.PhoneNumberFormat.NATIONAL
    )


async def active_service_names(session: AsyncSession) -> list[str]:
    rows = await session.execute(
        select(Service.name).where(Service.active.is_(True)).order_by(Service.name)
    )
    return list(rows.scalars())


async def find_services(session: AsyncSession, query: str) -> list[Service]:
    """Active services matching what the caller asked for, best match first.

    Exact name, then name/description containing the phrase, then any significant word.
    """
    q = query.strip().lower()
    if not q:
        return []
    base = select(Service).where(Service.active.is_(True)).order_by(Service.name)
    exact = (await session.execute(base.where(func.lower(Service.name) == q))).scalars().all()
    if exact:
        return list(exact)
    phrase = f"%{_escape_like(q)}%"
    contains = (
        (
            await session.execute(
                base.where(
                    or_(
                        Service.name.ilike(phrase, escape="\\"),
                        Service.description.ilike(phrase, escape="\\"),
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    if contains:
        return list(contains)
    words = [w for w in q.replace("-", " ").split() if len(w) >= 4]
    if not words:
        return []
    conditions = [Service.name.ilike(f"%{_escape_like(w)}%", escape="\\") for w in words]
    return list((await session.execute(base.where(or_(*conditions)))).scalars().all())


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def upsert_contact(
    ctx: ToolContext,
    *,
    name: str | None,
    phone_e164: str | None,
    postcode: str | None,
) -> uuid.UUID:
    """One contact per phone number per business. New details fill in, never erase."""
    if phone_e164 is None:
        contact = Contact(tenant_id=ctx.tenant_id, name=name, postcode=postcode)
        ctx.session.add(contact)
        await ctx.session.flush()
        return contact.id
    values = insert(Contact).values(
        id=uuid.uuid7(),
        tenant_id=ctx.tenant_id,
        name=name,
        phone_e164=phone_e164,
        postcode=postcode,
    )
    stmt = values.on_conflict_do_update(
        index_elements=[Contact.tenant_id, Contact.phone_e164],
        index_where=Contact.phone_e164.is_not(None),
        set_={
            "name": func.coalesce(values.excluded.name, Contact.name),
            "postcode": func.coalesce(values.excluded.postcode, Contact.postcode),
            "updated_at": func.now(),
        },
    ).returning(Contact.id)
    contact_id: uuid.UUID = (await ctx.session.execute(stmt)).scalar_one()
    return contact_id
