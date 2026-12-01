"""Knowledge base: the owner writes answers, approves them, and tests what the AI finds.

Nothing reaches callers until it is approved. Editing a live answer creates a new draft
version; the live one keeps answering until the draft is approved, which archives it.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.errors import Conflict
from app.deps import CurrentUserDep, TenantSessionDep, verify_origin
from app.knowledge.search import CONFIDENT, search, warnings_for
from app.models import KnowledgeCategory, KnowledgeEntry, KnowledgeGap, KnowledgeStatus
from app.routers._helpers import WriterDep, get_owned
from app.services import audit
from app.services.auth import CurrentUser

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(verify_origin)])


class EntryIn(BaseModel):
    title: str = Field(
        min_length=3, max_length=200, description="The question, as a caller asks it"
    )
    category: KnowledgeCategory = KnowledgeCategory.FAQ
    content: str = Field(min_length=3, max_length=4000, description="The approved answer")


class EntryUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    category: KnowledgeCategory | None = None
    content: str | None = Field(default=None, min_length=3, max_length=4000)


class EntryOut(BaseModel):
    id: uuid.UUID
    title: str
    category: KnowledgeCategory
    content: str
    status: KnowledgeStatus
    version: int
    replaces_id: uuid.UUID | None
    pending_draft_id: uuid.UUID | None = None
    approved_at: datetime | None
    updated_at: datetime
    warnings: list[str]


class TestQuestion(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    include_drafts: bool = False


class TestHit(BaseModel):
    id: uuid.UUID
    title: str
    status: KnowledgeStatus
    score: float
    confident: bool


class TestResult(BaseModel):
    would_answer: bool
    threshold: float
    hits: list[TestHit]


class GapOut(BaseModel):
    question: str
    asked_at: datetime
    call_id: uuid.UUID | None


def _out(entry: KnowledgeEntry, pending: dict[uuid.UUID, uuid.UUID] | None = None) -> EntryOut:
    return EntryOut(
        id=entry.id,
        title=entry.title,
        category=KnowledgeCategory(entry.category),
        content=entry.content,
        status=KnowledgeStatus(entry.status),
        version=entry.version,
        replaces_id=entry.replaces_id,
        pending_draft_id=(pending or {}).get(entry.id),
        approved_at=entry.approved_at,
        updated_at=entry.updated_at,
        warnings=warnings_for(entry.content),
    )


def _audit(
    current: CurrentUser, session: TenantSessionDep, action: str, entry_id: uuid.UUID
) -> None:
    audit.record(
        session,
        tenant_id=current.tenant.id,
        actor_user_id=current.user.id,
        action=action,
        target_type="knowledge_entry",
        target_id=entry_id,
    )


async def _pending_draft(session: TenantSessionDep, entry_id: uuid.UUID) -> KnowledgeEntry | None:
    return (
        await session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.replaces_id == entry_id,
                KnowledgeEntry.status == KnowledgeStatus.DRAFT,
            )
        )
    ).scalar_one_or_none()


@router.get("/knowledge")
async def list_entries(
    session: TenantSessionDep,
    _: CurrentUserDep,
    status_: Annotated[KnowledgeStatus | None, Query(alias="status")] = None,
) -> list[EntryOut]:
    """Entries by status; without a status, drafts and live entries (not archived)."""
    query = select(KnowledgeEntry).order_by(KnowledgeEntry.title, KnowledgeEntry.version)
    if status_ is None:
        query = query.where(KnowledgeEntry.status != KnowledgeStatus.ARCHIVED)
    else:
        query = query.where(KnowledgeEntry.status == status_)
    entries = list((await session.execute(query)).scalars())
    # Pending edits of live answers, whatever status was asked for.
    drafts = await session.execute(
        select(KnowledgeEntry.replaces_id, KnowledgeEntry.id).where(
            KnowledgeEntry.status == KnowledgeStatus.DRAFT,
            KnowledgeEntry.replaces_id.is_not(None),
        )
    )
    pending: dict[uuid.UUID, uuid.UUID] = {
        replaces: draft for replaces, draft in drafts if replaces is not None
    }
    return [_out(e, pending) for e in entries]


@router.post("/knowledge", status_code=status.HTTP_201_CREATED)
async def create_entry(body: EntryIn, session: TenantSessionDep, current: WriterDep) -> EntryOut:
    entry = KnowledgeEntry(
        id=uuid.uuid7(),
        tenant_id=current.tenant.id,
        title=body.title,
        category=body.category,
        content=body.content,
        status=KnowledgeStatus.DRAFT,
        version=1,
        created_by=current.user.id,
    )
    session.add(entry)
    _audit(current, session, "knowledge.created", entry.id)
    await session.commit()
    await session.refresh(entry)
    return _out(entry)


@router.patch("/knowledge/{entry_id}")
async def update_entry(
    entry_id: uuid.UUID, body: EntryUpdate, session: TenantSessionDep, current: WriterDep
) -> EntryOut:
    """Edit a draft in place. Editing a live entry returns its (new or existing) draft."""
    entry = await get_owned(session, KnowledgeEntry, entry_id, "Knowledge entry")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if entry.status == KnowledgeStatus.ARCHIVED:
        raise Conflict("entry_archived", "This answer is archived. Add a new one instead.")
    target = entry
    if entry.status == KnowledgeStatus.APPROVED:
        draft = await _pending_draft(session, entry.id)
        if draft is None:
            draft = KnowledgeEntry(
                id=uuid.uuid7(),
                tenant_id=current.tenant.id,
                title=entry.title,
                category=entry.category,
                content=entry.content,
                status=KnowledgeStatus.DRAFT,
                version=entry.version + 1,
                replaces_id=entry.id,
                created_by=current.user.id,
            )
            session.add(draft)
        target = draft
    for key, value in changes.items():
        setattr(target, key, value)
    _audit(current, session, "knowledge.edited", target.id)
    await session.commit()
    await session.refresh(target)
    return _out(target)


@router.post("/knowledge/{entry_id}/approve")
async def approve_entry(
    entry_id: uuid.UUID, session: TenantSessionDep, current: WriterDep
) -> EntryOut:
    """Make a draft live. The version it replaces is archived in the same transaction."""
    entry = await get_owned(session, KnowledgeEntry, entry_id, "Knowledge entry")
    if entry.status != KnowledgeStatus.DRAFT:
        raise Conflict("not_a_draft", "Only drafts can be approved")
    if entry.replaces_id is not None:
        old = await session.get(KnowledgeEntry, entry.replaces_id)
        if old is not None and old.status == KnowledgeStatus.APPROVED:
            old.status = KnowledgeStatus.ARCHIVED
    entry.status = KnowledgeStatus.APPROVED
    entry.approved_at = datetime.now(UTC)
    entry.approved_by = current.user.id
    _audit(current, session, "knowledge.approved", entry.id)
    await session.commit()
    await session.refresh(entry)
    return _out(entry)


@router.post("/knowledge/{entry_id}/archive")
async def archive_entry(
    entry_id: uuid.UUID, session: TenantSessionDep, current: WriterDep
) -> EntryOut:
    """Withdraw an answer (or discard a draft). Kept for the record; never searched."""
    entry = await get_owned(session, KnowledgeEntry, entry_id, "Knowledge entry")
    entry.status = KnowledgeStatus.ARCHIVED
    _audit(current, session, "knowledge.archived", entry.id)
    await session.commit()
    await session.refresh(entry)
    return _out(entry)


@router.post("/knowledge/test")
async def test_question(
    body: TestQuestion, session: TenantSessionDep, _: CurrentUserDep
) -> TestResult:
    """What the AI would find for this question, with scores."""
    hits = await search(session, body.question, include_drafts=body.include_drafts)
    approved = [h for h in hits if h.status == KnowledgeStatus.APPROVED]
    return TestResult(
        would_answer=bool(approved) and approved[0].confident,
        threshold=CONFIDENT,
        hits=[
            TestHit(
                id=h.id,
                title=h.title,
                status=KnowledgeStatus(h.status),
                score=h.score,
                confident=h.confident,
            )
            for h in hits
        ],
    )


@router.get("/knowledge/gaps")
async def list_gaps(
    session: TenantSessionDep,
    _: CurrentUserDep,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> list[GapOut]:
    """Questions the AI couldn't answer recently, newest first."""
    since = func.now() - timedelta(days=days)
    rows = await session.execute(
        select(KnowledgeGap)
        .where(KnowledgeGap.created_at >= since)
        .order_by(KnowledgeGap.created_at.desc())
        .limit(200)
    )
    return [
        GapOut(question=g.question, asked_at=g.created_at, call_id=g.call_id)
        for g in rows.scalars()
    ]
