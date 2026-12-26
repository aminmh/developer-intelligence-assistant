"""The JSON body of a request that may carry an Outline token: business rules and an assessment both read one."""
from __future__ import annotations

import json

from fastapi import HTTPException, Request

MAX_OUTLINE_REQUEST_BYTES = 12_000


async def read_outline_payload(request: Request) -> dict:
    raw = await request.body()
    if not raw:
        return {}
    if len(raw) > MAX_OUTLINE_REQUEST_BYTES:
        raise HTTPException(413, "Outline request exceeds the size limit.")
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Outline request must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "Outline settings are invalid.")
    return payload
