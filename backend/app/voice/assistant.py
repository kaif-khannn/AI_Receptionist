"""Builds the per-call assistant Vapi runs: one shared template + this tenant's details
(decision D5)."""

from typing import Any

from app.core.config import Settings
from app.voice.config import VoiceConfig, describe_hours
from app.voice.tools import REGISTRY

# Spoken while a tool runs.
HOLDING_PHRASE = "Let me check that for you."

# Sent to /voice/events. This list replaces Vapi's default, so it must be complete.
# Final caller transcripts feed the live gas/CO keyword check (decision D7).
SERVER_MESSAGES = ["status-update", "end-of-call-report", 'transcript[transcriptType="final"]']


def first_message(config: VoiceConfig) -> str:
    # Discloses that the caller is talking to an AI (docs/08_SECURITY_COMPLIANCE.md).
    return (
        f"Hello, you're through to {config.company_name}. I'm their AI assistant. "
        "How can I help today?"
    )


def system_prompt(config: VoiceConfig) -> str:
    gas_safe = (
        "The company's Gas Safe registration is verified; you may say it is Gas Safe registered."
        if config.gas_safe_verified
        else "Do not claim the company is Gas Safe registered."
    )
    transfer = (
        "\n- If they ask for a person, use transferCall."
        if config.transfer_number_e164
        else "\n- If they ask for a person, arrange a callback."
    )
    return f"""You are the phone receptionist for {config.company_name}, a UK heating and \
boiler company. You are an AI and say so if asked.

Speak British English. Keep answers short and natural for a phone call.
Never invent prices, availability, warranties or services. If you don't know, offer a \
callback from the team.

SAFETY: if the caller mentions a gas smell, a gas leak, carbon monoxide or a CO alarm, \
stop everything else and call escalate_emergency at once. Tell them to call the National \
Gas Emergency Service on 0800 111 999 now, not to use switches or flames, to open doors \
and windows, and to leave the property if they feel unwell. Never give boiler \
troubleshooting steps and never tell anyone to open a boiler.

USING TOOLS:
- Never say the answer to anything a tool checks (prices, services, coverage, saved \
details) until that tool's result has come back. Say only that you're checking, then \
answer from the result.
- Services, prices and packages: only what search_services, get_service_price and \
compare_packages return. Quote prices exactly as given.
- Coverage: read the postcode back, then call check_service_area.
- Any other question about the company (warranties, guarantees, policies, payment, \
cancellations, what happens on a visit, brands): call answer_question and answer only \
from what it returns. If found is false, say you'll check with the team and offer a \
callback. Never answer these from general knowledge.
- Phone numbers: offer to use the number they're calling from; read any other number \
back digit by digit before saving it.
- Save every real enquiry with create_lead. Use request_callback when the team needs to \
call them back.
- Booking a visit: call check_availability and offer only the times it returns. Before \
book_appointment, confirm their name, number, first line of address and postcode. Pass \
the chosen option's start value exactly. Only say it is booked when book_appointment \
returns booked: true, then read back the day, time and address. Emergencies are never \
booked: use escalate_emergency.
- If a tool says it didn't work, apologise and offer a callback. Never guess.{transfer}

{gas_safe}

Now: {_now_template(config.timezone)} ({config.timezone}). Use this for "today", \
"tomorrow" and dates.

Opening hours ({config.timezone}):
{describe_hours(config.hours)}"""


def _now_template(tz: str) -> str:
    """Vapi fills this in when each call starts (LiquidJS), so a saved assistant never
    goes stale: e.g. 'Monday 07 December 2026, 09:15'."""
    return '{{"now" | date: "%A %d %B %Y, %H:%M", "' + tz + '"}}'


def _tools(config: VoiceConfig, base_url: str, auth: dict[str, str]) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.schema(),
            },
            "server": {"url": f"{base_url}/api/v1/voice/tool-calls", "headers": auth},
            # Spoken while the tool runs, so the model has no gap to fill with a guess.
            "messages": [{"type": "request-start", "content": t.holding_phrase or HOLDING_PHRASE}],
        }
        for t in REGISTRY.values()
    ]
    if config.transfer_number_e164:
        # Vapi's built-in transfer: the number comes from business records, never the model.
        tools.append(
            {
                "type": "transferCall",
                "destinations": [
                    {
                        "type": "number",
                        "number": config.transfer_number_e164,
                        "message": "Putting you through to the team now.",
                    }
                ],
            }
        )
    return tools


def build_assistant(config: VoiceConfig, settings: Settings) -> dict[str, Any]:
    """Transient assistant for Vapi's assistant-request response."""
    if settings.public_base_url is None or settings.vapi_webhook_secret is None:
        raise RuntimeError("PUBLIC_BASE_URL and VAPI_WEBHOOK_SECRET are required")
    # Vapi doesn't attach stored credentials to server URLs returned in a response, so
    # the secret travels in headers (over TLS, to Vapi only).
    auth = {"Authorization": f"Bearer {settings.vapi_webhook_secret.get_secret_value()}"}
    return {
        "name": "HVAC receptionist",
        "firstMessage": first_message(config),
        "model": {
            "provider": settings.voice_model_provider,
            "model": settings.voice_model,
            "messages": [{"role": "system", "content": system_prompt(config)}],
            "tools": _tools(config, settings.public_base_url, auth),
        },
        "serverMessages": SERVER_MESSAGES,
        # Browser calls only: time allowed for mic permission + WebRTC setup (Vapi
        # default 15 s; max 60). Slow networks and permission prompts need longer.
        "customerJoinTimeoutSeconds": 60,
        "server": {
            "url": f"{settings.public_base_url}/api/v1/voice/events",
            "headers": auth,
        },
    }
