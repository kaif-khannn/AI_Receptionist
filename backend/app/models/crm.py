"""Contacts, leads and callbacks: what the AI captures from callers."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantOwned, Timestamps, UUIDPrimaryKey, tenant_fk


class Contact(UUIDPrimaryKey, TenantOwned, Timestamps, Base):
    __tablename__ = "contacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        Index(
            "uq_contacts_tenant_phone",
            "tenant_id",
            "phone_e164",
            unique=True,
            postgresql_where=text("phone_e164 IS NOT NULL"),
        ),
    )

    name: Mapped[str | None] = mapped_column(String(200))
    phone_e164: Mapped[str | None] = mapped_column(String(16))
    email: Mapped[str | None] = mapped_column(String(320))
    postcode: Mapped[str | None] = mapped_column(String(10))


class LeadStatus(StrEnum):
    NEW = "new"
    QUALIFIED = "qualified"
    CALLBACK_REQUIRED = "callback_required"
    QUOTED = "quoted"
    BOOKED = "booked"
    COMPLETED = "completed"
    NOT_INTERESTED = "not_interested"
    LOST = "lost"
    CANCELLED = "cancelled"
    DUPLICATE = "duplicate"


class Urgency(StrEnum):
    ROUTINE = "routine"
    SOON = "soon"  # within a few days
    URGENT = "urgent"  # no heating / hot water
    EMERGENCY = "emergency"  # gas smell / CO


class Lead(UUIDPrimaryKey, TenantOwned, Timestamps, Base):
    __tablename__ = "leads"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("contact_id", "contacts", ondelete="RESTRICT"),
        tenant_fk("source_call_id", "calls", ondelete="RESTRICT"),
        # service_id FK (ON DELETE SET NULL (service_id)) is created in migration 0004.
        Index(
            "uq_leads_tenant_call",
            "tenant_id",
            "source_call_id",
            unique=True,
            postgresql_where=text("source_call_id IS NOT NULL"),
        ),
    )

    contact_id: Mapped[uuid.UUID]
    service_id: Mapped[uuid.UUID | None]
    source_call_id: Mapped[uuid.UUID | None]
    status: Mapped[LeadStatus] = mapped_column(String(30), default=LeadStatus.NEW)
    urgency: Mapped[Urgency] = mapped_column(String(20), default=Urgency.ROUTINE)
    summary: Mapped[str | None] = mapped_column(Text)
    postcode: Mapped[str | None] = mapped_column(String(10))
    preferred_time: Mapped[str | None] = mapped_column(String(200))


class CallbackPriority(StrEnum):
    NORMAL = "normal"
    URGENT = "urgent"


class Callback(UUIDPrimaryKey, TenantOwned, Timestamps, Base):
    __tablename__ = "callbacks"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("contact_id", "contacts", ondelete="RESTRICT"),
        tenant_fk("call_id", "calls", ondelete="RESTRICT"),
    )

    contact_id: Mapped[uuid.UUID]
    call_id: Mapped[uuid.UUID | None]
    reason: Mapped[str] = mapped_column(Text)
    preferred_time: Mapped[str | None] = mapped_column(String(200))
    priority: Mapped[CallbackPriority] = mapped_column(String(10), default=CallbackPriority.NORMAL)
    status: Mapped[str] = mapped_column(String(20), default="open")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
