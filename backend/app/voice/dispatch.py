"""Runs the tools in a Vapi ``tool-calls`` message for the call's tenant."""

import json
import uuid
from typing import Any

import structlog
from pydantic import ValidationError
from sqlalchemy import select

from app.core.db import Database
from app.models import Call, CallRouting, IdempotencyKey
from app.voice import vapi
from app.voice.calls import business_number, insert_call, resolve_call
from app.voice.config import VoiceConfigCache
from app.voice.tools import REGISTRY, ToolContext
from app.voice.tools.base import PostcodeValidator

log = structlog.get_logger("voice.tools")

# Said by the agent when anything goes wrong; it must never guess instead.
FALLBACK: dict[str, Any] = {
    "ok": False,
    "note": "That didn't work. Apologise briefly and offer a callback from the team. "
    "Don't guess the answer.",
}
NOT_AVAILABLE: dict[str, Any] = {
    "ok": False,
    "note": "Tools aren't available for this call. Offer a callback from the team.",
}


def _dump(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)


async def _call_context(
    db: Database, cache: VoiceConfigCache, message: vapi.VapiMessage
) -> tuple[uuid.UUID, uuid.UUID, str | None] | None:
    """(tenant_id, call_id, caller ID) for this message's call. Creates the call row if
    the background insert from call setup hasn't landed yet."""
    if message.call is None:
        return None
    resolved = await resolve_call(db, message.call.id)
    if resolved is None:
        number = await business_number(db, message)
        config = await cache.get(db, number) if number else None
        if config is None or not config.ai_available:
            return None
        await insert_call(db, config, message.call.id, vapi.caller_number(message), CallRouting.AI)
        resolved = await resolve_call(db, message.call.id)
        if resolved is None:
            return None
    tenant_id, call_id = resolved
    async with db.tenant_session(tenant_id) as session:
        caller = (
            await session.execute(select(Call.caller_e164).where(Call.id == call_id))
        ).scalar_one_or_none()
    return tenant_id, call_id, caller


def _arguments(raw: dict[str, Any] | str | None) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str):
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("arguments must be an object")
        return parsed
    return raw


async def _run_one(
    db: Database,
    tenant_id: uuid.UUID,
    call_id: uuid.UUID,
    caller: str | None,
    tool_call: vapi.VapiToolCall,
    validate_postcode: PostcodeValidator,
) -> dict[str, Any]:
    name = tool_call.function.name
    tool = REGISTRY.get(name)
    if tool is None:
        log.warning("voice_tool_unknown", tool=name)
        return {"ok": False, "note": f"There is no tool called {name}."}
    try:
        args = tool.args.model_validate(_arguments(tool_call.function.arguments))
    except (ValidationError, ValueError) as exc:
        # Field names only: the values are the caller's personal data.
        fields = (
            sorted({str(e["loc"][0]) for e in exc.errors() if e.get("loc")})
            if isinstance(exc, ValidationError)
            else []
        )
        return {
            "ok": False,
            "invalid_fields": fields,
            "note": "Some details weren't valid. Check them with the caller and try again.",
        }

    key = f"vapi-tool:{tool_call.id}"
    try:
        async with db.tenant_session(tenant_id) as session:
            if tool.writes:
                stored = await session.get(IdempotencyKey, (tenant_id, key))
                if stored is not None:
                    replayed: dict[str, Any] = stored.response["result"]
                    return replayed
            ctx = ToolContext(
                session=session,
                tenant_id=tenant_id,
                call_id=call_id,
                caller_e164=caller,
                validate_postcode=validate_postcode,
            )
            result = await tool.handler(ctx, args)
            if tool.writes:
                session.add(
                    IdempotencyKey(tenant_id=tenant_id, key=key, response={"result": result})
                )
                await session.commit()
    except Exception:
        log.exception("voice_tool_failed", tool=name, tenant_id=str(tenant_id))
        return FALLBACK
    log.info("voice_tool_ok", tool=name, tenant_id=str(tenant_id))
    return result


async def handle_tool_calls(
    db: Database,
    cache: VoiceConfigCache,
    message: vapi.VapiMessage,
    validate_postcode: PostcodeValidator,
) -> dict[str, Any]:
    context = await _call_context(db, cache, message)
    results = []
    for tool_call in message.toolCallList:
        if context is None:
            result = NOT_AVAILABLE
        else:
            tenant_id, call_id, caller = context
            result = await _run_one(db, tenant_id, call_id, caller, tool_call, validate_postcode)
        results.append(vapi.tool_result(tool_call.id, _dump(result)))
    return vapi.tool_results(results)
