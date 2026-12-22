"""
Deleting a game must also wipe the Redis state of its finished rooms.

`complete_game` leaves a finished room's Redis state to expire on its own (90 min), and
`delete_game` used to remove only the MySQL rows. The orphaned `room:{code}` key then
kept counting toward MAX_ROOMS and kept answering the public room ping for a game that
no longer existed.

Observed through the public ping (`GET /api/game/rooms/{code}/ping`), which reads the
Redis room key directly, so the test needs no Redis client:
  - finished room, game still there  -> 409 "This game has already ended"
  - after the game is deleted        -> 404 (the key is gone)
"""
from __future__ import annotations

import httpx
import pytest

from .conftest import _admin_headers, create_guest_tokens, create_questions, create_room
from .engine.orchestrator import run_game
from .engine.scoring import GameScenario, PlayerScript
from .scenarios.all_question_types import MC_ACCURACY

_ONE_QUESTION_GAME = GameScenario(
    name="delete_cleanup_one_question",
    questions=[MC_ACCURACY],
    # MC_ACCURACY's correct answer is option index 1.
    player_scripts=[PlayerScript(responses=[{"selectedIndex": 1}])],
)


def _ping(base_url: str, room_code: str) -> httpx.Response:
    return httpx.get(f"{base_url}/api/game/rooms/{room_code}/ping", timeout=10.0)


@pytest.mark.parametrize(
    "delete_path",
    ["/api/game/games/{game_id}", "/api/admin/games/{game_id}"],
    ids=["host_route", "admin_route"],
)
async def test_deleting_game_wipes_finished_rooms_from_redis(
    delete_path, game_setup, base_url, admin_token, fast_mode
):
    course_id = game_setup["course_id"]
    game_id = game_setup["game_id"]

    create_questions(base_url, admin_token, game_id, _ONE_QUESTION_GAME, fast_mode)
    room_code = create_room(base_url, admin_token, course_id, game_id)
    player_tokens = create_guest_tokens(base_url, room_code, 1)
    await run_game(
        base_url=base_url,
        host_token=admin_token,
        player_tokens=player_tokens,
        room_code=room_code,
        scenario=_ONE_QUESTION_GAME,
    )

    # The finished room is still in Redis, so the ping says it ended (not "not found").
    before = _ping(base_url, room_code)
    assert before.status_code == 409, before.text

    r = httpx.delete(
        base_url + delete_path.format(game_id=game_id),
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    assert r.status_code == 204, r.text

    after = _ping(base_url, room_code)
    assert after.status_code == 404, (
        f"Room {room_code} is still in Redis after its game was deleted: "
        f"{after.status_code} {after.text}"
    )
