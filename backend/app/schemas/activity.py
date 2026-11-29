"""Calls, leads and callbacks as the owner dashboard sees them."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.models import LeadStatus, Urgency
from app.schemas.common import UkPhone, UkPostcode


class ContactOut(BaseModel):
    name: str | None
    phone_e164: str | None
    email: str | None
    postcode: str | None


class CallOut(BaseModel):
    id: uuid.UUID
    started_at: datetime
    duration_s: int | None
    caller_e164: str | None
    routing: str
    outcome: str | None
    ended_reason: str | None
    contact_name: str | None
    has_lead: bool


class TranscriptLineOut(BaseModel):
    speaker: Literal["caller", "agent"]
    content: str
    offset_ms: int | None


class CallbackOut(BaseModel):
    id: uuid.UUID
    status: Literal["open", "done", "cancelled"]
    priority: Literal["normal", "urgent"]
    reason: str
    preferred_time: str | None
    due_at: datetime | None
    created_at: datetime
    call_id: uuid.UUID | None
    contact: ContactOut


class LeadOut(BaseModel):
    id: uuid.UUID
    status: LeadStatus
    urgency: Urgency
    summary: str | None
    postcode: str | None
    preferred_time: str | None
    service_id: uuid.UUID | None
    service_name: str | None
    source_call_id: uuid.UUID | None
    created_at: datetime
    contact: ContactOut


class CallDetail(CallOut):
    cost_usd: Decimal | None
    summary: str | None
    transcript: list[TranscriptLineOut]
    lead: LeadOut | None
    callbacks: list[CallbackOut]


class LeadCreate(BaseModel):
    """A lead added by hand (e.g. a walk-in or an email enquiry)."""

    name: str = Field(min_length=1, max_length=200)
    phone: UkPhone | None = None
    email: EmailStr | None = None
    postcode: UkPostcode | None = None
    service_id: uuid.UUID | None = None
    urgency: Urgency = Urgency.ROUTINE
    summary: str = Field(min_length=3, max_length=1000)
    preferred_time: str | None = Field(default=None, max_length=200)


class LeadUpdate(BaseModel):
    status: LeadStatus | None = None
    urgency: Urgency | None = None
    summary: str | None = Field(default=None, min_length=3, max_length=1000)
    preferred_time: str | None = Field(default=None, max_length=200)


class CallbackUpdate(BaseModel):
    status: Literal["open", "done", "cancelled"]
