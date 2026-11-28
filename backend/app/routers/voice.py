"""Vapi webhooks. Server-to-server: authenticated by shared secret, not by cookies."""

from typing import Annotated, Any

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, Request

from app.core.config import Settings
from app.core.errors import AppError
from app.deps import DbDep, SettingsDep
from app.models import CallRouting
from app.voice import vapi
from app.voice.assistant import build_assistant
from app.voice.calls import record_call
from app.voice.config import VoiceConfig, VoiceConfigCache
from app.voice.dispatch import handle_tool_calls
from app.voice.events import handle_event

log = structlog.get_logger("voice")

NOT_IN_SERVICE = "Sorry, this number isn't available right now. Please try again later."
UNAVAILABLE = (
    "Sorry, we can't take your call right now. Please try again later or contact us another way."
)
PUTTING_THROUGH = "Putting you through now."


def _authenticated(request: Request, settings: SettingsDep) -> None:
    vapi.verify_webhook(request, settings)
    if settings.public_base_url is None:
        raise AppError(503, "voice_unavailable", "PUBLIC_BASE_URL is not configured")


router = APIRouter(prefix="/api/v1/voice", tags=["voice"], dependencies=[Depends(_authenticated)])


def get_voice_cache(request: Request) -> VoiceConfigCache:
    cache: VoiceConfigCache = request.app.state.voice_cache
    return cache


VoiceCacheDep = Annotated[VoiceConfigCache, Depends(get_voice_cache)]


@router.post("/inbound")
async def inbound(
    envelope: vapi.VapiEnvelope,
    background: BackgroundTasks,
    db: DbDep,
    cache: VoiceCacheDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    """Vapi ``assistant-request``: decide how this call is handled. Must answer < 7.5 s."""
    message = envelope.message
    if message.type != "assistant-request" or message.call is None:
        return {}

    number = vapi.called_number(message)
    config = await cache.get(db, number) if number else None
    if config is None:
        log.warning("voice_unknown_number", called=vapi.mask_number(number))
        return vapi.error_response(NOT_IN_SERVICE)

    caller = vapi.caller_number(message)
    response, routing = _route(config, settings)
    background.add_task(record_call, db, config, message.call.id, caller, routing)
    log.info(
        "voice_call_routed",
        tenant_id=str(config.tenant_id),
        routing=routing,
        caller=vapi.mask_number(caller),
    )
    return response


def _route(config: VoiceConfig, settings: Settings) -> tuple[dict[str, Any], CallRouting]:
    if config.ai_available:
        return {"assistant": build_assistant(config, settings)}, CallRouting.AI
    # Kill switch on, or tenant suspended: straight to a human, never the AI.
    if config.fallback_number_e164:
        return (
            vapi.transfer_response(config.fallback_number_e164, PUTTING_THROUGH),
            CallRouting.FALLBACK,
        )
    return vapi.error_response(UNAVAILABLE), CallRouting.UNAVAILABLE


@router.post("/tool-calls")
async def tool_calls(
    envelope: vapi.VapiEnvelope, request: Request, db: DbDep, cache: VoiceCacheDep
) -> dict[str, Any]:
    """Vapi ``tool-calls``: run each tool for the call's tenant. Always HTTP 200; each
    result says what the agent may tell the caller."""
    message = envelope.message
    if message.type != "tool-calls":
        return {}
    return await handle_tool_calls(db, cache, message, request.app.state.validate_postcode)


@router.post("/events")
async def events(
    envelope: vapi.VapiEnvelope, request: Request, db: DbDep, cache: VoiceCacheDep
) -> dict[str, Any]:
    """Vapi status updates, final transcripts (live safety check) and end-of-call
    reports. Vapi ignores the response body."""
    await handle_event(db, cache, envelope.message, request.app.state.call_control)
    return {}
