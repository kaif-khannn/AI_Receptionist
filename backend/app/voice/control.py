"""Vapi live call control: inject instructions into a call that is in progress."""

import json
import urllib.request
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from fastapi.concurrency import run_in_threadpool

log = structlog.get_logger("voice.control")

CallControl = Callable[[str, dict[str, Any]], Awaitable[bool]]

_TIMEOUT_S = 3.0


async def send_control(url: str, payload: dict[str, Any]) -> bool:
    """POST a control message. Returns False on any failure; never raises."""

    def _post() -> bool:
        request = urllib.request.Request(  # noqa: S310 (URL validated as https://*.vapi.ai)
            url,  # already ends in /control; the host can change per call
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:  # noqa: S310
            return bool(200 <= response.status < 300)

    try:
        return await run_in_threadpool(_post)
    except Exception as exc:
        # Never log the URL: it is a capability that controls the live call.
        log.warning("call_control_failed", error=type(exc).__name__)
        return False
