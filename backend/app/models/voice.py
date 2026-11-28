"""Voice: the business's phone numbers, calls, and processed provider webhooks."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantOwned, Timestamps, UUIDPrimaryKey, tenant_fk


class PhoneNumberStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class PhoneNumber(UUIDPrimaryKey, TenantOwned, Timestamps, Base):
    """A number callers dial. The tenant for a call is resolved from this, never from
    anything the caller says."""

    __tablename__ = "phone_numbers"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)

    provider: Mapped[str] = mapped_column(String(20), default="vapi")
    # Globally unique: one number belongs to exactly one business.
    number_e164: Mapped[str] = mapped_column(String(16), unique=True)
    status: Mapped[PhoneNumberStatus] = mapped_column(
        String(20), default=PhoneNumberStatus.ACTIVE, server_default=PhoneNumberStatus.ACTIVE
    )


class CallRouting(StrEnum):
    AI = "ai"  # handled by the AI receptionist
    FALLBACK = "fallback"  # kill switch / suspended: forwarded to the fallback number
    UNAVAILABLE = "unavailable"  # AI off and no fallback number: caller told to try later


class Call(UUIDPrimaryKey, TenantOwned, Timestamps, Base):
    __tablename__ = "calls"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("provider", "provider_call_id"),
        # Numbers with call history are deactivated (status), not deleted.
        tenant_fk("phone_number_id", "phone_numbers", ondelete="RESTRICT"),
    )

    provider: Mapped[str] = mapped_column(String(20), default="vapi")
    provider_call_id: Mapped[str] = mapped_column(String(100))
    phone_number_id: Mapped[uuid.UUID | None]
    caller_e164: Mapped[str | None] = mapped_column(String(16))
    routing: Mapped[CallRouting] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_s: Mapped[int | None]
    # Set at end of call (Phase 3c), e.g. lead_created, callback_requested, transferred.
    outcome: Mapped[str | None] = mapped_column(String(30))


class ProcessedWebhook(Base):
    """Replay / duplicate protection for provider webhooks. Not tenant data."""

    __tablename__ = "processed_webhooks"

    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
