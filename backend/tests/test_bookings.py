"""Phase 5: availability, booking by voice and API, and the double-booking guard."""

import asyncio
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.core.db import Database
from app.main import create_app
from app.worker.outbox import run_once
from tests.conftest import run_sql, signup
from tests.test_voice_events import end_of_call
from tests.test_voice_tools import (  # noqa: F401 (fixtures)
    call_tool,
    owner,
    postcodes,
    start_call,
    voice_db_settings,
)
from tests.test_worker import FakeSender

pytestmark = pytest.mark.db
EVERY_DAY = [{"weekday": d, "starts_at": "08:00", "ends_at": "18:00"} for d in range(7)]


def _service_id(client: TestClient, name: str = "Boiler service") -> str:
    service_id: str = next(
        s["id"] for s in client.get("/api/v1/services").json() if s["name"] == name
    )
    return service_id


def add_engineer(client: TestClient, name: str, hours: list[dict[str, Any]] = EVERY_DAY) -> str:
    response = client.post(
        "/api/v1/engineers",
        json={"name": name, "service_ids": [_service_id(client)], "hours": hours},
    )
    assert response.status_code == 201, response.text
    engineer_id: str = response.json()["id"]
    return engineer_id


def first_option(client: TestClient, tool_call_id: str = "avail") -> dict[str, str]:
    result = call_tool(
        client, "check_availability", {"service": "boiler service"}, tool_call_id=tool_call_id
    )
    option: dict[str, str] = result["options"][0]
    return option


def book(client: TestClient, start: str, tool_call_id: str, **extra: Any) -> dict[str, Any]:
    args = {
        "service": "boiler service",
        "start": start,
        "name": "Sam",
        "address_line1": "1 High Street",
        "postcode": "M1 1AE",
        **extra,
    }
    return call_tool(client, "book_appointment", args, tool_call_id=tool_call_id)


def q(owner_url: str, sql: str) -> list[Any]:
    return run_sql(owner_url, sql)


def test_no_qualified_engineer_means_no_times(owner: TestClient) -> None:  # noqa: F811
    start_call(owner)
    result = call_tool(owner, "check_availability", {"service": "boiler service"})
    assert result["options"] == []
    assert "callback" in result["note"]


def test_offers_real_times_and_books_one(owner: TestClient, owner_url: str) -> None:  # noqa: F811
    add_engineer(owner, "Alex")
    start_call(owner)
    result = call_tool(owner, "check_availability", {"service": "boiler service"})
    assert 1 <= len(result["options"]) <= 4
    option = result["options"][0]
    datetime.strptime(option["start"], "%Y-%m-%dT%H:%M")
    assert " at " in option["say"]

    booked = book(owner, option["start"], "book-1")
    assert booked["booked"] is True
    assert booked["when"] == option["say"]
    assert booked["address"] == "1 High Street, M1 1AE"
    assert q(owner_url, "SELECT status, source, postcode FROM bookings") == [
        ("confirmed", "voice", "M1 1AE")
    ]
    assert q(owner_url, "SELECT status FROM leads") == [("booked",)]
    assert q(owner_url, "SELECT kind, priority FROM outbox_events WHERE kind LIKE 'booking%'") == [
        ("booking.created", 5)
    ]
    # Replaying the same tool call never books twice.
    assert book(owner, option["start"], "book-1") == booked
    assert q(owner_url, "SELECT count(*) FROM bookings") == [(1,)]


def test_taken_slot_offers_alternatives(owner: TestClient, owner_url: str) -> None:  # noqa: F811
    add_engineer(owner, "Alex")
    start_call(owner)
    option = first_option(owner)
    assert book(owner, option["start"], "book-1")["booked"] is True
    second = book(owner, option["start"], "book-2", phone="07911 123456")
    assert second["booked"] is False
    assert second["options"] and option["start"] not in [o["start"] for o in second["options"]]
    assert q(owner_url, "SELECT count(*) FROM bookings") == [(1,)]


def test_two_engineers_can_take_the_same_slot(owner: TestClient, owner_url: str) -> None:  # noqa: F811
    add_engineer(owner, "Alex")
    add_engineer(owner, "Blake")
    start_call(owner)
    option = first_option(owner)
    assert book(owner, option["start"], "book-1")["booked"] is True
    assert book(owner, option["start"], "book-2", phone="07911 123456")["booked"] is True
    assert q(owner_url, "SELECT count(DISTINCT engineer_id) FROM bookings") == [(2,)]
    assert book(owner, option["start"], "book-3", phone="07911 123457")["booked"] is False


def test_postcode_outside_coverage_is_not_booked(owner: TestClient, owner_url: str) -> None:  # noqa: F811
    add_engineer(owner, "Alex")
    start_call(owner)
    option = first_option(owner)
    result = book(owner, option["start"], "book-1", postcode="SK5 6AA")
    assert result["booked"] is False and "cover" in result["note"]
    assert q(owner_url, "SELECT count(*) FROM bookings") == [(0,)]


