"""Phase 4: outbox worker, owner emails, retries, scheduled jobs and retention."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.db import Database
from app.notify.email import ConsoleSender, EmailError, EmailMessage
from app.worker import scheduled
from app.worker.outbox import backoff, run_once
from tests.conftest import run_sql
from tests.test_voice_events import (  # noqa: F401 (fixtures)
    control,
    end_of_call,
    owner,
)
from tests.test_voice_tools import call_tool

OWNER_EMAIL = "owner@abc-heating.example.com"


class FakeSender:
    name = "fake"

    def __init__(self) -> None:
        self.sent: list[tuple[EmailMessage, str]] = []
        self.fail = False

    async def send(self, message: EmailMessage, idempotency_key: str) -> str | None:
        if self.fail:
            raise EmailError("provider down")
        self.sent.append((message, idempotency_key))
        return f"msg-{len(self.sent)}"


# ---- without a database ----------------------------------------------------------------


def test_backoff_grows_and_caps() -> None:
    assert timedelta(seconds=24) <= backoff(1) <= timedelta(seconds=36)
    assert timedelta(seconds=96) <= backoff(3) <= timedelta(seconds=144)
    assert backoff(30) <= timedelta(seconds=3600 * 1.2)


def test_console_sender_writes_a_file(tmp_path: Path) -> None:
    sender = ConsoleSender(str(tmp_path))
    asyncio.run(sender.send(EmailMessage(("a@example.com",), "Hello", "Body"), "event:1/x"))
    [file] = list(tmp_path.iterdir())
    assert "event_1_x" in file.name
    assert file.read_text(encoding="utf-8").startswith("To: a@example.com\nSubject: Hello")


# ---- with the database -----------------------------------------------------------------


@pytest.fixture
def worker_db(db_settings: Settings) -> Settings:
    return db_settings


def _in_loop[T](settings: Settings, job: Callable[[Database], Awaitable[T]]) -> T:
    """Each asyncio.run gets its own Database: pooled connections belong to one loop."""

    async def go() -> T:
        db = Database(settings)
        try:
            return await job(db)
        finally:
            await db.dispose()

    return asyncio.run(go())


def work(settings: Settings, sender: FakeSender, max_attempts: int = 8) -> int:
    return _in_loop(settings, lambda db: run_once(db, sender, max_attempts))


def tenant_jobs(
    settings: Settings, tenant_id: Any, sender: FakeSender, now: datetime | None = None
) -> None:
    _in_loop(settings, lambda db: scheduled.run_tenant_jobs(db, tenant_id, sender, now=now))


def q(owner_url: str, sql: str) -> list[Any]:
    return run_sql(owner_url, sql)


def _finished_call_with_lead(client: TestClient) -> None:
    call_tool(
        client,
        "create_lead",
        {"name": "Sam", "service": "Boiler service", "summary": "Annual service"},
    )
    end_of_call(
        client,
        [
            {"role": "bot", "message": "Hello, you're through to ABC Heating."},
            {"role": "user", "message": "I need a boiler service."},
        ],
    )


@pytest.mark.db
def test_call_summary_email_sent_once(
    owner: TestClient,  # noqa: F811
    owner_url: str,
    worker_db: Settings,
) -> None:
    _finished_call_with_lead(owner)
    sender = FakeSender()

    assert work(worker_db, sender) == 2  # lead.saved + call.completed
    [(message, key)] = sender.sent
    assert message.to == (OWNER_EMAIL,)
    assert message.subject == "New enquiry: Sam"
    assert "Contact:  07400 123456" in message.text
    assert "Caller: I need a boiler service." in message.text
    assert key.endswith(":call:" + q(owner_url, "SELECT id::text FROM calls")[0][0])
    assert q(owner_url, "SELECT DISTINCT status FROM outbox_events") == [("done",)]

    # Nothing left to do, and a replayed event never emails twice.
    assert work(worker_db, sender) == 0
    run_sql(owner_url, "UPDATE outbox_events SET status = 'pending', next_attempt_at = now()")
    work(worker_db, sender)
    assert len(sender.sent) == 1
    assert q(owner_url, "SELECT kind, provider FROM email_deliveries") == [
        ("call.completed", "fake")
    ]


@pytest.mark.db
def test_business_email_overrides_owner_logins(
    owner: TestClient,  # noqa: F811
    worker_db: Settings,
) -> None:
    owner.patch("/api/v1/business", json={"email": "office@abc-heating.example.com"})
    _finished_call_with_lead(owner)
    sender = FakeSender()
    work(worker_db, sender)
    assert sender.sent[0][0].to == ("office@abc-heating.example.com",)


@pytest.mark.db
def test_emergency_alert_is_urgent_and_first(
    owner: TestClient,  # noqa: F811
    worker_db: Settings,
) -> None:
    call_tool(owner, "escalate_emergency", {"kind": "gas_smell", "details": "Smells gas"})
    end_of_call(owner, [{"role": "user", "message": "I can smell gas"}])
    sender = FakeSender()
    work(worker_db, sender)
    subjects = [m.subject for m, _ in sender.sent]
    assert subjects[0] == "URGENT: smell of gas reported - call 07400 123456 now"
    assert "0800 111 999" in sender.sent[0][0].text
    assert subjects[1].startswith("EMERGENCY call")


@pytest.mark.db
def test_failures_retry_with_backoff_then_go_dead(
    owner: TestClient,  # noqa: F811
    owner_url: str,
    worker_db: Settings,
) -> None:
    _finished_call_with_lead(owner)
    sender = FakeSender()
    sender.fail = True

    work(worker_db, sender, max_attempts=2)
    [row] = q(
        owner_url,
        "SELECT status, attempts, next_attempt_at > now(), last_error FROM outbox_events"
        " WHERE kind = 'call.completed'",
    )
    assert tuple(row[:3]) == ("pending", 1, True)
    assert row[3] == "EmailError: provider down"

    run_sql(owner_url, "UPDATE outbox_events SET next_attempt_at = now()")
    work(worker_db, sender, max_attempts=2)
    assert q(owner_url, "SELECT status FROM outbox_events WHERE kind = 'call.completed'") == [
        ("dead",)
    ]
    assert sender.sent == []


@pytest.mark.db
def test_expired_lease_is_reclaimed_and_unknown_kinds_go_dead(
    owner: TestClient,  # noqa: F811
    owner_url: str,
    worker_db: Settings,
) -> None:
    tid = q(owner_url, "SELECT id::text FROM tenants")[0][0]
    run_sql(
        owner_url,
        "INSERT INTO outbox_events (id, tenant_id, kind, status, locked_until)"
        " VALUES (gen_random_uuid(), :t, 'lead.saved', 'processing', now() - interval '1 minute'),"
        " (gen_random_uuid(), :t, 'mystery.kind', 'pending', NULL)",
        params={"t": tid},
    )
    work(worker_db, FakeSender())
    assert sorted(q(owner_url, "SELECT kind, status FROM outbox_events")) == [
        ("lead.saved", "done"),
        ("mystery.kind", "dead"),
    ]


def _yesterday() -> date:
    return datetime.now(ZoneInfo("Europe/London")).date() - timedelta(days=1)


@pytest.mark.db
def test_daily_report_runs_once_per_day(
    owner: TestClient,  # noqa: F811
    owner_url: str,
    worker_db: Settings,
) -> None:
    _finished_call_with_lead(owner)
    yesterday_noon = datetime.combine(_yesterday(), datetime.min.time()) + timedelta(hours=12)
    run_sql(
        owner_url,
        "UPDATE calls SET started_at = :t",
        params={"t": yesterday_noon.replace(tzinfo=ZoneInfo("Europe/London"))},
    )
    run_sql(
        owner_url,
        "UPDATE leads SET created_at = :t",
        params={"t": yesterday_noon.replace(tzinfo=ZoneInfo("Europe/London"))},
    )
    tid = q(owner_url, "SELECT id FROM tenants")[0][0]
    sender = FakeSender()
    eight_am = datetime.now(ZoneInfo("Europe/London")).replace(hour=8)

    tenant_jobs(worker_db, tid, sender, eight_am)
    tenant_jobs(worker_db, tid, sender, eight_am)

    [(message, _)] = sender.sent
    assert message.subject == f"Daily report {_yesterday():%d %b}: 1 call"
    assert "New enquiries:         1" in message.text


@pytest.mark.db
def test_no_daily_report_before_seven_or_on_quiet_days(
    owner: TestClient,  # noqa: F811
    owner_url: str,
    worker_db: Settings,
) -> None:
    tid = q(owner_url, "SELECT id FROM tenants")[0][0]
    sender = FakeSender()
    six_am = datetime.now(ZoneInfo("Europe/London")).replace(hour=6)
    tenant_jobs(worker_db, tid, sender, six_am)
    eight_am = six_am.replace(hour=8)
    tenant_jobs(worker_db, tid, sender, eight_am)
    assert sender.sent == []  # quiet day: nothing to report


@pytest.mark.db
def test_transcripts_purged_after_retention_period(
    owner: TestClient,  # noqa: F811
    owner_url: str,
    worker_db: Settings,
) -> None:
    end_of_call(owner, [{"role": "user", "message": "Old call"}])
    run_sql(owner_url, "UPDATE calls SET started_at = now() - interval '10 days'")
    run_sql(owner_url, "UPDATE businesses SET transcript_retention_days = 7")
    tid = q(owner_url, "SELECT id FROM tenants")[0][0]
    tenant_jobs(worker_db, tid, FakeSender())
    assert q(owner_url, "SELECT count(*) FROM transcripts") == [(0,)]
    assert q(owner_url, "SELECT count(*) FROM calls") == [(1,)]  # the call record stays
