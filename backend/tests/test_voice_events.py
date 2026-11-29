"""Phase 3c: call events, live safety injection, transcripts and end-of-call records."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.main import create_app
from app.models import Speaker
from app.voice import vapi
from app.voice.events import _transcript_lines
from tests.conftest import run_sql, signup
from tests.test_voice_inbound import ABC_NUMBER, AUTH, BASE_URL, SECRET, add_number
from tests.test_voice_tools import call_tool, start_call

CONTROL = "https://phone-call-websocket.aws-us-west-2-backend-production1.vapi.ai/abc/control"


def _message(**fields: Any) -> vapi.VapiMessage:
    return vapi.VapiMessage.model_validate({"type": "status-update", **fields})


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        (CONTROL, True),
        ("https://vapi.ai/x/control", True),
        ("http://phone-call-websocket.vapi.ai/x/control", False),
        ("https://evil.example.com/vapi.ai/control", False),
        ("https://vapi.ai.evil.example.com/control", False),
        ("https://169.254.169.254/latest", False),
    ],
)
def test_control_url_must_be_https_vapi(url: str, ok: bool) -> None:
    message = _message(call={"id": "c", "monitor": {"controlUrl": url}})
    assert (vapi.control_url(message) == url) is ok


def test_transcript_lines_keep_only_speech() -> None:
    raw = [
        {"role": "system", "message": "You are..."},
        {"role": "bot", "message": "Hello", "secondsFromStart": 0.5},
        {"role": "user", "message": "  I need a service ", "secondsFromStart": 2},
        {"role": "tool_calls", "message": "..."},
        {"role": "user", "message": ""},
        "garbage",
    ]
    assert _transcript_lines(raw) == [
        (Speaker.AGENT, "Hello", 500),
        (Speaker.CALLER, "I need a service", 2000),
    ]
    assert _transcript_lines(None) == []


# ---- with the database -----------------------------------------------------------------


class FakeControl:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.ok = True

    async def __call__(self, url: str, payload: dict[str, Any]) -> bool:
        self.sent.append((url, payload))
        return self.ok


@pytest.fixture
def control() -> FakeControl:
    return FakeControl()


@pytest.fixture
def owner(db_settings: Settings, owner_url: str, control: FakeControl) -> Iterator[TestClient]:
    settings = db_settings.model_copy(
        update={"vapi_webhook_secret": SecretStr(SECRET), "public_base_url": BASE_URL}
    )
    with TestClient(create_app(settings)) as client:
        client.app.state.call_control = control  # type: ignore[attr-defined]

        async def no_lookup(_: str) -> bool | None:
            return None

        client.app.state.validate_postcode = no_lookup  # type: ignore[attr-defined]
        signup(client, email="owner@abc-heating.example.com", company="ABC Heating")
        add_number(owner_url, client.get("/api/v1/me").json()["tenant"]["id"], ABC_NUMBER)
        start_call(client)
        yield client


def event(client: TestClient, message: dict[str, Any], call_id: str = "call-1") -> None:
    body = {"message": {"call": {"id": call_id}, **message}}
    response = client.post("/api/v1/voice/events", json=body, headers=AUTH)
    assert response.status_code == 200, response.text


def in_progress(client: TestClient) -> None:
    event(
        client,
        {
            "type": "status-update",
            "status": "in-progress",
            "call": {"id": "call-1", "monitor": {"controlUrl": CONTROL}},
        },
    )


def said(client: TestClient, text: str, role: str = "user", final: bool = True) -> None:
    event(
        client,
        {
            "type": 'transcript[transcriptType="final"]' if final else "transcript",
            "role": role,
            "transcriptType": "final" if final else "partial",
            "transcript": text,
        },
    )


def end_of_call(client: TestClient, messages: list[dict[str, Any]], **extra: Any) -> None:
    event(
        client,
        {
            "type": "end-of-call-report",
            "endedReason": "customer-ended-call",
            "startedAt": "2026-11-29T10:00:00Z",
            "endedAt": "2026-11-29T10:03:05Z",
            "cost": 0.1234,
            "artifact": {"messages": messages},
            "analysis": {"summary": "Caller asked about a service."},
            **extra,
        },
    )


def q(owner_url: str, sql: str) -> list[Any]:
    return run_sql(owner_url, sql)


@pytest.mark.db
def test_events_require_credentials(owner: TestClient) -> None:
    response = owner.post("/api/v1/voice/events", json={"message": {"type": "status-update"}})
    assert response.status_code == 401


@pytest.mark.db
def test_status_updates_store_control_url_and_transfer(owner: TestClient, owner_url: str) -> None:
    in_progress(owner)
    event(owner, {"type": "status-update", "status": "forwarding"})
    assert q(owner_url, "SELECT control_url, transferred FROM calls") == [(CONTROL, True)]


@pytest.mark.db
def test_gas_mention_forces_safety_script_once(
    owner: TestClient, owner_url: str, control: FakeControl
) -> None:
    in_progress(owner)
    said(owner, "I'd like a boiler service")
    said(owner, "I can smell gas", final=False)  # partial: ignored
    said(owner, "Smells of gas in here", role="assistant")  # agent speech: ignored
    assert control.sent == []

    said(owner, "Actually I can smell gas in the kitchen")
    said(owner, "Yes, a really strong gas smell")  # already triggered

    [(url, payload)] = control.sent
    assert url == CONTROL
    assert payload["type"] == "add-message"
    assert payload["triggerResponseEnabled"] is True
    content = payload["message"]["content"]
    assert "SAFETY OVERRIDE" in content and "0800 111 999" in content
    assert "escalate_emergency" in content
    assert q(owner_url, "SELECT safety_triggered_at IS NOT NULL FROM calls") == [(True,)]


@pytest.mark.db
def test_safety_falls_back_to_say_when_add_message_fails(
    owner: TestClient, control: FakeControl
) -> None:
    in_progress(owner)
    control.ok = False
    said(owner, "my carbon monoxide alarm is going off")
    assert [p["type"] for _, p in control.sent] == ["add-message", "say"]
    assert "fresh air" in control.sent[1][1]["content"]


@pytest.mark.db
def test_end_of_call_stores_transcript_summary_and_outcome(
    owner: TestClient, owner_url: str
) -> None:
    in_progress(owner)
    call_tool(owner, "create_lead", {"summary": "Annual service"})
    messages: list[dict[str, Any]] = [
        {"role": "bot", "message": "Hello, you're through to ABC Heating.", "secondsFromStart": 0},
        {"role": "user", "message": "I need a boiler service.", "secondsFromStart": 3.2},
        {"role": "tool_calls", "message": "create_lead"},
    ]
    end_of_call(owner, messages)
    end_of_call(owner, messages)  # duplicate report: ignored

    assert q(owner_url, "SELECT speaker, content, offset_ms FROM transcripts ORDER BY seq") == [
        ("agent", "Hello, you're through to ABC Heating.", 0),
        ("caller", "I need a boiler service.", 3200),
    ]
    [call] = q(
        owner_url,
        "SELECT ended_reason, duration_s, cost_usd::text, control_url, outcome FROM calls",
    )
    assert tuple(call) == ("customer-ended-call", 185, "0.1234", None, "lead_created")
    assert q(owner_url, "SELECT summary FROM call_summaries") == [
        ("Caller asked about a service.",)
    ]
    assert q(
        owner_url, "SELECT payload->>'outcome' FROM outbox_events WHERE kind='call.completed'"
    ) == [("lead_created",)]


@pytest.mark.db
def test_missed_emergency_is_escalated_after_the_call(owner: TestClient, owner_url: str) -> None:
    end_of_call(
        owner,
        [
            {"role": "user", "message": "There's a smell of gas near the boiler"},
            {"role": "bot", "message": "Can I take your name?"},
        ],
    )
    assert q(owner_url, "SELECT urgency FROM leads") == [("emergency",)]
    assert q(owner_url, "SELECT priority FROM callbacks") == [("urgent",)]
    assert q(owner_url, "SELECT outcome FROM calls") == [("emergency_escalated",)]
    kinds = q(owner_url, "SELECT kind FROM outbox_events ORDER BY priority DESC")
    assert [k[0] for k in kinds] == ["emergency.escalated", "call.completed"]


@pytest.mark.db
def test_live_escalation_is_not_duplicated_after_the_call(
    owner: TestClient, owner_url: str
) -> None:
    call_tool(owner, "escalate_emergency", {"kind": "gas_smell", "details": "gas smell"})
    end_of_call(owner, [{"role": "user", "message": "I can smell gas"}])
    assert q(owner_url, "SELECT count(*) FROM callbacks") == [(1,)]
    assert q(owner_url, "SELECT count(*) FROM outbox_events WHERE kind='emergency.escalated'") == [
        (1,)
    ]


@pytest.mark.db
@pytest.mark.parametrize(
    ("setup", "expected"),
    [
        ("callback", "callback_requested"),
        ("transfer", "transferred"),
        ("nothing", "information_only"),
    ],
)
def test_outcomes(owner: TestClient, owner_url: str, setup: str, expected: str) -> None:
    if setup == "callback":
        call_tool(owner, "request_callback", {"reason": "Wants a quote"})
    if setup == "transfer":
        event(owner, {"type": "status-update", "status": "forwarding"})
    end_of_call(owner, [{"role": "user", "message": "Thanks, bye"}])
    assert q(owner_url, "SELECT outcome FROM calls") == [(expected,)]


@pytest.mark.db
def test_events_for_unknown_calls_are_ignored(owner: TestClient, owner_url: str) -> None:
    event(owner, {"type": "end-of-call-report", "artifact": {}}, call_id="nobody")
    assert q(owner_url, "SELECT count(*) FROM call_summaries") == [(0,)]


class _NoDatabase:
    """Fails the test if an event handler touches the database."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"database used: {name}")


@pytest.mark.parametrize(
    "message",
    [
        {"type": 'transcript[transcriptType="final"]', "role": "user", "transcript": "Hi"},
        {"type": "transcript", "transcriptType": "partial", "role": "user", "transcript": "gas"},
        {"type": "status-update", "status": "ringing"},
        {"type": "speech-update"},
    ],
)
def test_routine_events_never_touch_the_database(message: dict[str, Any]) -> None:
    """Every transcript line and most status changes cost no database round trip."""
    import asyncio

    from app.voice.config import VoiceConfigCache
    from app.voice.events import handle_event

    async def no_control(_url: str, _payload: dict[str, Any]) -> bool:
        raise AssertionError("control used")

    parsed = vapi.VapiMessage.model_validate({"call": {"id": "c"}, **message})
    db: Any = _NoDatabase()
    asyncio.run(handle_event(db, VoiceConfigCache(60), parsed, no_control))
