"""Builds the per-call assistant Vapi runs: one shared template + this tenant's details
(decision D5). The full prompt and tools move to ``agent/`` in Phase 3b-3d."""

from typing import Any

from app.core.config import Settings
from app.voice.config import OpeningSlot, VoiceConfig

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# Status changes and the end-of-call report go to /voice/events (handled in Phase 3c).
SERVER_MESSAGES = ["status-update", "end-of-call-report"]


def describe_hours(hours: tuple[OpeningSlot, ...]) -> str:
    if not hours:
        return "Opening hours have not been set; offer a callback for anything time-specific."
    lines = []
    for day in range(7):
        slots = [f"{s.opens_at:%H:%M}-{s.closes_at:%H:%M}" for s in hours if s.weekday == day]
        lines.append(f"{_DAYS[day]}: {', '.join(slots) if slots else 'closed'}")
    return "\n".join(lines)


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
    return f"""You are the phone receptionist for {config.company_name}, a UK heating and \
boiler company. You are an AI and say so if asked.

Speak British English. Keep answers short and natural for a phone call.
Never invent prices, availability, warranties or services. If you don't know, offer a \
callback from the team.

SAFETY: if the caller mentions a gas smell, a gas leak, carbon monoxide or a CO alarm, \
stop everything else. Tell them to call the National Gas Emergency Service on \
0800 111 999 now, not to use switches or flames, to open doors and windows, and to \
leave the property if they feel unwell. Never give boiler troubleshooting steps.

{gas_safe}

Opening hours ({config.timezone}):
{describe_hours(config.hours)}"""


def build_assistant(config: VoiceConfig, settings: Settings) -> dict[str, Any]:
    """Transient assistant for Vapi's assistant-request response."""
    if settings.public_base_url is None or settings.vapi_webhook_secret is None:
        raise RuntimeError("PUBLIC_BASE_URL and VAPI_WEBHOOK_SECRET are required")
    return {
        "name": "HVAC receptionist",
        "firstMessage": first_message(config),
        "model": {
            "provider": settings.voice_model_provider,
            "model": settings.voice_model,
            "messages": [{"role": "system", "content": system_prompt(config)}],
        },
        "serverMessages": SERVER_MESSAGES,
        "server": {
            "url": f"{settings.public_base_url}/api/v1/voice/events",
            # Vapi doesn't attach stored credentials to a server URL returned in a
            # response, so the secret travels in headers (over TLS, to Vapi only).
            "headers": {
                "Authorization": f"Bearer {settings.vapi_webhook_secret.get_secret_value()}"
            },
        },
    }
