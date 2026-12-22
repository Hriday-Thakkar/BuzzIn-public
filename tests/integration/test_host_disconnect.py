"""
Integration tests for host-disconnect handling in the Socket.io gateway.

When the host's socket drops mid-question, the server should auto-lock the
open question, tell players the host disconnected, and start the abandon grace
period; when the host rejoins, it should unlock the question again.  Closing
one of two host tabs must not do any of that while the other tab is connected.

Each test finishes its game before returning so game_setup's teardown can
delete it (editing or deleting a game with a live session is refused).
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from .conftest import create_guest_tokens, create_questions, create_room
from .engine.scoring import GameScenario, PlayerScript, QuestionSpec
from .engine.socket_client import TestSocketClient

_EVENT_TIMEOUT = 15.0
# How long to watch for events that must NOT arrive.
_QUIET_WINDOW = 2.0

_SCENARIO = GameScenario(
    name="host_disconnect",
    questions=[
        QuestionSpec(
            type="multiple_choice",
            grading_type="ACCURACY",
            prompt="Host disconnect test question",
            config={"options": ["A", "B"]},
            answer_data={"answer_points": [1000, 0]},
            time_limit_seconds=60,
        )
    ],
    player_scripts=[PlayerScript(responses=[None])],
)


async def _join(client: TestSocketClient, room_code: str, role: str) -> dict:
    await client.connect()
    await client.emit("join_room", {"room_code": room_code, "role": role})
    return await client.wait_for("sync_state", _EVENT_TIMEOUT)


async def _finish_game(host: TestSocketClient) -> None:
    """QUESTION -> RESULTS -> game over, so the session ends COMPLETED."""
    await host.emit("host_advance", {})
    await host.wait_for("question_results", _EVENT_TIMEOUT)
    await host.emit("host_advance", {})
    await host.wait_for("game_over", _EVENT_TIMEOUT)


def _setup_room(base_url: str, admin_token: str, game_setup: dict) -> tuple[str, str]:
    create_questions(base_url, admin_token, game_setup["game_id"], _SCENARIO, False)
    room_code = create_room(
        base_url, admin_token, game_setup["course_id"], game_setup["game_id"]
    )
    (player_token,) = create_guest_tokens(base_url, room_code, 1)
    return room_code, player_token


async def test_host_disconnect_locks_question_and_reconnect_unlocks(
    base_url, admin_token, game_setup
):
    room_code, player_token = _setup_room(base_url, admin_token, game_setup)

    host = TestSocketClient(base_url, admin_token, "host")
    player = TestSocketClient(base_url, player_token, "player")
    host2 = TestSocketClient(base_url, admin_token, "host-reconnected")
    try:
        await _join(host, room_code, "HOST")
        await _join(player, room_code, "PLAYER")

        await host.emit("host_advance", {})
        await player.wait_for("new_question", _EVENT_TIMEOUT)

        # Redis room status must be IN_PROGRESS once the game has started.
        r = httpx.get(f"{base_url}/api/game/rooms/{room_code}/ping", timeout=10.0)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "IN_PROGRESS", (
            f"Redis room status should be IN_PROGRESS mid-game, got {r.json()}"
        )

        # Host drops: the open question is auto-locked and players are told.
        await host.disconnect()
        locked = await player.wait_for("question_locked", _EVENT_TIMEOUT)
        assert locked["remainingSeconds"] > 0
        disconnected = await player.wait_for("host_disconnected", _EVENT_TIMEOUT)
        assert "abandonAt" in disconnected

        # Host comes back: the question is unlocked with time remaining.
        await _join(host2, room_code, "HOST")
        unlocked = await player.wait_for("question_unlocked", _EVENT_TIMEOUT)
        assert unlocked["remainingSeconds"] > 0

        await _finish_game(host2)
    finally:
        for c in (host, player, host2):
            await c.disconnect()


async def test_closing_one_of_two_host_tabs_does_not_start_abandon(
    base_url, admin_token, game_setup
):
    room_code, player_token = _setup_room(base_url, admin_token, game_setup)

    tab1 = TestSocketClient(base_url, admin_token, "host-tab1")
    tab2 = TestSocketClient(base_url, admin_token, "host-tab2")
    player = TestSocketClient(base_url, player_token, "player")
    try:
        await _join(tab1, room_code, "HOST")
        await _join(tab2, room_code, "HOST")
        await _join(player, room_code, "PLAYER")

        await tab1.emit("host_advance", {})
        await player.wait_for("new_question", _EVENT_TIMEOUT)

        # Close one tab; the other is still connected as host.
        await tab2.disconnect()

        for event in ("host_disconnected", "question_locked"):
            with pytest.raises(asyncio.TimeoutError):
                await player.wait_for(event, _QUIET_WINDOW)

        await _finish_game(tab1)
    finally:
        for c in (tab1, tab2, player):
            await c.disconnect()
