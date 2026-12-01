"""Create (or update) a business with a starter catalogue and register its phone number.

    python -m scripts.seed_business --email owner@example.com --company "Demo Heating" \\
        --number "020 7946 0958" [--demo-catalogue]

Uses DATABASE_URL (app role) for everything that goes through the API, and
MIGRATIONS_DATABASE_URL (owner role) only to register the phone number, which has no
API yet. Safe to re-run: an existing owner logs in instead of signing up, and the
number is linked only if it is free or already this business's.
"""

import argparse
import asyncio
import getpass
import secrets
import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import create_engine
from app.core.uk import normalise_uk_phone
from app.knowledge.demo import DEMO_FAQS
from app.main import create_app
from scripts import _devnet  # noqa: F401  (optional DNS override)

SECRETS_DIR = Path(__file__).resolve().parent.parent / ".secrets"

DEMO_SERVICES: list[dict[str, Any]] = [
    {
        "service": {
            "name": "Boiler service",
            "category": "boiler_servicing",
            "description": "Annual gas boiler service and safety check.",
            "default_duration_min": 60,
        },
        "packages": [
            {
                "name": "Standard service",
                "price_type": "fixed",
                "price_minor": 8500,
                "features": [
                    {"feature": "Full safety and efficiency check", "included": True},
                    {"feature": "Service record for warranty", "included": True},
                    {"feature": "Replacement parts", "included": False, "conditions": "quoted"},
                ],
            }
        ],
    },
    {
        "service": {
            "name": "Boiler repair",
            "category": "boiler_repair",
            "description": "Diagnosis and repair of boiler faults.",
            "default_duration_min": 90,
        },
        "packages": [
            {
                "name": "Call-out and first hour",
                "price_type": "fixed",
                "price_minor": 9500,
                "features": [{"feature": "Parts", "included": False, "conditions": "extra"}],
            }
        ],
    },
    {
        "service": {
            "name": "New boiler installation",
            "category": "boiler_installation",
            "description": "Supply and fit of a new combi or system boiler.",
            "default_duration_min": 480,
        },
        "packages": [
            {
                "name": "Essential combi",
                "price_type": "from",
                "price_minor": 185000,
                "features": [
                    {"feature": "A-rated combi boiler", "included": True},
                    {"feature": "Magnetic system filter", "included": True},
                    {"feature": "7-year manufacturer warranty", "included": True},
                    {"feature": "Power flush", "included": False, "conditions": "add-on"},
                ],
            },
            {
                "name": "System or relocation",
                "price_type": "quote",
                "features": [{"feature": "Free home survey", "included": True}],
            },
        ],
    },
]

DEMO_HOURS = [
    *({"weekday": d, "opens_at": "08:00", "closes_at": "17:30"} for d in range(5)),
    {"weekday": 5, "opens_at": "09:00", "closes_at": "13:00"},
]


def _ok(response: Any, what: str) -> Any:
    if response.status_code >= 400:
        sys.exit(f"{what} failed ({response.status_code}): {response.text}")
    return response.json() if response.content else None


def _sign_in(client: TestClient, email: str, company: str, password: str) -> str:
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    if login.status_code == 200:
        print(f"Signed in as existing owner {email}")
    else:
        _ok(
            client.post(
                "/api/v1/auth/signup",
                json={
                    "company_name": company,
                    "full_name": "Business Owner",
                    "email": email,
                    "password": password,
                },
            ),
            "Sign-up",
        )
        print(f"Created business '{company}' with owner {email}")
    tenant_id: str = _ok(client.get("/api/v1/me"), "Load account")["tenant"]["id"]
    return tenant_id


def _demo_engineer(client: TestClient) -> None:
    """One engineer who does every service, on the demo opening hours (for bookings)."""
    if _ok(client.get("/api/v1/engineers"), "List engineers"):
        print("Engineers already set up; leaving them unchanged")
        return
    services = _ok(client.get("/api/v1/services"), "List services")
    hours = [
        {"weekday": h["weekday"], "starts_at": h["opens_at"], "ends_at": h["closes_at"]}
        for h in DEMO_HOURS
    ]
    _ok(
        client.post(
            "/api/v1/engineers",
            json={
                "name": "Demo Engineer",
                "service_ids": [s["id"] for s in services],
                "hours": hours,
            },
        ),
        "Add engineer",
    )
    print("Added a demo engineer for every service (bookable on the demo opening hours)")


