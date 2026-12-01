"""Phase 6: knowledge base, approval flow, search quality, and the answer_question tool."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.knowledge.demo import DEMO_FAQS
from app.knowledge.search import expand, warnings_for
from tests.conftest import signup
from tests.test_voice_tools import (  # noqa: F401 (fixtures)
    call_tool,
    owner,
    postcodes,
    rows,
    start_call,
    voice_db_settings,
)

# ---- without a database ----------------------------------------------------------------


def test_trade_synonyms_widen_the_question() -> None:
    assert "combination" in expand("new combi boiler")
    assert "carbon monoxide" in expand("my CO alarm")
    assert "warranty" in expand("is it guaranteed?")
    # Whole words only: "co" inside "cold" is not carbon monoxide.
    assert expand("radiators are cold") == "radiators are cold"


@pytest.mark.parametrize(
    "content",
    ["It costs £85.", "about 85 pounds", "We charge GBP 90", "£ 1,850 fitted"],
)
def test_prices_in_answers_are_flagged(content: str) -> None:
    assert warnings_for(content)


def test_ordinary_answers_are_not_flagged() -> None:
    assert warnings_for("Give us 24 hours' notice. Warranty lasts 12 months.") == []


# ---- with the database -----------------------------------------------------------------


def _add(client: TestClient, approve: bool = True, **body: Any) -> dict[str, Any]:
    response = client.post("/api/v1/knowledge", json=body)
    assert response.status_code == 201, response.text
    entry: dict[str, Any] = response.json()
    if approve:
        response = client.post(f"/api/v1/knowledge/{entry['id']}/approve")
        assert response.status_code == 200, response.text
        entry = response.json()
    return entry


def _ask(client: TestClient, question: str, **extra: Any) -> dict[str, Any]:
    response = client.post("/api/v1/knowledge/test", json={"question": question, **extra})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


@pytest.fixture
def kb(db_client: TestClient) -> TestClient:
    signup(db_client)
    for faq in DEMO_FAQS:
        _add(db_client, **faq)
    return db_client


@pytest.mark.db
def test_drafts_are_never_used(db_client: TestClient) -> None:
    signup(db_client)
    draft = _add(
        db_client,
        approve=False,
        title="Do you work weekends?",
        content="Yes, on Saturdays.",
    )
    assert draft["status"] == "draft"
    assert _ask(db_client, "do you work at weekends")["hits"] == []
    preview = _ask(db_client, "do you work at weekends", include_drafts=True)
    assert preview["hits"][0]["status"] == "draft"
    assert preview["would_answer"] is False  # drafts are only shown, never answered from
    db_client.post(f"/api/v1/knowledge/{draft['id']}/approve")
    assert _ask(db_client, "do you work at weekends")["would_answer"] is True


@pytest.mark.db
def test_editing_a_live_answer_creates_a_draft_version(db_client: TestClient) -> None:
    signup(db_client)
    live = _add(db_client, title="Do you work weekends?", content="Yes, on Saturdays.")
    edit = db_client.patch(
        f"/api/v1/knowledge/{live['id']}", json={"content": "Yes, Saturdays and Sundays."}
    ).json()
    assert (edit["status"], edit["version"], edit["replaces_id"]) == ("draft", 2, live["id"])
    # A second edit updates the same pending draft.
    again = db_client.patch(
        f"/api/v1/knowledge/{live['id']}", json={"title": "Do you work at weekends?"}
    ).json()
    assert again["id"] == edit["id"]
    assert again["content"] == "Yes, Saturdays and Sundays."

    listed = {e["id"]: e for e in db_client.get("/api/v1/knowledge").json()}
    assert listed[live["id"]]["content"] == "Yes, on Saturdays."  # still the live answer
    assert listed[live["id"]]["pending_draft_id"] == edit["id"]
    # The Live tab lists approved entries only, and must still show the pending edit.
    [approved] = db_client.get("/api/v1/knowledge?status=approved").json()
    assert approved["pending_draft_id"] == edit["id"]

    db_client.post(f"/api/v1/knowledge/{edit['id']}/approve")
    listed = db_client.get("/api/v1/knowledge").json()
    assert [(e["version"], e["status"]) for e in listed] == [(2, "approved")]
    archived = db_client.get("/api/v1/knowledge?status=archived").json()
    assert [e["id"] for e in archived] == [live["id"]]

    assert (
        db_client.patch(f"/api/v1/knowledge/{live['id']}", json={"content": "x" * 5}).json()[
            "error"
        ]["code"]
        == "entry_archived"
    )
    assert db_client.post(f"/api/v1/knowledge/{edit['id']}/approve").status_code == 409


@pytest.mark.db
def test_archived_answers_are_not_used(kb: TestClient) -> None:
    [entry] = [e for e in kb.get("/api/v1/knowledge").json() if "brands" in e["title"]]
    assert _ask(kb, "do you work on Vaillant boilers")["hits"][0]["id"] == entry["id"]
    kb.post(f"/api/v1/knowledge/{entry['id']}/archive")
    assert entry["id"] not in [h["id"] for h in _ask(kb, "do you work on Vaillant boilers")["hits"]]


@pytest.mark.db
def test_price_warning_is_returned(db_client: TestClient) -> None:
    signup(db_client)
    entry = _add(db_client, approve=False, title="Call-out charge", content="It's £60.")
    assert entry["warnings"]


# Caller wording deliberately differs from the entry titles.
PARAPHRASES = [
    ("will someone need to be in the house", "Do I need to be home for the visit?"),
    ("is the work guaranteed", "What warranty do you give on repairs?"),
    ("can I pay by card", "How can I pay?"),
    ("I need to cancel my appointment next week", "Cancelling or changing an appointment"),
    ("do you fix Vaillant boilers", "Which boiler brands do you work on?"),
    ("my radiators are cold at the top", "Bleeding radiators and cold spots"),
    ("I'm a landlord and need a CP12", "Do you do landlord gas safety certificates?"),
    ("when will the engineer turn up", "What time will the engineer arrive?"),
    ("do you offer finance on a new boiler", "How can I pay?"),
]


@pytest.mark.db
def test_search_finds_the_right_answer(kb: TestClient) -> None:
    misses = []
    for question, title in PARAPHRASES:
        result = _ask(kb, question)
        top = result["hits"][0] if result["hits"] else None
        if not (top and top["title"] == title and result["would_answer"]):
            misses.append((question, result["hits"][:2]))
    assert not misses, misses


@pytest.mark.db
@pytest.mark.parametrize(
    "question",
    [
        "do you sell car insurance",
        "what's the weather like tomorrow",
        "can you fix my washing machine",
        "who won the football",
        "do you install solar panels",
        # Shares "boiler" with the brands answer, but nothing answers it: no guessing.
        "is my boiler covered if it breaks",
    ],
)
def test_unrelated_questions_get_no_answer(kb: TestClient, question: str) -> None:
    assert _ask(kb, question)["would_answer"] is False


@pytest.mark.db
def test_other_tenants_answers_are_invisible(kb: TestClient, db_settings: Any) -> None:
    from app.main import create_app

    with TestClient(create_app(db_settings)) as other:
        signup(other, email="owner@other.example.com", company="Other Heating")
        assert _ask(other, "do you fix Vaillant boilers")["hits"] == []
        assert other.get("/api/v1/knowledge").json() == []


@pytest.mark.db
def test_engineers_cannot_change_answers(kb: TestClient, owner_url: str) -> None:
    from tests.conftest import add_user

    tid = kb.get("/api/v1/me").json()["tenant"]["id"]
    add_user(owner_url, tid, "eng@abc-heating.example.com", "engineer", "engineer password 1")
    kb.post("/api/v1/auth/logout")
    kb.post(
        "/api/v1/auth/login",
        json={"email": "eng@abc-heating.example.com", "password": "engineer password 1"},
    )
    assert kb.get("/api/v1/knowledge").status_code == 200
    response = kb.post("/api/v1/knowledge", json={"title": "Hello there", "content": "Hi there"})
    assert response.status_code == 403


# ---- the voice tool --------------------------------------------------------------------


@pytest.mark.db
def test_answer_question_tool(owner: TestClient, owner_url: str) -> None:  # noqa: F811
    for faq in DEMO_FAQS:
        _add(owner, **faq)
    start_call(owner)

    found = call_tool(owner, "answer_question", {"question": "is the work guaranteed?"})
    assert found["found"] is True
    assert found["answers"][0]["topic"] == "What warranty do you give on repairs?"
    assert "12 months" in found["answers"][0]["answer"]

    missing = call_tool(
        owner, "answer_question", {"question": "do you install solar panels"}, tool_call_id="tc-2"
    )
    assert missing == {"found": False, "note": missing["note"]}
    assert "callback" in missing["note"]

    # The unanswered question is logged against the call, once, even if Vapi retries.
    call_tool(
        owner, "answer_question", {"question": "do you install solar panels"}, tool_call_id="tc-2"
    )
    assert rows(owner_url, "SELECT question, call_id IS NOT NULL FROM knowledge_gaps") == [
        ("do you install solar panels", True)
    ]
    gaps = owner.get("/api/v1/knowledge/gaps").json()
    assert [g["question"] for g in gaps] == ["do you install solar panels"]


@pytest.mark.db
def test_prompt_tells_the_ai_to_use_answer_question(owner: TestClient) -> None:  # noqa: F811
    from tests.test_voice_inbound import AUTH, assistant_request

    response = owner.post("/api/v1/voice/inbound", json=assistant_request(), headers=AUTH)
    prompt = response.json()["assistant"]["model"]["messages"][0]["content"]
    assert "answer_question" in prompt
    assert "Never answer these from general knowledge" in prompt
