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
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Service
from app.services import contacts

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
    # Spoken while the tool runs; None means the assistant's general holding phrase.
    holding_phrase: str | None = None

    def schema(self) -> dict[str, Any]:
        """Flat OpenAI-style JSON schema for the model.

        Vapi rejects ``$defs``/``$ref``, so referenced definitions (e.g. enums) are
        inlined; ``anyOf [X, null]`` becomes plain ``X`` (the field is optional because
        it isn't in ``required``); pydantic's titles are dropped.
        """
        raw = self.args.model_json_schema()
        defs = raw.pop("$defs", {})
        schema: dict[str, Any] = _simplify(raw, defs)
        return schema


def _simplify(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_simplify(v, defs) for v in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        target = defs[node["$ref"].rsplit("/", 1)[-1]]
        merged = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
        return _simplify(merged, defs)
    options = node.get("anyOf")
    if isinstance(options, list):
        non_null = [o for o in options if o != {"type": "null"}]
        if len(non_null) == 1 and len(non_null) < len(options):
            rest = {k: v for k, v in node.items() if k != "anyOf"}
            return _simplify({**non_null[0], **rest}, defs)
    return {
        k: _simplify(v, defs)
        for k, v in node.items()
        if k != "title" and not (k == "default" and v is None)
    }


REGISTRY: dict[str, Tool] = {}


def tool[A: ToolArgs](
    name: str,
    description: str,
    args: type[A],
    *,
    writes: bool = False,
    holding_phrase: str | None = None,
) -> Callable[
    [Callable[[ToolContext, A], Awaitable[dict[str, Any]]]],
    Callable[[ToolContext, A], Awaitable[dict[str, Any]]],
]:
    def register(
        fn: Callable[[ToolContext, A], Awaitable[dict[str, Any]]],
    ) -> Callable[[ToolContext, A], Awaitable[dict[str, Any]]]:
        if name in REGISTRY:
            raise RuntimeError(f"duplicate tool {name}")
        REGISTRY[name] = Tool(name, description, args, fn, writes, holding_phrase)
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


async def find_services(
    session: AsyncSession, query: str, *, best_only: bool = False
) -> list[Service]:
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
    # Word match, best first. best_only (for prices) keeps only the top score, so
    # "new combi boiler" finds "New boiler installation" (its description mentions combi)
    # rather than every service with "boiler"; a plain search lists all relevant ones.
    words = _words(q)
    if not words:
        return []
    scored = [(_score(words, s), s) for s in (await session.execute(base)).scalars()]
    scored = sorted((p for p in scored if p[0] > 0), key=lambda p: -p[0])
    if best_only and scored:
        return [s for score, s in scored if score == scored[0][0]]
    return [s for _, s in scored]


_STOPWORDS = frozenset(
    "the and for you your with about what how much price cost costs does can please "
    "need want get have like would could".split()
)


def _words(text: str) -> set[str]:
    """Significant lower-case words, singularised: 'boilers' -> 'boiler'."""
    raw = "".join(c if c.isalnum() else " " for c in text.lower()).split()
    return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in raw} - _STOPWORDS


def _score(words: set[str], service: Service) -> int:
    """Name matches count double; description matches count once."""
    name, description = _words(service.name), _words(service.description or "")
    return sum(2 * (w in name) + (w in description) for w in words if len(w) >= 3)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def upsert_contact(
    ctx: ToolContext,
    *,
    name: str | None,
    phone_e164: str | None,
    postcode: str | None,
) -> uuid.UUID:
    """One contact per phone number per business (see app.services.contacts)."""
    return await contacts.upsert_contact(
        ctx.session, ctx.tenant_id, name=name, phone_e164=phone_e164, postcode=postcode
    )