def _demo_knowledge(client: TestClient) -> None:
    """Sample FAQs, approved so the AI can use them straight away."""
    if _ok(client.get("/api/v1/knowledge"), "List knowledge"):
        print("Knowledge base already has entries; leaving it unchanged")
        return
    for faq in DEMO_FAQS:
        entry = _ok(client.post("/api/v1/knowledge", json=faq), "Add answer")
        _ok(client.post(f"/api/v1/knowledge/{entry['id']}/approve"), "Approve answer")
    print(f"Added and approved {len(DEMO_FAQS)} demo answers (Knowledge)")


def _demo_catalogue(client: TestClient) -> None:
    existing = _ok(client.get("/api/v1/services"), "List services")
    if existing:
        print("Catalogue already has services; leaving it unchanged")
        return
    for entry in DEMO_SERVICES:
        service = _ok(client.post("/api/v1/services", json=entry["service"]), "Add service")
        for package in entry["packages"]:
            _ok(
                client.post("/api/v1/packages", json={"service_id": service["id"], **package}),
                "Add package",
            )
    _ok(client.put("/api/v1/business/hours", json={"hours": DEMO_HOURS}), "Opening hours")
    _ok(
        client.put("/api/v1/service-areas", json={"prefixes": ["SW", "SE", "W", "E", "N"]}),
        "Coverage",
    )
    print("Added demo catalogue, opening hours and coverage (London postcodes)")


async def _link_number(owner_url: str, tenant_id: str, number: str) -> None:
    engine = create_engine(owner_url, pool_size=1)
    try:
        async with engine.begin() as conn:
            owner = (
                await conn.execute(
                    text("SELECT tenant_id::text FROM phone_numbers WHERE number_e164 = :n"),
                    {"n": number},
                )
            ).scalar_one_or_none()
            if owner is not None and owner != tenant_id:
                sys.exit(f"{number} already belongs to another business")
            if owner is None:
                await conn.execute(
                    text(
                        "INSERT INTO phone_numbers (id, tenant_id, provider, number_e164, status)"
                        " VALUES (gen_random_uuid(), :t, 'vapi', :n, 'active')"
                    ),
                    {"t": tenant_id, "n": number},
                )
    finally:
        await engine.dispose()
    print(f"Phone number {number} is linked to this business")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--email", required=True, help="Owner's login email")
    parser.add_argument("--company", required=True, help="Company name callers hear")
    parser.add_argument("--number", required=True, help="The number callers dial (UK)")
    parser.add_argument("--transfer", help="Number for live transfers (e.g. owner's mobile)")
    parser.add_argument("--fallback", help="Number calls go to when the AI is switched off")
    parser.add_argument("--demo-catalogue", action="store_true", help="Add demo services")
    parser.add_argument(
        "--password-file",
        type=Path,
        help="Read the owner's password from this file (e.g. one in backend/.secrets/)",
    )
    parser.add_argument(
        "--generate-password",
        action="store_true",
        help="Don't prompt: generate the owner password and save it under backend/.secrets/",
    )
    args = parser.parse_args()

    settings = get_settings()
    if settings.database_url is None or settings.migrations_database_url is None:
        sys.exit("Set DATABASE_URL and MIGRATIONS_DATABASE_URL in backend/.env")
    number = normalise_uk_phone(args.number)

    if args.password_file:
        password = args.password_file.read_text(encoding="utf-8").strip()
    elif args.generate_password:
        password = ""
    else:
        password = getpass.getpass("Owner password (leave empty to generate one): ")
    generated = not password
    password = password or secrets.token_urlsafe(18)

    # https base URL: secure cookies are only sent over https outside local/test.
    with TestClient(create_app(settings), base_url="https://localhost") as client:
        tenant_id = _sign_in(client, args.email, args.company, password)
        profile: dict[str, Any] = {"phone_e164": number}
        if args.transfer:
            profile["transfer_number_e164"] = args.transfer
        if args.fallback:
            profile["fallback_number_e164"] = args.fallback
        _ok(client.patch("/api/v1/business", json=profile), "Update business profile")
        if args.demo_catalogue:
            _demo_catalogue(client)
            _demo_engineer(client)
            _demo_knowledge(client)

    asyncio.run(
        _link_number(settings.migrations_database_url.get_secret_value(), tenant_id, number)
    )
    if generated:
        # Written to a git-ignored file, never the console, so it can't end up in
        # terminal scrollback, logs or chat transcripts.
        print("\nGenerated owner password saved to", save_password(args.email, password))
        print("Move it to a password manager, then delete the file.")


def save_password(email: str, password: str) -> Path:
    SECRETS_DIR.mkdir(exist_ok=True)
    path = SECRETS_DIR / f"owner-password-{email}.txt"
    path.write_text(password + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    main()
