"""
Regression tests for writes that were announced before they were committed.

Both bugs come from the starter code: `get_db` (HTTP) commits after the response
is sent, and the socket handlers' `_db()` block commits only when it exits, after
the handler has already notified clients.

1. A room created with POST /api/game/rooms must be readable immediately.
2. An answer the host was told about (answer_status) must be in the results the
   host asks for right after.
"""
from __future__ import annotations

import uuid

import httpx

from .conftest import _admin_headers, create_guest_tokens
from .engine.socket_client import TestSocketClient

_TIMEOUT = 30.0


def _course_and_game(base_url: str, headers: dict) -> tuple[int, int]:
    r = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": f"Commit timing {uuid.uuid4().hex[:8]}", "semester": "Test"},
        headers=headers,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 201, r.text
    course_id = r.json()["id"]
    r = httpx.post(
        f"{base_url}/api/game/games",
        json={"course_id": course_id, "title": "Commit timing"},
        headers=headers,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 201, r.text
    return course_id, r.json()["id"]


def _create_room(base_url: str, headers: dict, course_id: int, game_id: int) -> dict:
    r = httpx.post(
        f"{base_url}/api/game/rooms",
        json={"course_id": course_id, "game_id": game_id},
        headers=headers,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 201, r.text
    return r.json()


def _delete_session(base_url: str, headers: dict, session_id: str) -> None:
    httpx.delete(f"{base_url}/api/game/sessions/{session_id}", headers=headers, timeout=_TIMEOUT)


def test_room_is_readable_immediately_after_creation(base_url, admin_token):
    headers = _admin_headers(admin_token)
    course_id, game_id = _course_and_game(base_url, headers)
    missing = 0
    # One kept-alive connection, like a browser: the GET follows the POST's response
    # within a millisecond or so, which is when an uncommitted room would 404.
    with httpx.Client(base_url=f"{base_url}/api", headers=headers, timeout=_TIMEOUT) as client:
        for _ in range(20):
            r = client.post("/game/rooms", json={"course_id": course_id, "game_id": game_id})
            assert r.status_code == 201, r.text
            room = r.json()
            try:
                missing += client.get(f"/game/rooms/{room['room_code']}").status_code != 200
            finally:
                client.delete(f"/game/sessions/{room['session_id']}")
    assert missing == 0, f"{missing} of 20 new rooms weren't readable straight away"


async def test_results_include_an_answer_reported_just_before(base_url, admin_token):
    headers = _admin_headers(admin_token)
    course_id, game_id = _course_and_game(base_url, headers)
    for i in range(10):
        r = httpx.post(
            f"{base_url}/api/game/games/{game_id}/questions",
            json={
                "type": "multiple_choice",
                "grading_type": "ACCURACY",
                "prompt": f"Question {i}",
                "config": {"options": ["Right", "Wrong"]},
                "answer_data": {"answer_points": [1, 0]},
                "points_value": 1,
            },
            headers=headers,
            timeout=_TIMEOUT,
        )
        assert r.status_code == 201, r.text
    room = _create_room(base_url, headers, course_id, game_id)
    host = TestSocketClient(base_url, admin_token, "host")
    player = TestSocketClient(base_url, create_guest_tokens(base_url, room["room_code"], 1)[0], "p")
    try:
        await host.connect()
        await host.emit("join_room", {"room_code": room["room_code"], "role": "HOST"})
        await host.wait_for("sync_state")
        await player.connect()
        await player.emit("join_room", {"room_code": room["room_code"], "role": "PLAYER"})
        await player.wait_for("sync_state")
        for i in range(10):
            await host.emit("host_advance", {})
            question = await player.wait_for("new_question")
            await host.wait_for("new_question")
            await player.emit(
                "submit_answer",
                {
                    "question_id": question["questionId"],
                    "answer_data": {"selectedIndex": 0},
                    "answer_time_ms": 100,
                },
            )
            await host.wait_for("answer_status")  # the host is told the answer arrived...
            await host.emit("host_advance", {})  # ...and shows results straight away
            host_results = await host.wait_for("question_results")
            mine = await player.wait_for("question_results")
            assert host_results["totalAnswered"] == 1, f"question {i + 1}"
            assert mine["yourPoints"] == 1, f"question {i + 1}"
    finally:
        await player.disconnect()
        await host.disconnect()
        _delete_session(base_url, headers, room["session_id"])
