"""Appointments. Overlaps for one engineer are impossible (exclusion constraint, D8)."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import TSTZRANGE, Range
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantOwned, Timestamps, UUIDPrimaryKey

# Name of the constraint that rejects overlapping bookings (migration 0008).
NO_OVERLAP = "ex_bookings_no_overlap"


class BookingStatus(StrEnum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class BookingSource(StrEnum):
    VOICE = "voice"
    DASHBOARD = "dashboard"


class Booking(UUIDPrimaryKey, TenantOwned, Timestamps, Base):
    __tablename__ = "bookings"
    # Composite tenant FKs, the CHECKs and the exclusion constraint are created in
    # migration 0008 with exact names.
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)

    engineer_id: Mapped[uuid.UUID]
    service_id: Mapped[uuid.UUID]
    contact_id: Mapped[uuid.UUID]
    lead_id: Mapped[uuid.UUID | None]
    call_id: Mapped[uuid.UUID | None]
    during: Mapped[Range[datetime]] = mapped_column(TSTZRANGE)
    status: Mapped[BookingStatus] = mapped_column(String(20), default=BookingStatus.CONFIRMED)
    address_line1: Mapped[str | None] = mapped_column(String(200))
    postcode: Mapped[str | None] = mapped_column(String(10))
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[BookingSource] = mapped_column(String(20), default=BookingSource.VOICE)

    @property
    def starts_at(self) -> datetime:
        assert self.during.lower is not None  # CHECK constraint guarantees it
        return self.during.lower

    @property
    def ends_at(self) -> datetime:
        assert self.during.upper is not None
        return self.during.upper
