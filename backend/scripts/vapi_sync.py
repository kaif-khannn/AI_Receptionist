"""Create or update the saved Vapi assistant for a business number.

    python -m scripts.vapi_sync --number "020 7946 0958"

The saved assistant is what browser test calls (and later a website widget) use. It is
built by the same code as the per-call assistant, so prompt, tools and safety rules are
identical. Its Vapi ID is stored on the phone number so web calls resolve to the right
business. Re-run whenever PUBLIC_BASE_URL (the tunnel URL) or the business changes.

Needs in backend/.env: DATABASE_URL, VAPI_API_KEY (private key), VAPI_WEBHOOK_SECRET,
PUBLIC_BASE_URL.
"""

import argparse
import asyncio
import json
import sys
import urllib.error
import urllib.request
from typing import Any

from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.db import Database
from app.core.uk import normalise_uk_phone
from app.models import PhoneNumber
from app.voice.assistant import build_assistant
from app.voice.config import load_voice_config
from scripts import _devnet  # noqa: F401  (optional DNS override)

API = "https://api.vapi.ai"


def _request(method: str, path: str, key: str, body: dict[str, Any] | None = None) -> Any:
    request = urllib.request.Request(  # noqa: S310 (fixed https host)
        f"{API}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            # Vapi sits behind Cloudflare, which rejects urllib's default user-agent (1010).
            "User-Agent": "hvac-receptionist-setup/1.0",
        },
        method=method,
    )
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
        return json.load(response)


async def sync(number: str, settings: Settings) -> str:
    """Upsert the assistant; returns its Vapi ID."""
    missing = [
        name
        for name, value in (
            ("DATABASE_URL", settings.database_url),
            ("VAPI_API_KEY", settings.vapi_api_key),
            ("VAPI_WEBHOOK_SECRET", settings.vapi_webhook_secret),
            ("PUBLIC_BASE_URL", settings.public_base_url),
        )
        if value is None
    ]
    if missing:
        sys.exit(f"Set {', '.join(missing)} in backend/.env")
    key = settings.vapi_api_key.get_secret_value() if settings.vapi_api_key else ""

    db = Database(settings)
    try:
        config = await load_voice_config(db, number)
        if config is None:
            sys.exit(f"{number} isn't an active business number. Run scripts.seed_business.")
        body = build_assistant(config, settings)
        body["name"] = f"{config.company_name} receptionist"[:40]

        async with db.tenant_session(config.tenant_id) as session:
            phone = (
                await session.execute(select(PhoneNumber).where(PhoneNumber.number_e164 == number))
            ).scalar_one()
            assistant_id = phone.vapi_assistant_id
            try:
                if assistant_id:
                    try:
                        _request("PATCH", f"/assistant/{assistant_id}", key, body)
                        print(f"Updated Vapi assistant {assistant_id}")
                    except urllib.error.HTTPError as exc:
                        if exc.code != 404:
                            raise
                        assistant_id = None  # deleted in the Vapi dashboard: recreate
                if not assistant_id:
                    assistant_id = str(_request("POST", "/assistant", key, body)["id"])
                    print(f"Created Vapi assistant {assistant_id}")
            except urllib.error.HTTPError as exc:
                sys.exit(f"Vapi API error {exc.code}: {exc.read().decode(errors='replace')}")
            phone.vapi_assistant_id = assistant_id
            await session.commit()
        return assistant_id
    finally:
        await db.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--number", required=True, help="The business number (UK)")
    args = parser.parse_args()
    assistant_id = asyncio.run(sync(normalise_uk_phone(args.number), get_settings()))
    print(
        "\nTest it: Vapi dashboard → Assistants → "
        f"{assistant_id} → 'Talk to Assistant' (the API and tunnel must be running)."
    )


if __name__ == "__main__":
    main()
