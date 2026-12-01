"""Knowledge base: answers the owner has approved for the AI (docs/05)."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Float, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantOwned, Timestamps, UUIDPrimaryKey


class KnowledgeStatus(StrEnum):
    DRAFT = "draft"  # never seen by the AI
    APPROVED = "approved"  # live
    ARCHIVED = "archived"  # replaced or withdrawn; kept for the audit trail


class KnowledgeCategory(StrEnum):
    FAQ = "faq"
    POLICY = "policy"
    WARRANTY = "warranty"
    SERVICE_INFO = "service_info"
    AREA = "area"
    OTHER = "other"


class KnowledgeEntry(UUIDPrimaryKey, TenantOwned, Timestamps, Base):
    __tablename__ = "knowledge_entries"
    # FKs, CHECKs, the generated search_vector and its indexes are created in migration
    # 0009. search_vector is not mapped: it is only read inside SQL (knowledge/search.py).
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)

    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[KnowledgeCategory] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[KnowledgeStatus] = mapped_column(String(10), default=KnowledgeStatus.DRAFT)
    version: Mapped[int] = mapped_column(default=1)
    replaces_id: Mapped[uuid.UUID | None]
    created_by: Mapped[uuid.UUID | None]
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedding_model: Mapped[str | None] = mapped_column(String(100))


class KnowledgeGap(UUIDPrimaryKey, TenantOwned, Base):
    """A caller's question the AI had no approved answer for."""

    __tablename__ = "knowledge_gaps"

    call_id: Mapped[uuid.UUID | None]
    question: Mapped[str] = mapped_column(String(500))
    best_score: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
