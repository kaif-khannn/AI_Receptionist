"""Per-tenant call-setup config, loaded from the database and cached in memory.

Call setup (Vapi ``assistant-request``) must answer within 7.5 s, and Neon's free tier
can take ~1 s to wake. Serving the config from memory keeps that path off the database
(decision D12). Any edit to the business, its hours or the kill switch invalidates the
tenant's entries; the TTL bounds staleness across several instances.
"""

import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import time as clock_time

from sqlalchemy import select, text

from app.core.db import Database
from app.models import Business, BusinessHours, Tenant, TenantStatus
from app.models.business import EmergencyPolicy


@dataclass(frozen=True, slots=True)
class OpeningSlot:
    weekday: int  # 0 = Monday
    opens_at: clock_time
    closes_at: clock_time


@dataclass(frozen=True, slots=True)
class VoiceConfig:
    tenant_id: uuid.UUID
    phone_number_id: uuid.UUID
    ai_enabled: bool
    active: bool
    company_name: str
    timezone: str
    fallback_number_e164: str | None
    transfer_number_e164: str | None
    emergency_policy: EmergencyPolicy
    gas_safe_verified: bool
    hours: tuple[OpeningSlot, ...]

    @property
    def ai_available(self) -> bool:
        return self.active and self.ai_enabled


async def load_voice_config(db: Database, number_e164: str) -> VoiceConfig | None:
    """Resolve the called number to its tenant and load what call setup needs."""
    async with db.system_session() as session:
        row = (
            await session.execute(
                text("SELECT tenant_id, phone_number_id FROM voice_resolve_number(:n)"),
                {"n": number_e164},
            )
        ).first()
    if row is None:
        return None
    tenant_id, phone_number_id = row

    async with db.tenant_session(tenant_id) as session:
        tenant = (await session.execute(select(Tenant))).scalar_one()
        business = (await session.execute(select(Business))).scalar_one()
        hours = (
            await session.execute(
                select(BusinessHours).order_by(BusinessHours.weekday, BusinessHours.opens_at)
            )
        ).scalars()
        return VoiceConfig(
            tenant_id=tenant_id,
            phone_number_id=phone_number_id,
            ai_enabled=tenant.ai_enabled,
            active=tenant.status == TenantStatus.ACTIVE,
            company_name=business.company_name,
            timezone=business.timezone,
            fallback_number_e164=business.fallback_number_e164,
            transfer_number_e164=business.transfer_number_e164,
            emergency_policy=EmergencyPolicy(business.emergency_policy),
            gas_safe_verified=business.gas_safe_verified,
            hours=tuple(OpeningSlot(h.weekday, h.opens_at, h.closes_at) for h in hours),
        )


_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def describe_hours(hours: tuple[OpeningSlot, ...]) -> str:
    if not hours:
        return "Opening hours have not been set; offer a callback for anything time-specific."
    lines = []
    for day in range(7):
        slots = [f"{s.opens_at:%H:%M}-{s.closes_at:%H:%M}" for s in hours if s.weekday == day]
        lines.append(f"{_DAYS[day]}: {', '.join(slots) if slots else 'closed'}")
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class CallRef:
    """What every later webhook for a call needs. Never changes during a call."""

    tenant_id: uuid.UUID
    call_id: uuid.UUID
    caller_e164: str | None


class VoiceConfigCache:
    """In-process caches for the voice hot path (decision D12).

    - called number -> VoiceConfig (or None for unknown numbers), with a TTL
    - provider call ID -> CallRef, so a call's later webhooks skip the database lookup
      (bounded; a call's tenant, row ID and caller never change)
    """

    MAX_CALLS = 2000

    def __init__(self, ttl_s: float) -> None:
        self._ttl = ttl_s
        self._now = time.monotonic  # replaceable in tests
        self._entries: dict[str, tuple[float, VoiceConfig | None]] = {}
        self._calls: OrderedDict[str, CallRef] = OrderedDict()

    def call(self, provider_call_id: str) -> CallRef | None:
        ref = self._calls.get(provider_call_id)
        if ref is not None:
            self._calls.move_to_end(provider_call_id)
        return ref

    def remember_call(self, provider_call_id: str, ref: CallRef) -> None:
        self._calls[provider_call_id] = ref
        self._calls.move_to_end(provider_call_id)
        while len(self._calls) > self.MAX_CALLS:
            self._calls.popitem(last=False)

    async def get(self, db: Database, number_e164: str) -> VoiceConfig | None:
        hit = self._entries.get(number_e164)
        if hit is not None and hit[0] > self._now():
            return hit[1]
        config = await load_voice_config(db, number_e164)
        if self._ttl > 0:
            self._entries[number_e164] = (self._now() + self._ttl, config)
        return config

    def invalidate_tenant(self, tenant_id: uuid.UUID) -> None:
        stale = [n for n, (_, c) in self._entries.items() if c and c.tenant_id == tenant_id]
        for number in stale:
            del self._entries[number]

    def clear(self) -> None:
        self._entries.clear()
