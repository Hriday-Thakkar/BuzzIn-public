"""
Unit tests for image_service._single_flight, the request coalescing in front of
image serving (docs/plans/image-support.md §11). Run from the repo root with
`PYTHONPATH=backend python -m pytest tests/unit -q`.
"""
from __future__ import annotations

import asyncio

import pytest

from app.common.exceptions import NotFoundError
from app.services.image_service import _single_flight


async def test_concurrent_callers_share_one_lookup():
    pending: dict = {}
    calls = 0

    async def load():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return "value"

    results = await asyncio.gather(*[_single_flight(pending, "k", load) for _ in range(50)])
    assert results == ["value"] * 50
    assert calls == 1
    await asyncio.sleep(0)  # let the done callback run
    assert pending == {}


async def test_cancelling_the_first_caller_does_not_fail_the_others():
    # Regression: the caller that started the lookup used to propagate its own
    # cancellation to every waiter, failing the image for the whole room.
    pending: dict = {}
    started = asyncio.Event()

    async def load():
        started.set()
        await asyncio.sleep(0.1)
        return "value"

    leader = asyncio.create_task(_single_flight(pending, "k", load))
    await started.wait()
    waiters = [asyncio.create_task(_single_flight(pending, "k", load)) for _ in range(3)]
    await asyncio.sleep(0.01)
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    assert await asyncio.gather(*waiters) == ["value"] * 3


async def test_a_failure_reaches_every_waiter_and_is_not_kept():
    pending: dict = {}

    async def load():
        await asyncio.sleep(0.01)
        raise NotFoundError("Image not found")

    outcomes = await asyncio.gather(
        *[_single_flight(pending, "k", load) for _ in range(5)], return_exceptions=True
    )
    assert all(isinstance(o, NotFoundError) for o in outcomes)
    await asyncio.sleep(0)
    assert pending == {}  # a later request retries instead of reusing the failure
