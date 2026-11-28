"""SQLAlchemy models. Importing this package registers every table on Base.metadata."""

from app.models.audit_log import AuditLog
from app.models.auth_session import AuthSession
from app.models.base import Base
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
from app.models.outbox import IdempotencyKey, OutboxEvent
from app.models.tenant import Tenant, TenantStatus
from app.models.user import User, UserRole, UserStatus
from app.models.voice import Call, CallRouting, PhoneNumber, PhoneNumberStatus, ProcessedWebhook

__all__ = [
    "AuditLog",
    "AuthSession",
    "Base",
    "Business",
    "BusinessHours",
    "Call",
    "CallRouting",
    "Callback",
    "CallbackPriority",
    "Contact",
    "EmergencyPolicy",
    "Engineer",
    "EngineerHours",
    "EngineerService",
    "EngineerTimeOff",
    "IdempotencyKey",
    "Lead",
    "LeadStatus",
    "OutboxEvent",
    "Package",
    "PackageFeature",
    "PhoneNumber",
    "PhoneNumberStatus",
    "PriceType",
    "ProcessedWebhook",
    "Service",
    "ServiceArea",
    "ServiceCategory",
    "Tenant",
    "TenantStatus",
    "Urgency",
    "User",
    "UserRole",
    "UserStatus",
]
