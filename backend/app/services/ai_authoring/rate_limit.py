"""
Per-user hourly request counter in Redis (spec D8). Not slowapi: the repo's dev key
function returns a fresh UUID per request, so slowapi never limits in development.
A fixed one-hour window starting at the user's first counted request.
"""

from __future__ import annotations

from typing import Any

from .errors import RateLimitedError

WINDOW_SECONDS = 3600


def _key(user_id: str) -> str:
    return f"ai:rate:{user_id}"


async def check_and_count(redis: Any, user_id: str, limit: int) -> int:
    """Count one provider-calling request; raise RateLimitedError past `limit`.
    Returns how many requests the user has made in the current window."""
    key = _key(user_id)
    count = int(await redis.incr(key))
    ttl = int(await redis.ttl(key))
    if count == 1 or ttl < 0:  # first hit, or a key that lost its expiry
        await redis.expire(key, WINDOW_SECONDS)
        ttl = WINDOW_SECONDS
    if count > limit:
        minutes = max(1, (ttl + 59) // 60)
        raise RateLimitedError(
            f"AI generation limit reached ({limit} requests per hour). "
            f"Try again in about {minutes} minute{'s' if minutes != 1 else ''}."
        )
    return count
