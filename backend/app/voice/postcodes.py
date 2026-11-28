"""Postcode existence check via postcodes.io (free, no API key, UK open data)."""

import json
import urllib.parse
import urllib.request

import structlog
from fastapi.concurrency import run_in_threadpool

log = structlog.get_logger("postcodes")

_URL = "https://api.postcodes.io/postcodes/{}/validate"
_TIMEOUT_S = 2.0  # a call is live: never wait long, fall back to the format check


async def validate_postcode(postcode: str) -> bool | None:
    """True/False if postcodes.io answered, None if it couldn't be reached."""

    def _get() -> bool | None:
        url = _URL.format(urllib.parse.quote(postcode.replace(" ", "")))
        request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:  # noqa: S310
            return bool(json.load(response).get("result"))

    try:
        return await run_in_threadpool(_get)
    except Exception as exc:
        log.warning("postcode_lookup_failed", error=type(exc).__name__)
        return None
