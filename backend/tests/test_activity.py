"""Phase 4c: call history, leads and callbacks API for the dashboard."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.conftest import add_user, run_sql, signup
from tests.test_voice_events import (  # noqa: F401 (fixtures)
    control,
    end_of_call,
    owner,
)
from tests.test_voice_tools import call_tool

pytestmark = pytest.mark.db
PASSWORD = "correct horse battery"


def _call_with_lead_and_callback(client: TestClient) -> str:
    call_tool(client, "create_lead", {"name": "Sam", "summary": "Annual service"})
    call_tool(client, "request_callback", {"reason": "Wants a quote"}, tool_call_id="tc-2")
    end_of_call(
        client,
        [
            {"role": "bot", "message": "Hello.", "secondsFromStart": 0},
            {"role": "user", "message": "Call me back please.", "secondsFromStart": 2},
        ],
    )
    call_id: str = client.get("/api/v1/calls").json()[0]["id"]
    return call_id


def test_call_history_and_detail(owner: TestClient) -> None:  # noqa: F811
    call_id = _call_with_lead_and_callback(owner)

    [summary] = owner.get("/api/v1/calls").json()
    assert summary["contact_name"] == "Sam"
    assert summary["has_lead"] is True
    assert summary["outcome"] == "callback_requested"

    detail = owner.get(f"/api/v1/calls/{call_id}").json()
    assert [t["speaker"] for t in detail["transcript"]] == ["agent", "caller"]
    assert detail["lead"]["contact"]["phone_e164"] == "+447400123456"
    assert [c["reason"] for c in detail["callbacks"]] == ["Wants a quote"]
    assert "control_url" not in detail  # live-call capability never leaves the backend


def test_leads_list_update_and_create(owner: TestClient, owner_url: str) -> None:  # noqa: F811
    _call_with_lead_and_callback(owner)
    [lead] = owner.get("/api/v1/leads").json()
    assert lead["status"] == "callback_required"

    updated = owner.patch(f"/api/v1/leads/{lead['id']}", json={"status": "quoted"}).json()
    assert updated["status"] == "quoted"
    assert owner.get("/api/v1/leads?status=new").json() == []
    assert owner.patch(f"/api/v1/leads/{lead['id']}", json={"status": None}).status_code == 422

    created = owner.post(
        "/api/v1/leads",
        json={"name": "Sam Smith", "phone": "07400 123456", "summary": "Walk-in enquiry"},
    )
    assert created.status_code == 201, created.text
    # Same phone number: the existing contact is reused and its name updated.
    assert run_sql(owner_url, "SELECT count(*), max(name) FROM contacts") == [(1, "Sam Smith")]
    assert len(owner.get("/api/v1/leads").json()) == 2


def test_callbacks_urgent_first_and_completion(owner: TestClient) -> None:  # noqa: F811
    call_tool(owner, "request_callback", {"reason": "Quote please"})
    call_tool(
        owner,
        "escalate_emergency",
        {"kind": "carbon_monoxide", "details": "CO alarm"},
        tool_call_id="tc-2",
    )
    callbacks = owner.get("/api/v1/callbacks").json()
    assert [c["priority"] for c in callbacks] == ["urgent", "normal"]

    done = owner.patch(f"/api/v1/callbacks/{callbacks[0]['id']}", json={"status": "done"})
    assert done.json()["status"] == "done"
    assert len(owner.get("/api/v1/callbacks").json()) == 1
    assert len(owner.get("/api/v1/callbacks?status=done").json()) == 1
    assert owner.get("/api/v1/callbacks?status=whatever").status_code == 422


@pytest.fixture
def engineer(
    owner: TestClient,  # noqa: F811
    owner_url: str,
    db_settings: Settings,
) -> Iterator[TestClient]:
    tid = owner.get("/api/v1/me").json()["tenant"]["id"]
    add_user(owner_url, tid, "eng@abc-heating.example.com", "engineer", PASSWORD)
    with TestClient(create_app(db_settings)) as client:
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "eng@abc-heating.example.com", "password": PASSWORD},
        )
        assert login.status_code == 200
        yield client


def test_engineers_can_read_but_not_change(
    owner: TestClient,  # noqa: F811
    engineer: TestClient,
) -> None:
    _call_with_lead_and_callback(owner)
    [lead] = engineer.get("/api/v1/leads").json()
    [callback] = engineer.get("/api/v1/callbacks").json()
    assert engineer.patch(f"/api/v1/leads/{lead['id']}", json={"status": "lost"}).status_code == 403
    response = engineer.patch(f"/api/v1/callbacks/{callback['id']}", json={"status": "done"})
    assert response.status_code == 403
    assert engineer.post("/api/v1/leads", json={"name": "X", "summary": "abc"}).status_code == 403


def test_other_tenants_activity_is_invisible(
    owner: TestClient,  # noqa: F811
    db_settings: Settings,
) -> None:
    call_id = _call_with_lead_and_callback(owner)
    lead_id = owner.get("/api/v1/leads").json()[0]["id"]
    callback_id = owner.get("/api/v1/callbacks").json()[0]["id"]
    with TestClient(create_app(db_settings)) as other:
        signup(other, email="owner@london-boiler.example.com", company="London Boiler Care")
        assert other.get("/api/v1/calls").json() == []
        assert other.get("/api/v1/leads").json() == []
        assert other.get("/api/v1/callbacks").json() == []
        assert other.get(f"/api/v1/calls/{call_id}").status_code == 404
        responses: list[Any] = [
            other.patch(f"/api/v1/leads/{lead_id}", json={"status": "lost"}),
            other.patch(f"/api/v1/callbacks/{callback_id}", json={"status": "done"}),
        ]
        assert [r.status_code for r in responses] == [404, 404]
