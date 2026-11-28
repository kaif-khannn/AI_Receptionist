"""Vapi adapter: webhook authentication, payload parsing and response shapes.

Everything Vapi-specific is here so another provider (e.g. Retell) can replace it
(decision D6). Payload shapes follow https://docs.vapi.ai/server-url/events.

Vapi sends no per-message event ID or signed timestamp with a Bearer credential, so
replay protection is: TLS + a secret only Vapi knows, and idempotency keyed by
``call.id`` (and later ``toolCallId``) so a replayed message changes nothing.
"""

import hmac
from datetime import datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request
from pydantic import BaseModel, ConfigDict

from app.core.config import Settings
from app.core.errors import AppError, Unauthorized
from app.core.uk import normalise_uk_phone


class _Lenient(BaseModel):
    # Vapi adds fields over time; ignore what we don't use.
    model_config = ConfigDict(extra="ignore")


class VapiNumber(_Lenient):
    number: str | None = None
    twilioPhoneNumber: str | None = None  # Vapi field names are camelCase


class VapiCustomer(_Lenient):
    number: str | None = None


class VapiMonitor(_Lenient):
    controlUrl: str | None = None


class VapiCall(_Lenient):
    id: str
    type: str | None = None
    assistantId: str | None = None
    monitor: VapiMonitor | None = None
    phoneNumber: VapiNumber | None = None
    customer: VapiCustomer | None = None


class VapiFunctionCall(_Lenient):
    name: str
    # Vapi sends an object; some providers send a JSON string. Both are accepted.
    arguments: dict[str, Any] | str | None = None


class VapiToolCall(_Lenient):
    id: str
    function: VapiFunctionCall


class VapiMessage(_Lenient):
    type: str
    call: VapiCall | None = None
    phoneNumber: VapiNumber | None = None
    customer: VapiCustomer | None = None
    toolCallList: list[VapiToolCall] = []
    # status-update
    status: str | None = None
    # transcript
    role: str | None = None
    transcriptType: str | None = None
    transcript: str | None = None
    # end-of-call-report
    endedReason: str | None = None
    startedAt: datetime | None = None
    endedAt: datetime | None = None
    cost: Decimal | None = None
    artifact: dict[str, Any] = {}
    analysis: dict[str, Any] = {}


class VapiEnvelope(_Lenient):
    message: VapiMessage


def verify_webhook(request: Request, settings: Settings) -> None:
    """Accept only requests carrying our shared secret.

    Vapi's Bearer credential sends ``Authorization: Bearer <secret>``; its legacy form
    sends ``X-Vapi-Secret: <secret>``. Compared in constant time.
    """
    if settings.vapi_webhook_secret is None:
        raise AppError(503, "voice_unavailable", "Voice webhooks are not configured")
    expected = settings.vapi_webhook_secret.get_secret_value()
    auth = request.headers.get("authorization", "")
    presented = auth[7:] if auth[:7].lower() == "bearer " else request.headers.get("x-vapi-secret")
    if not presented or not hmac.compare_digest(presented.encode(), expected.encode()):
        raise Unauthorized("Invalid webhook credentials")


def _e164(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return normalise_uk_phone(value)
    except ValueError:
        return None


def called_number(message: VapiMessage) -> str | None:
    """The number the caller dialled, as UK E.164. Never taken from the caller's words."""
    for source in (message.phoneNumber, message.call.phoneNumber if message.call else None):
        if source is not None:
            number = _e164(source.number) or _e164(source.twilioPhoneNumber)
            if number:
                return number
    return None


def caller_number(message: VapiMessage) -> str | None:
    """Caller ID, if presented and a valid UK number (withheld/international → None)."""
    customer = message.customer or (message.call.customer if message.call else None)
    return _e164(customer.number) if customer else None


def transfer_response(number_e164: str, message: str) -> dict[str, Any]:
    """Forward the call immediately; no assistant is created."""
    return {"destination": {"type": "number", "number": number_e164, "message": message}}


def error_response(spoken: str) -> dict[str, Any]:
    """Vapi speaks this to the caller and ends the call."""
    return {"error": spoken}


def tool_result(tool_call_id: str, result: str) -> dict[str, Any]:
    return {"toolCallId": tool_call_id, "result": result}


def tool_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Vapi matches results by toolCallId. Always sent with HTTP 200."""
    return {"results": results}


def control_url(message: VapiMessage) -> str | None:
    """The call's live-control URL, only if it really points at Vapi (no SSRF)."""
    url = message.call.monitor.controlUrl if message.call and message.call.monitor else None
    if not url:
        return None
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not (host == "vapi.ai" or host.endswith(".vapi.ai")):
        return None
    return url


def mask_number(number: str | None) -> str | None:
    """For logs: keep the last 3 digits only."""
    return f"***{number[-3:]}" if number else None
