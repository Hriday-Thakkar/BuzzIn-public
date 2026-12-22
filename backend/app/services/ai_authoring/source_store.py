"""
Redis cache of extracted source text (spec D4): lets single-question regeneration reuse
the source without a re-upload. Key is namespaced by user id, so another user's
`source_id` is simply not found. TTL one hour. The DRAFT is never stored server-side.
"""

from __future__ import annotations

import json
import secrets
from typing import Any

SOURCE_TTL_SECONDS = 3600


def _key(user_id: str, source_id: str) -> str:
    return f"ai:source:{user_id}:{source_id}"


async def put(redis: Any, user_id: str, text: str) -> str:
    source_id = secrets.token_urlsafe(16)
    await redis.set(
        _key(user_id, source_id), json.dumps({"text": text}), ex=SOURCE_TTL_SECONDS
    )
    return source_id


async def get(redis: Any, user_id: str, source_id: str) -> str | None:
    key = _key(user_id, source_id)
    raw = await redis.get(key)
    if not raw:
        return None
    await redis.expire(
        key, SOURCE_TTL_SECONDS
    )  # an active review session keeps its source
    try:
        text = json.loads(raw).get("text")
    except (ValueError, AttributeError):
        return None
    return text if isinstance(text, str) else None