def test_database_rejects_overlapping_bookings(owner: TestClient, owner_url: str) -> None:  # noqa: F811
    """The guarantee holds even if application code is wrong (decision D8)."""
    add_engineer(owner, "Alex")
    start_call(owner)
    assert book(owner, first_option(owner)["start"], "book-1")["booked"] is True
    copy = (
        "INSERT INTO bookings (id, tenant_id, engineer_id, service_id, contact_id, during,"
        " status) SELECT gen_random_uuid(), tenant_id, engineer_id, service_id, contact_id,"
        " tstzrange(lower(during) + interval '30 minutes', upper(during) + interval '30 minutes'),"
        " :status FROM bookings LIMIT 1"
    )
    with pytest.raises(DBAPIError, match="ex_bookings_no_overlap"):
        run_sql(owner_url, copy, params={"status": "confirmed"})
    run_sql(owner_url, copy, params={"status": "cancelled"})  # cancelled ones don't block
    assert q(owner_url, "SELECT count(*) FROM bookings") == [(2,)]


def test_booked_call_outcome_and_owner_email(
    owner: TestClient,  # noqa: F811
    owner_url: str,
    db_settings: Settings,
) -> None:
    add_engineer(owner, "Alex")
    start_call(owner)
    option = first_option(owner)
    book(owner, option["start"], "book-1", notes="Dog in the garden")
    end_of_call(owner, [{"role": "user", "message": "Book me in please"}])
    assert q(owner_url, "SELECT outcome FROM calls") == [("booking_confirmed",)]

    sender = FakeSender()

    async def work() -> None:
        db = Database(db_settings)
        try:
            await run_once(db, sender, 8)
        finally:
            await db.dispose()

    asyncio.run(work())
    subjects = [m.subject for m, _ in sender.sent]
    assert subjects[0] == f"New booking: Boiler service, {option['say']} - Sam"
    assert "Engineer: Alex" in sender.sent[0][0].text
    assert "Notes:    Dog in the garden" in sender.sent[0][0].text
    assert subjects[1].startswith("Booking made: Sam")


def test_bookings_api(owner: TestClient, owner_url: str) -> None:  # noqa: F811
    alex = add_engineer(owner, "Alex")
    service_id = _service_id(owner)
    slots = owner.post("/api/v1/bookings/check", json={"service_id": service_id}).json()
    assert slots and slots[0]["free_engineers"] == 1

    created = owner.post(
        "/api/v1/bookings",
        json={
            "service_id": service_id,
            "starts_at": slots[0]["starts_at"],
            "name": "Walk-in",
            "phone": "07911 123456",
            "address_line1": "2 Low Road",
            "postcode": "M2 2AB",
        },
    )
    assert created.status_code == 201, created.text
    booking = created.json()
    assert booking["engineer_name"] == "Alex" and booking["source"] == "dashboard"

    again = owner.post(
        "/api/v1/bookings",
        json={
            "service_id": service_id,
            "starts_at": slots[0]["starts_at"],
            "name": "Second",
            "address_line1": "3 Low Road",
            "postcode": "M2 2AB",
        },
    )
    assert again.status_code == 409

    [listed] = owner.get("/api/v1/bookings").json()
    assert listed["id"] == booking["id"]

    # Moving onto another of Alex's bookings is refused by the database guard.
    other = owner.post(
        "/api/v1/bookings",
        json={
            "service_id": service_id,
            "starts_at": slots[4]["starts_at"],
            "name": "Third",
            "address_line1": "4 Low Road",
            "postcode": "M2 2AB",
        },
    ).json()
    clash = owner.patch(f"/api/v1/bookings/{other['id']}", json={"starts_at": booking["starts_at"]})
    assert clash.status_code == 409

    cancelled = owner.patch(f"/api/v1/bookings/{booking['id']}", json={"status": "cancelled"})
    assert cancelled.json()["status"] == "cancelled"
    assert len(owner.get("/api/v1/bookings").json()) == 1
    assert len(owner.get("/api/v1/bookings?include_cancelled=true").json()) == 2
    moved = owner.patch(f"/api/v1/bookings/{other['id']}", json={"starts_at": booking["starts_at"]})
    assert moved.status_code == 200  # the slot is free again
    assert moved.json()["engineer_id"] == alex


def test_other_tenants_bookings_are_invisible(
    owner: TestClient,  # noqa: F811
    voice_db_settings: Settings,  # noqa: F811
) -> None:
    add_engineer(owner, "Alex")
    start_call(owner)
    book(owner, first_option(owner)["start"], "book-1")
    booking_id = owner.get("/api/v1/bookings").json()[0]["id"]
    with TestClient(create_app(voice_db_settings)) as other:
        signup(other, email="owner@london-boiler.example.com", company="London Boiler Care")
        assert other.get("/api/v1/bookings").json() == []
        response = other.patch(f"/api/v1/bookings/{booking_id}", json={"status": "cancelled"})
        assert response.status_code == 404
