"""Voice: the business's phone numbers, calls, and processed provider webhooks."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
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
    # Saved Vapi assistant used for browser (web) calls to this business.
    vapi_assistant_id: Mapped[str | None] = mapped_column(String(100), unique=True)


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
    # Set at end of call: see CallOutcome.
    outcome: Mapped[str | None] = mapped_column(String(30))
    ended_reason: Mapped[str | None] = mapped_column(String(80))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    # Vapi live-control URL: a capability URL, never logged or returned by the API.
    control_url: Mapped[str | None] = mapped_column(Text)
    # Set once when the keyword detector forces the safety script into a live call.
    safety_triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    transferred: Mapped[bool] = mapped_column(default=False, server_default="false")


class CallOutcome(StrEnum):
    EMERGENCY_ESCALATED = "emergency_escalated"
    TRANSFERRED = "transferred"
    BOOKING_CONFIRMED = "booking_confirmed"  # Phase 5
    CALLBACK_REQUESTED = "callback_requested"
    LEAD_CREATED = "lead_created"
    INFORMATION_ONLY = "information_only"
    FORWARDED_TO_FALLBACK = "forwarded_to_fallback"
    MISSED = "missed"
    FAILED = "failed"


class Speaker(StrEnum):
    CALLER = "caller"
    AGENT = "agent"


class TranscriptLine(UUIDPrimaryKey, TenantOwned, Base):
    __tablename__ = "transcripts"
    __table_args__ = (
        UniqueConstraint("call_id", "seq"),
        tenant_fk("call_id", "calls", ondelete="CASCADE"),
    )

    call_id: Mapped[uuid.UUID]
    seq: Mapped[int]
    speaker: Mapped[Speaker] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    offset_ms: Mapped[int | None]


class CallSummary(UUIDPrimaryKey, TenantOwned, Base):
    __tablename__ = "call_summaries"
    __table_args__ = (
        UniqueConstraint("call_id"),
        tenant_fk("call_id", "calls", ondelete="CASCADE"),
    )

    call_id: Mapped[uuid.UUID]
    summary: Mapped[str | None] = mapped_column(Text)
    extracted_data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProcessedWebhook(Base):
    """Replay / duplicate protection for provider webhooks. Not tenant data."""

    __tablename__ = "processed_webhooks"

    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
