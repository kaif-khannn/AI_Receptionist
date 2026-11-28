"""Phase 3a: Vapi webhook auth, called-number → tenant resolution, kill switch, call log."""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Environment, Settings
from app.main import create_app
from app.models.business import EmergencyPolicy
from app.routers.voice import NOT_IN_SERVICE, PUTTING_THROUGH, UNAVAILABLE
from app.voice import config as voice_config
from app.voice.assistant import describe_hours
from app.voice.config import OpeningSlot, VoiceConfig, VoiceConfigCache
from app.voice.vapi import VapiEnvelope, called_number, caller_number
from tests.conftest import run_sql, signup

SECRET = "vapi-test-secret-0123456789abcdef"
BASE_URL = "https://voice-test.example.com"
AUTH = {"Authorization": f"Bearer {SECRET}"}

ABC_NUMBER = "+442079460958"  # Ofcom drama range
LONDON_NUMBER = "+442079460959"
FALLBACK = "+447911123456"
CALLER = "+447400123456"


def assistant_request(
    called: str | None = ABC_NUMBER, call_id: str = "call-1", caller: str | None = CALLER
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "type": "assistant-request",
        "call": {"id": call_id, "type": "inboundPhoneCall"},
        "timestamp": 1764000000000,
    }
    if called is not None:
        message["phoneNumber"] = {"id": "pn-1", "number": called}
    if caller is not None:
        message["customer"] = {"number": caller}
    return {"message": message}


# ---- without a database ----------------------------------------------------------------


@pytest.fixture
def voice_settings() -> Settings:
    return Settings(
        environment=Environment.TEST,
        vapi_webhook_secret=SecretStr(SECRET),
        public_base_url=BASE_URL,
        _env_file=None,
    )


@pytest.fixture
def voice_client(voice_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(voice_settings)) as client:
        yield client


def test_voice_routes_are_off_until_secret_configured(client: TestClient) -> None:
    response = client.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "voice_unavailable"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-secret"},
        {"Authorization": SECRET},  # missing "Bearer "
        {"X-Vapi-Secret": "wrong-secret"},
        {"Authorization": f"Bearer {SECRET}x"},
    ],
)
def test_rejects_bad_credentials(voice_client: TestClient, headers: dict[str, str]) -> None:
    response = voice_client.post("/api/v1/voice/inbound", json=assistant_request(), headers=headers)
    assert response.status_code == 401


def test_rejects_unauthenticated_garbage_before_parsing(voice_client: TestClient) -> None:
    response = voice_client.post("/api/v1/voice/inbound", content=b"not json")
    assert response.status_code == 401


@pytest.mark.parametrize(
    "headers", [AUTH, {"authorization": f"bearer {SECRET}"}, {"X-Vapi-Secret": SECRET}]
)
def test_accepts_bearer_and_legacy_secret(
    voice_client: TestClient, headers: dict[str, str]
) -> None:
    # Auth passes; with no database configured the next step answers 503.
    response = voice_client.post("/api/v1/voice/inbound", json=assistant_request(), headers=headers)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"


def test_requires_public_base_url() -> None:
    settings = Settings(
        environment=Environment.TEST, vapi_webhook_secret=SecretStr(SECRET), _env_file=None
    )
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
    assert response.status_code == 503


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ({"phoneNumber": {"number": "+442079460958"}}, "+442079460958"),
        ({"phoneNumber": {"number": "020 7946 0958"}}, "+442079460958"),
        ({"call": {"id": "c", "phoneNumber": {"twilioPhoneNumber": "+442079460958"}}}, ABC_NUMBER),
        ({"phoneNumber": {"number": "not a number"}}, None),
        ({}, None),
    ],
)
def test_called_number_parsing(message: dict[str, Any], expected: str | None) -> None:
    envelope = VapiEnvelope.model_validate({"message": {"type": "assistant-request", **message}})
    assert called_number(envelope.message) == expected


@pytest.mark.parametrize(
    ("customer", "expected"),
    [({"number": "07400 123456"}, CALLER), ({"number": "anonymous"}, None), (None, None)],
)
def test_caller_number_parsing(customer: dict[str, str] | None, expected: str | None) -> None:
    message: dict[str, Any] = {"type": "assistant-request"}
    if customer is not None:
        message["customer"] = customer
    assert caller_number(VapiEnvelope.model_validate({"message": message}).message) == expected


def test_describe_hours() -> None:
    hours = (
        OpeningSlot(0, time(8), time(12)),
        OpeningSlot(0, time(13), time(17, 30)),
        OpeningSlot(5, time(9), time(13)),
    )
    text = describe_hours(hours)
    assert "Monday: 08:00-12:00, 13:00-17:30" in text
    assert "Saturday: 09:00-13:00" in text
    assert "Sunday: closed" in text
    assert "not been set" in describe_hours(())


