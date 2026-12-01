"""Scheduled jobs run by the worker (docs/07 workflows 6 and 7).

Each (job, tenant, day) runs once across any number of workers: the run is claimed by
inserting into scheduled_runs in the same transaction as the work, so a failure rolls
the claim back and the next check retries it.
"""

import time
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.models import (
    Business,
    Call,
    Callback,
    CallOutcome,
    KnowledgeGap,
    Lead,
    ScheduledRun,
    TranscriptLine,
    Urgency,
)
from app.notify.email import EmailMessage, EmailSender
from app.worker.handlers import EventContext, recipients, send_once

log = structlog.get_logger("worker.scheduled")

REPORT_HOUR = 7  # local time of each business
CHECK_EVERY_S = 300

_last_check = 0.0


async def _claim(session: AsyncSession, job: str, run_key: str) -> bool:
    row = (
        await session.execute(
            insert(ScheduledRun)
            .values(job=job, run_key=run_key)
            .on_conflict_do_nothing()
            .returning(ScheduledRun.job)
        )
    ).first()
    return row is not None


async def _tenants(db: Database) -> list[uuid.UUID]:
    async with db.system_session() as session:
        rows = await session.execute(text("SELECT tenant_id FROM worker_active_tenants()"))
        return [r[0] for r in rows]


def _day_bounds(day: date, tz: str) -> tuple[datetime, datetime]:
    start = datetime.combine(day, datetime.min.time(), ZoneInfo(tz))
    return start, start + timedelta(days=1)


async def daily_report(
    session: AsyncSession, tenant_id: uuid.UUID, sender: EmailSender, day: date
) -> bool:
    """Owner's summary of one day. Skipped when nothing happened and nothing is open."""
    business = (await session.execute(select(Business))).scalar_one()
    start, end = _day_bounds(day, business.timezone)
    in_day = (Call.started_at >= start) & (Call.started_at < end)
    outcomes = dict(
        (
            await session.execute(
                select(Call.outcome, func.count()).where(in_day).group_by(Call.outcome)
            )
        ).all()
    )
    calls = sum(outcomes.values())
    leads = (
        await session.execute(
            select(func.count())
            .select_from(Lead)
            .where(Lead.created_at >= start, Lead.created_at < end)
        )
    ).scalar_one()
    emergencies = (
        await session.execute(
            select(func.count())
            .select_from(Lead)
            .where(
                Lead.created_at >= start, Lead.created_at < end, Lead.urgency == Urgency.EMERGENCY
            )
        )
    ).scalar_one()
    open_callbacks = (
        await session.execute(
            select(func.count()).select_from(Callback).where(Callback.status == "open")
        )
    ).scalar_one()
    unanswered = (
        await session.execute(
            select(func.count())
            .select_from(KnowledgeGap)
            .where(KnowledgeGap.created_at >= start, KnowledgeGap.created_at < end)
        )
    ).scalar_one()
    if not calls and not open_callbacks:
        return False

    def n(outcome: CallOutcome) -> int:
        return int(outcomes.get(outcome.value, 0))

    failed = n(CallOutcome.FAILED) + n(CallOutcome.MISSED)
    body = [
        f"{business.company_name}: your AI receptionist on {day:%A %d %B %Y}",
        "",
        f"Calls answered:        {calls - failed}",
        f"Missed / failed:       {failed}",
        f"Forwarded (AI off):    {n(CallOutcome.FORWARDED_TO_FALLBACK)}",
        f"New enquiries:         {leads}",
        f"Bookings made:         {n(CallOutcome.BOOKING_CONFIRMED)}",
        f"Callbacks requested:   {n(CallOutcome.CALLBACK_REQUESTED)}",
        f"Transferred to you:    {n(CallOutcome.TRANSFERRED)}",
        f"Emergencies:           {emergencies}",
        f"Unanswered questions:  {unanswered}",
        "",
        f"Callbacks still open:  {open_callbacks}",
        "",
        *(
            [
                "Callers asked questions the AI had no answer for. Add answers under",
                "Knowledge in your dashboard.",
                "",
            ]
            if unanswered
            else []
        ),
        "-- Sent by your AI receptionist",
    ]
    subject = f"Daily report {day:%d %b}: {calls} call{'s' if calls != 1 else ''}"
    if open_callbacks:
        subject += f", {open_callbacks} callback{'s' if open_callbacks != 1 else ''} to do"
    ctx = EventContext(session, tenant_id, uuid.uuid4(), {}, sender)
    return await send_once(
        ctx,
        f"daily:{day.isoformat()}",
        "daily.report",
        EmailMessage(await recipients(session), subject, "\n".join(body)),
    )


async def purge_transcripts(session: AsyncSession) -> int:
    """Delete transcript lines (and logged unanswered questions: callers' own words) older
    than the business's retention period."""
    business = (await session.execute(select(Business))).scalar_one()
    cutoff = func.now() - timedelta(days=business.transcript_retention_days)
    old_calls = select(Call.id).where(Call.started_at < cutoff)
    result = await session.execute(
        delete(TranscriptLine).where(TranscriptLine.call_id.in_(old_calls))
    )
    gaps = await session.execute(delete(KnowledgeGap).where(KnowledgeGap.created_at < cutoff))
    return int(result.rowcount or 0) + int(gaps.rowcount or 0)  # type: ignore[attr-defined]


async def run_tenant_jobs(
    db: Database, tenant_id: uuid.UUID, sender: EmailSender, now: datetime | None = None
) -> None:
    async with db.tenant_session(tenant_id) as session:
        business = (await session.execute(select(Business))).scalar_one()
        local_now = (now or datetime.now(ZoneInfo(business.timezone))).astimezone(
            ZoneInfo(business.timezone)
        )
        today = local_now.date()

    # Retention: once a day, any time.
    async with db.tenant_session(tenant_id) as session:
        if await _claim(session, "retention", f"{tenant_id}:{today.isoformat()}"):
            purged = await purge_transcripts(session)
            await session.commit()
            if purged:
                log.info("retention_purged", tenant_id=str(tenant_id), lines=purged)

    # Daily report: from 07:00 local, about yesterday.
    if local_now.hour >= REPORT_HOUR:
        yesterday = today - timedelta(days=1)
        async with db.tenant_session(tenant_id) as session:
            if await _claim(session, "daily_report", f"{tenant_id}:{yesterday.isoformat()}"):
                await daily_report(session, tenant_id, sender, yesterday)
                await session.commit()


async def run_due_jobs(db: Database, sender: EmailSender, *, force: bool = False) -> None:
    """Called every worker loop; does real work at most every CHECK_EVERY_S seconds."""
    global _last_check
    if not force and time.monotonic() - _last_check < CHECK_EVERY_S:
        return
    _last_check = time.monotonic()
    for tenant_id in await _tenants(db):
        try:
            await run_tenant_jobs(db, tenant_id, sender)
        except Exception:
            log.exception("scheduled_job_failed", tenant_id=str(tenant_id))
