"""SQLAlchemy models. Importing this package registers every table on Base.metadata."""

from app.models.audit_log import AuditLog
from app.models.auth_session import AuthSession
from app.models.base import Base
from app.models.booking import NO_OVERLAP, Booking, BookingSource, BookingStatus
from app.models.business import Business, BusinessHours, EmergencyPolicy
from app.models.catalogue import (
    Package,
    PackageFeature,
    PriceType,
    Service,
    ServiceArea,
    ServiceCategory,
)
from app.models.crm import Callback, CallbackPriority, Contact, Lead, LeadStatus, Urgency
from app.models.engineer import Engineer, EngineerHours, EngineerService, EngineerTimeOff
from app.models.knowledge import (
    KnowledgeCategory,
    KnowledgeEntry,
    KnowledgeGap,
    KnowledgeStatus,
)
from app.models.outbox import (
    EmailDelivery,
    IdempotencyKey,
    OutboxEvent,
    OutboxStatus,
    ScheduledRun,
)
from app.models.tenant import Tenant, TenantStatus
from app.models.user import User, UserRole, UserStatus
from app.models.voice import (
    Call,
    CallOutcome,
    CallRouting,
    CallSummary,
    PhoneNumber,
    PhoneNumberStatus,
    ProcessedWebhook,
    Speaker,
    TranscriptLine,
)

__all__ = [
    "NO_OVERLAP",
    "AuditLog",
    "AuthSession",
    "Base",
    "Booking",
    "BookingSource",
    "BookingStatus",
    "Business",
    "BusinessHours",
    "Call",
    "CallOutcome",
    "CallRouting",
    "CallSummary",
    "Callback",
    "CallbackPriority",
    "Contact",
    "EmailDelivery",
    "EmergencyPolicy",
    "Engineer",
    "EngineerHours",
    "EngineerService",
    "EngineerTimeOff",
    "IdempotencyKey",
    "KnowledgeCategory",
    "KnowledgeEntry",
    "KnowledgeGap",
    "KnowledgeStatus",
    "Lead",
    "LeadStatus",
    "OutboxEvent",
    "OutboxStatus",
    "Package",
    "PackageFeature",
    "PhoneNumber",
    "PhoneNumberStatus",
    "PriceType",
    "ProcessedWebhook",
    "ScheduledRun",
    "Service",
    "ServiceArea",
    "ServiceCategory",
    "Speaker",
    "Tenant",
    "TenantStatus",
    "TranscriptLine",
    "Urgency",
    "User",
    "UserRole",
    "UserStatus",
]