def _config(tenant_id: uuid.UUID) -> VoiceConfig:
    return VoiceConfig(
        tenant_id=tenant_id,
        phone_number_id=uuid.uuid4(),
        ai_enabled=True,
        active=True,
        company_name="ABC Heating",
        timezone="Europe/London",
        fallback_number_e164=None,
        transfer_number_e164=None,
        emergency_policy=EmergencyPolicy.CALLBACK,
        gas_safe_verified=False,
        hours=(),
    )


def test_cache_serves_from_memory_until_invalidated_or_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asyncio.run(_cache_scenario(monkeypatch))


async def _cache_scenario(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant = uuid.uuid4()
    loads: list[str] = []

    async def fake_load(_db: object, number: str) -> VoiceConfig | None:
        loads.append(number)
        return _config(tenant) if number == ABC_NUMBER else None

    monkeypatch.setattr(voice_config, "load_voice_config", fake_load)
    now = [1000.0]
    cache = VoiceConfigCache(ttl_s=60)
    cache._now = lambda: now[0]
    db: Any = object()

    assert (await cache.get(db, ABC_NUMBER)) is not None
    assert (await cache.get(db, ABC_NUMBER)) is not None
    assert (await cache.get(db, LONDON_NUMBER)) is None
    assert (await cache.get(db, LONDON_NUMBER)) is None  # unknown numbers cached too
    assert loads == [ABC_NUMBER, LONDON_NUMBER]

    cache.invalidate_tenant(tenant)
    await cache.get(db, ABC_NUMBER)
    assert loads == [ABC_NUMBER, LONDON_NUMBER, ABC_NUMBER]

    now[0] += 61
    await cache.get(db, ABC_NUMBER)
    assert loads.count(ABC_NUMBER) == 3


# ---- with the database -----------------------------------------------------------------


@pytest.fixture
def db_voice_settings(db_settings: Settings) -> Settings:
    return db_settings.model_copy(
        update={"vapi_webhook_secret": SecretStr(SECRET), "public_base_url": BASE_URL}
    )


@pytest.fixture
def owner(db_voice_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(db_voice_settings)) as client:
        signup(client, email="owner@abc-heating.example.com", company="ABC Heating")
        yield client


def _tenant_id(client: TestClient) -> str:
    tid: str = client.get("/api/v1/me").json()["tenant"]["id"]
    return tid


def add_number(owner_url: str, tenant_id: str, number: str, status: str = "active") -> None:
    run_sql(
        owner_url,
        "INSERT INTO phone_numbers (id, tenant_id, provider, number_e164, status)"
        " VALUES (gen_random_uuid(), :t, 'vapi', :n, :s)",
        params={"t": tenant_id, "n": number, "s": status},
    )


def calls(owner_url: str) -> list[Any]:
    return run_sql(
        owner_url,
        "SELECT tenant_id::text, provider_call_id, caller_e164, routing, phone_number_id"
        " FROM calls ORDER BY created_at",
    )


@pytest.mark.db
def test_ai_call_gets_tenant_assistant_and_is_logged(owner: TestClient, owner_url: str) -> None:
    tid = _tenant_id(owner)
    add_number(owner_url, tid, ABC_NUMBER)
    owner.put(
        "/api/v1/business/hours",
        json={"hours": [{"weekday": 0, "opens_at": "08:00", "closes_at": "17:00"}]},
    )

    response = owner.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)

    assert response.status_code == 200, response.text
    assistant = response.json()["assistant"]
    assert "ABC Heating" in assistant["firstMessage"]
    assert "AI assistant" in assistant["firstMessage"]
    prompt = assistant["model"]["messages"][0]["content"]
    assert "Monday: 08:00-17:00" in prompt
    assert "0800 111 999" in prompt
    assert "Do not claim the company is Gas Safe registered" in prompt
    assert assistant["server"]["url"] == f"{BASE_URL}/api/v1/voice/events"
    assert assistant["server"]["headers"] == AUTH
    [row] = calls(owner_url)
    assert row[0] == tid and row[1] == "call-1" and row[2] == CALLER and row[3] == "ai"
    assert row[4] is not None


@pytest.mark.db
def test_repeated_call_id_is_logged_once(owner: TestClient, owner_url: str) -> None:
    add_number(owner_url, _tenant_id(owner), ABC_NUMBER)
    for _ in range(2):
        response = owner.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
        assert "assistant" in response.json()
    assert len(calls(owner_url)) == 1


