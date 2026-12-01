"""Phase 3b: voice tools called by Vapi during a call."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.main import create_app
from app.voice.dispatch import FALLBACK, NOT_AVAILABLE
from app.voice.tools import REGISTRY
from app.voice.tools.base import format_pence
from app.voice.tools.capture import NEED_NUMBER
from tests.conftest import run_sql, signup
from tests.test_voice_inbound import (
    ABC_NUMBER,
    AUTH,
    BASE_URL,
    CALLER,
    LONDON_NUMBER,
    SECRET,
    add_number,
    assistant_request,
)

# ---- without a database ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("pence", "text"), [(12500, "£125"), (12550, "£125.50"), (185000, "£1,850"), (0, "£0")]
)
def test_format_pence(pence: int, text: str) -> None:
    assert format_pence(pence) == text


def test_enum_arguments_are_inlined() -> None:
    props = REGISTRY["create_lead"].schema()["properties"]
    assert props["urgency"]["enum"] == ["routine", "soon", "urgent", "emergency"]
    assert props["phone"]["type"] == "string"
    assert REGISTRY["escalate_emergency"].schema()["required"] == ["kind", "details"]


def test_service_word_scoring() -> None:
    from app.models import Service
    from app.voice.tools.base import _score, _words

    install = Service(name="New boiler installation", description="New combi or system boiler")
    service = Service(name="Boiler service", description="Annual gas boiler service")
    words = _words("How much is a new combi boiler?")
    assert words == {"new", "combi", "boiler", "is", "a"}
    assert _score(words, install) > _score(words, service)
    assert _words("Boilers") == {"boiler"}


def test_empty_contact_details_are_stored_as_missing() -> None:
    from app.voice.tools.capture import LeadArgs

    args = LeadArgs.model_validate({"name": "  ", "phone": "", "postcode": "", "summary": "abc"})
    assert (args.name, args.phone, args.postcode) == (None, None, None)


def test_tool_schemas_are_clean_for_the_model() -> None:
    assert set(REGISTRY) == {
        "get_business_info",
        "search_services",
        "get_service_price",
        "compare_packages",
        "check_service_area",
        "create_lead",
        "request_callback",
        "escalate_emergency",
        "check_availability",
        "book_appointment",
        "answer_question",
    }
    for tool in REGISTRY.values():
        schema = json.dumps(tool.schema())
        assert '"title"' not in schema
        # Vapi rejects $defs/$ref; nullable unions are flattened.
        assert "$defs" not in schema and "$ref" not in schema and "anyOf" not in schema
        # Nothing lets the model choose a tenant or an internal ID.
        assert "tenant" not in schema and '"id"' not in schema
    assert {t.name for t in REGISTRY.values() if t.writes} == {
        "create_lead",
        "request_callback",
        "escalate_emergency",
        "book_appointment",
        "answer_question",
    }


# ---- with the database -----------------------------------------------------------------


class FakePostcodes:
    def __init__(self) -> None:
        self.answer: bool | None = True

    async def __call__(self, postcode: str) -> bool | None:
        return self.answer


@pytest.fixture
def postcodes() -> FakePostcodes:
    return FakePostcodes()


@pytest.fixture
def voice_db_settings(db_settings: Settings) -> Settings:
    return db_settings.model_copy(
        update={"vapi_webhook_secret": SecretStr(SECRET), "public_base_url": BASE_URL}
    )


@pytest.fixture
def owner(
    voice_db_settings: Settings, owner_url: str, postcodes: FakePostcodes
) -> Iterator[TestClient]:
    with TestClient(create_app(voice_db_settings)) as client:
        client.app.state.validate_postcode = postcodes  # type: ignore[attr-defined]
        signup(client, email="owner@abc-heating.example.com", company="ABC Heating")
        tid = client.get("/api/v1/me").json()["tenant"]["id"]
        add_number(owner_url, tid, ABC_NUMBER)
        _catalogue(client)
        yield client


def _catalogue(client: TestClient) -> None:
    def post(path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = client.post(path, json=body)
        assert response.status_code == 201, response.text
        result: dict[str, Any] = response.json()
        return result

    service = post(
        "/api/v1/services",
        {"name": "Boiler service", "category": "boiler_servicing", "description": "Annual"},
    )
    post(
        "/api/v1/packages",
        {
            "service_id": service["id"],
            "name": "Standard",
            "price_type": "fixed",
            "price_minor": 8500,
            "features": [
                {"feature": "Safety check", "included": True},
                {"feature": "Parts", "included": False, "conditions": "quoted separately"},
            ],
        },
    )
    install = post(
        "/api/v1/services",
        {"name": "Boiler installation", "category": "boiler_installation"},
    )
    post(
        "/api/v1/packages",
        {
            "service_id": install["id"],
            "name": "Essential",
            "price_type": "from",
            "price_minor": 185000,
            "features": [],
        },
    )
    post(
        "/api/v1/packages",
        {"service_id": install["id"], "name": "Premium", "price_type": "quote", "features": []},
    )
    assert client.put("/api/v1/service-areas", json={"prefixes": ["M", "SK4"]}).status_code == 200


def start_call(client: TestClient, call_id: str = "call-1", **kwargs: Any) -> None:
    response = client.post(
        "/api/v1/voice/inbound", json=assistant_request(call_id=call_id, **kwargs), headers=AUTH
    )
    assert "assistant" in response.json(), response.text


def tool_calls_body(
    calls: list[tuple[str, str, Any]],
    call_id: str = "call-1",
    called: str | None = None,
    caller: str | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "type": "tool-calls",
        "call": {"id": call_id},
        "toolCallList": [
            {"id": tc_id, "type": "function", "function": {"name": name, "arguments": args}}
            for tc_id, name, args in calls
        ],
    }
    if called:
        message["phoneNumber"] = {"number": called}
    if caller:
        message["customer"] = {"number": caller}
    return {"message": message}


def call_tool(
    client: TestClient,
    name: str,
    args: Any = None,
    *,
    tool_call_id: str = "tc-1",
    call_id: str = "call-1",
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/voice/tool-calls",
        json=tool_calls_body([(tool_call_id, name, args or {})], call_id=call_id),
        headers=AUTH,
    )
    assert response.status_code == 200, response.text
    [entry] = response.json()["results"]
    assert entry["toolCallId"] == tool_call_id
    result: dict[str, Any] = json.loads(entry["result"])
    return result


def rows(owner_url: str, sql: str) -> list[Any]:
    return run_sql(owner_url, sql)


@pytest.mark.db
def test_tool_calls_require_credentials(owner: TestClient) -> None:
    response = owner.post("/api/v1/voice/tool-calls", json=tool_calls_body([]))
    assert response.status_code == 401


@pytest.mark.db
def test_assistant_offers_tools_and_transfer(owner: TestClient) -> None:
    owner.patch("/api/v1/business", json={"transfer_number_e164": "07911 123456"})
    response = owner.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
    tools = response.json()["assistant"]["model"]["tools"]
    names = {t["function"]["name"] for t in tools if t["type"] == "function"}
    assert names == set(REGISTRY)
    for t in tools:
        if t["type"] == "function":
            assert t["server"] == {"url": f"{BASE_URL}/api/v1/voice/tool-calls", "headers": AUTH}
    [transfer] = [t for t in tools if t["type"] == "transferCall"]
    assert transfer["destinations"][0]["number"] == "+447911123456"


@pytest.mark.db
def test_no_transfer_tool_without_transfer_number(owner: TestClient) -> None:
    response = owner.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
    tools = response.json()["assistant"]["model"]["tools"]
    assert all(t["type"] == "function" for t in tools)


@pytest.mark.db
def test_business_info(owner: TestClient) -> None:
    start_call(owner)
    info = call_tool(owner, "get_business_info")
    assert info["company_name"] == "ABC Heating"
    assert info["gas_safe_registered"] is False
    assert "not been set" in info["opening_hours"]


@pytest.mark.db
def test_search_services(owner: TestClient) -> None:
    start_call(owner)
    found = call_tool(owner, "search_services", {"query": "service"})
    assert [m["name"] for m in found["matches"]] == ["Boiler service"]
    everything = call_tool(owner, "search_services", {}, tool_call_id="tc-2")
    assert len(everything["matches"]) == 2
    missing = call_tool(owner, "search_services", {"query": "air con"}, tool_call_id="tc-3")
    assert missing["matches"] == []
    assert missing["available_services"] == ["Boiler installation", "Boiler service"]


@pytest.mark.db
def test_prices_come_only_from_the_catalogue(owner: TestClient) -> None:
    start_call(owner)
    service = call_tool(owner, "get_service_price", {"service": "boiler service"})
    assert service["prices"] == [{"package": "Standard", "price": "£85"}]
    install = call_tool(owner, "get_service_price", {"service": "installation"}, tool_call_id="b")
    assert install["prices"] == [
        {"package": "Essential", "price": "from £1,850"},
        {
            "package": "Premium",
            "price": "priced after a survey, so no figure can be given on the phone",
        },
    ]
    unknown = call_tool(owner, "get_service_price", {"service": "solar panels"}, tool_call_id="c")
    assert unknown["found"] is False and "prices" not in unknown
    vague = call_tool(owner, "get_service_price", {"service": "boiler"}, tool_call_id="d")
    assert vague["ask_which"] == ["Boiler installation", "Boiler service"]


@pytest.mark.db
def test_service_search_ranks_by_matching_words(owner: TestClient) -> None:
    """From the first live call: 'new combi boiler' must find the installation service,
    whose description mentions combi boilers, not every service with 'boiler'."""
    owner.patch(
        f"/api/v1/services/{_service_id(owner, 'Boiler installation')}",
        json={"description": "Supply and fit of a new combi or system boiler."},
    )
    start_call(owner)
    result = call_tool(owner, "get_service_price", {"service": "new combi boiler"})
    assert result["service"] == "Boiler installation"
    assert result["prices"][0]["price"] == "from £1,850"
    # A plain search lists every relevant service (best first); plurals match too.
    boilers = call_tool(owner, "search_services", {"query": "boilers"}, tool_call_id="b")
    assert [m["name"] for m in boilers["matches"]] == ["Boiler installation", "Boiler service"]


def _service_id(client: TestClient, name: str) -> str:
    service_id: str = next(
        s["id"] for s in client.get("/api/v1/services").json() if s["name"] == name
    )
    return service_id


@pytest.mark.db
def test_compare_packages(owner: TestClient) -> None:
    start_call(owner)
    result = call_tool(owner, "compare_packages", {"service": "Boiler service"})
    [package] = result["packages"]
    assert package["includes"] == ["Safety check"]
    assert package["excludes"] == ["Parts (quoted separately)"]


@pytest.mark.db
def test_service_area(owner: TestClient, postcodes: FakePostcodes) -> None:
    start_call(owner)
    assert call_tool(owner, "check_service_area", {"postcode": "m1 1ae"}) == {
        "valid": True,
        "postcode": "M1 1AE",
        "covered": True,
        "verified": True,
    }
    outside = call_tool(owner, "check_service_area", {"postcode": "SK5 6AA"}, tool_call_id="b")
    assert outside["covered"] is False
    bad = call_tool(owner, "check_service_area", {"postcode": "hello"}, tool_call_id="c")
    assert bad["valid"] is False

    postcodes.answer = False
    fake = call_tool(owner, "check_service_area", {"postcode": "M1 9ZZ"}, tool_call_id="d")
    assert fake["valid"] is False and "covered" not in fake

    postcodes.answer = None  # lookup service down: fall back to format + coverage
    offline = call_tool(owner, "check_service_area", {"postcode": "M1 1AE"}, tool_call_id="e")
    assert offline["covered"] is True and offline["verified"] is False


@pytest.mark.db
def test_create_lead_uses_caller_id_and_updates_one_lead_per_call(
    owner: TestClient, owner_url: str
) -> None:
    start_call(owner)
    first = call_tool(
        owner,
        "create_lead",
        {"name": "Sam", "service": "boiler service", "summary": "Annual service"},
    )
    assert first == {
        "saved": True,
        "contact_number": "07400 123456",
        "note": "Tell them the team will be in touch. Don't promise a time or price.",
    }
    call_tool(
        owner,
        "create_lead",
        {"summary": "Annual service, has a dog", "postcode": "M1 1AE", "urgency": "soon"},
        tool_call_id="tc-2",
    )

    [lead] = rows(
        owner_url,
        "SELECT l.summary, l.postcode, l.urgency, l.status, s.name, c.name, c.phone_e164"
        " FROM leads l JOIN contacts c ON c.id = l.contact_id"
        " LEFT JOIN services s ON s.id = l.service_id",
    )
    assert tuple(lead) == (
        "Annual service, has a dog",
        "M1 1AE",
        "soon",
        "new",
        "Boiler service",
        "Sam",  # kept from the first call
        CALLER,
    )
    assert rows(owner_url, "SELECT count(*) FROM outbox_events WHERE kind = 'lead.saved'") == [(2,)]


@pytest.mark.db
def test_replayed_tool_call_returns_stored_result_without_duplicates(
    owner: TestClient, owner_url: str
) -> None:
    start_call(owner)
    args = {"reason": "Wants a quote", "preferred_time": "Tuesday morning"}
    first = call_tool(owner, "request_callback", args)
    again = call_tool(owner, "request_callback", args)
    assert first == again
    assert rows(owner_url, "SELECT count(*) FROM callbacks") == [(1,)]
    assert rows(owner_url, "SELECT count(*) FROM outbox_events") == [(1,)]
    assert rows(owner_url, "SELECT status FROM leads") == [("callback_required",)]


@pytest.mark.db
def test_lead_needs_a_number_when_caller_id_is_withheld(owner: TestClient, owner_url: str) -> None:
    start_call(owner, caller=None)
    assert call_tool(owner, "create_lead", {"summary": "New boiler"}) == NEED_NUMBER
    saved = call_tool(
        owner, "create_lead", {"summary": "New boiler", "phone": "07911 123456"}, tool_call_id="b"
    )
    assert saved["contact_number"] == "07911 123456"
    assert rows(owner_url, "SELECT count(*) FROM leads") == [(1,)]


@pytest.mark.db
@pytest.mark.parametrize(("policy", "transfers"), [("callback", False), ("transfer", True)])
def test_emergency_escalation(
    owner: TestClient, owner_url: str, policy: str, transfers: bool
) -> None:
    owner.patch(
        "/api/v1/business",
        json={"emergency_policy": policy, "transfer_number_e164": "07911 123456"},
    )
    start_call(owner)
    result = call_tool(
        owner, "escalate_emergency", {"kind": "gas_smell", "details": "Smells gas in kitchen"}
    )
    assert result["logged"] is True
    assert "0800 111 999" in result["say_first"]
    assert ("transfer" in result["next_step"]) is transfers
    assert rows(owner_url, "SELECT priority, due_at IS NOT NULL FROM callbacks") == [
        ("urgent", True)
    ]
    assert rows(owner_url, "SELECT urgency FROM leads") == [("emergency",)]
    assert rows(owner_url, "SELECT kind, priority FROM outbox_events") == [
        ("emergency.escalated", 10)
    ]


@pytest.mark.db
def test_emergency_never_downgraded_by_a_later_lead(owner: TestClient, owner_url: str) -> None:
    start_call(owner)
    call_tool(owner, "escalate_emergency", {"kind": "carbon_monoxide", "details": "CO alarm"})
    call_tool(owner, "create_lead", {"summary": "Also wants a service"}, tool_call_id="tc-2")
    assert rows(owner_url, "SELECT urgency FROM leads") == [("emergency",)]


@pytest.mark.db
def test_invalid_arguments_name_fields_but_never_echo_values(owner: TestClient) -> None:
    start_call(owner)
    result = call_tool(owner, "create_lead", {"summary": "x", "phone": "12345-secret"})
    assert result["ok"] is False
    assert result["invalid_fields"] == ["phone", "summary"]
    assert "12345-secret" not in json.dumps(result)


@pytest.mark.db
def test_arguments_as_json_string_and_unknown_tool(owner: TestClient) -> None:
    start_call(owner)
    result = call_tool(owner, "search_services", json.dumps({"query": "service"}))
    assert result["matches"][0]["name"] == "Boiler service"
    assert "no tool called" in call_tool(owner, "make_coffee", tool_call_id="b")["note"]


@pytest.mark.db
def test_unknown_call_gets_no_tools(owner: TestClient) -> None:
    assert call_tool(owner, "get_business_info", call_id="never-started") == NOT_AVAILABLE


@pytest.mark.db
def test_tool_call_before_call_row_exists_creates_it(owner: TestClient, owner_url: str) -> None:
    response = owner.post(
        "/api/v1/voice/tool-calls",
        json=tool_calls_body(
            [("tc-1", "get_business_info", {})], call_id="early", called=ABC_NUMBER, caller=CALLER
        ),
        headers=AUTH,
    )
    result = json.loads(response.json()["results"][0]["result"])
    assert result["company_name"] == "ABC Heating"
    assert rows(owner_url, "SELECT provider_call_id, caller_e164 FROM calls") == [("early", CALLER)]


@pytest.mark.db
def test_tools_only_see_the_calls_own_tenant(
    owner: TestClient, owner_url: str, voice_db_settings: Settings
) -> None:
    with TestClient(create_app(voice_db_settings)) as other:
        signup(other, email="owner@london-boiler.example.com", company="London Boiler Care")
        london = other.get("/api/v1/me").json()["tenant"]["id"]
    add_number(owner_url, london, LONDON_NUMBER)
    start_call(owner, call_id="london-call", called=LONDON_NUMBER)

    info = call_tool(owner, "get_business_info", call_id="london-call")
    assert info["company_name"] == "London Boiler Care"
    price = call_tool(
        owner,
        "get_service_price",
        {"service": "boiler service"},
        call_id="london-call",
        tool_call_id="b",
    )
    assert price["found"] is False  # ABC Heating's catalogue is invisible
    call_tool(owner, "create_lead", {"summary": "Quote"}, call_id="london-call", tool_call_id="c")
    assert rows(owner_url, "SELECT tenant_id::text FROM leads") == [(london,)]


@pytest.mark.db
def test_tool_failure_returns_safe_fallback(
    owner: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    start_call(owner)

    async def boom(*_: Any) -> dict[str, Any]:
        raise RuntimeError("database fell over")

    tool = REGISTRY["get_business_info"]
    monkeypatch.setitem(
        REGISTRY,
        "get_business_info",
        type(tool)(tool.name, tool.description, tool.args, boom, tool.writes),
    )
    assert call_tool(owner, "get_business_info") == FALLBACK


@pytest.mark.db
def test_web_call_resolves_business_from_saved_assistant(owner: TestClient, owner_url: str) -> None:
    """Browser calls carry no phone number, only the saved assistant's ID."""
    run_sql(
        owner_url,
        "UPDATE phone_numbers SET vapi_assistant_id = 'asst-123' WHERE number_e164 = :n",
        params={"n": ABC_NUMBER},
    )

    def web_tool_call(assistant_id: str, call_id: str) -> dict[str, Any]:
        body = tool_calls_body([("tc-1", "get_business_info", {})], call_id=call_id)
        body["message"]["call"].update({"type": "webCall", "assistantId": assistant_id})
        response = owner.post("/api/v1/voice/tool-calls", json=body, headers=AUTH)
        result: dict[str, Any] = json.loads(response.json()["results"][0]["result"])
        return result

    assert web_tool_call("asst-123", "web-1")["company_name"] == "ABC Heating"
    assert rows(owner_url, "SELECT provider_call_id, caller_e164 FROM calls") == [("web-1", None)]
    assert web_tool_call("asst-unknown", "web-2") == NOT_AVAILABLE


@pytest.mark.db
def test_assistant_waits_for_tool_results(owner: TestClient) -> None:
    response = owner.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
    assistant = response.json()["assistant"]
    assert "until that tool's result has come back" in assistant["model"]["messages"][0]["content"]
    for tool in assistant["model"]["tools"]:
        if tool["type"] != "function":
            continue
        [message] = tool["messages"]
        if tool["function"]["name"] == "escalate_emergency":
            assert "0800 111 999" in message["content"]  # safety first, no "let me check"
        else:
            assert message == {"type": "request-start", "content": "Let me check that for you."}
    assert assistant["customerJoinTimeoutSeconds"] == 60
