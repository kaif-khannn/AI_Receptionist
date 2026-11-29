"""Runs the tools in a Vapi ``tool-calls`` message for the call's tenant."""

import json
import uuid
from typing import Any

import structlog
from pydantic import ValidationError

from app.core.db import Database
from app.models import IdempotencyKey
from app.voice import vapi
from app.voice.calls import call_ref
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
    ref = await call_ref(db, cache, message, require_ai=True)
    results = []
    for tool_call in message.toolCallList:
        if ref is None:
            result = NOT_AVAILABLE
        else:
            result = await _run_one(
                db, ref.tenant_id, ref.call_id, ref.caller_e164, tool_call, validate_postcode
            )
        results.append(vapi.tool_result(tool_call.id, _dump(result)))
    return vapi.tool_results(results)