@pytest.mark.db
@pytest.mark.parametrize("status", ["inactive", None])
def test_unknown_or_inactive_number_is_not_in_service(
    owner: TestClient, owner_url: str, status: str | None
) -> None:
    if status:
        add_number(owner_url, _tenant_id(owner), ABC_NUMBER, status=status)
    response = owner.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
    assert response.json() == {"error": NOT_IN_SERVICE}
    assert calls(owner_url) == []


@pytest.mark.db
def test_kill_switch_forwards_to_fallback_immediately(owner: TestClient, owner_url: str) -> None:
    add_number(owner_url, _tenant_id(owner), ABC_NUMBER)
    owner.patch("/api/v1/business", json={"fallback_number_e164": FALLBACK})
    # Warm the cache with the AI-enabled config first.
    assert (
        "assistant"
        in owner.post(
            "/api/v1/voice/inbound", json=assistant_request(call_id="c1"), headers=AUTH
        ).json()
    )

    assert owner.put("/api/v1/business/ai", json={"enabled": False}).status_code == 200
    response = owner.post(
        "/api/v1/voice/inbound", json=assistant_request(call_id="c2"), headers=AUTH
    )

    assert response.json() == {
        "destination": {"type": "number", "number": FALLBACK, "message": PUTTING_THROUGH}
    }
    assert [r[3] for r in calls(owner_url)] == ["ai", "fallback"]


@pytest.mark.db
def test_kill_switch_without_fallback_tells_caller(owner: TestClient, owner_url: str) -> None:
    add_number(owner_url, _tenant_id(owner), ABC_NUMBER)
    owner.put("/api/v1/business/ai", json={"enabled": False})
    response = owner.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
    assert response.json() == {"error": UNAVAILABLE}
    assert [r[3] for r in calls(owner_url)] == ["unavailable"]


@pytest.mark.db
def test_profile_edits_reach_the_next_call(owner: TestClient, owner_url: str) -> None:
    add_number(owner_url, _tenant_id(owner), ABC_NUMBER)
    owner.post("/api/v1/voice/inbound", json=assistant_request(call_id="c1"), headers=AUTH)
    owner.patch("/api/v1/business", json={"company_name": "ABC Heating & Plumbing"})
    response = owner.post(
        "/api/v1/voice/inbound", json=assistant_request(call_id="c2"), headers=AUTH
    )
    assert "ABC Heating & Plumbing" in response.json()["assistant"]["firstMessage"]


@pytest.mark.db
def test_each_number_routes_to_its_own_tenant(
    owner: TestClient, owner_url: str, db_voice_settings: Settings
) -> None:
    abc = _tenant_id(owner)
    add_number(owner_url, abc, ABC_NUMBER)
    with TestClient(create_app(db_voice_settings)) as other:
        signup(other, email="owner@london-boiler.example.com", company="London Boiler Care")
        london = _tenant_id(other)
    add_number(owner_url, london, LONDON_NUMBER)

    first = owner.post(
        "/api/v1/voice/inbound", json=assistant_request(ABC_NUMBER, "a"), headers=AUTH
    )
    second = owner.post(
        "/api/v1/voice/inbound", json=assistant_request(LONDON_NUMBER, "b"), headers=AUTH
    )

    assert "ABC Heating" in first.json()["assistant"]["firstMessage"]
    assert "London Boiler Care" in second.json()["assistant"]["firstMessage"]
    assert {(r[0], r[1]) for r in calls(owner_url)} == {(abc, "a"), (london, "b")}


@pytest.mark.db
def test_number_lookup_exposes_only_ids_and_skips_inactive(
    owner: TestClient, owner_url: str, app_url: str
) -> None:
    tid = _tenant_id(owner)
    add_number(owner_url, tid, ABC_NUMBER)
    add_number(owner_url, tid, LONDON_NUMBER, status="inactive")
    # The app role, with no tenant context, can't read phone_numbers directly...
    assert run_sql(app_url, "SELECT count(*) FROM phone_numbers") == [(0,)]
    # ...only resolve an active number to IDs.
    [row] = run_sql(app_url, f"SELECT * FROM voice_resolve_number('{ABC_NUMBER}')")
    assert str(row[0]) == tid and len(row) == 2
    assert run_sql(app_url, f"SELECT * FROM voice_resolve_number('{LONDON_NUMBER}')") == []


@pytest.mark.db
def test_every_tenant_table_has_row_level_security(owner_url: str) -> None:
    """Guard for future migrations: a table with tenant_id must have RLS enabled."""
    unprotected = run_sql(
        owner_url,
        "SELECT c.relname FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'"
        " JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id'"
        " WHERE c.relkind = 'r' AND NOT c.relrowsecurity",
    )
    assert unprotected == []
