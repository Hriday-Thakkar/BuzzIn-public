"""
Integration tests for T4 MR2's host-scoped endpoints (docs/plans/host-admin-restructure.md).

Covers exactly the cases the MR2 spec calls out:
  - game creation requires course_id
  - a host can't create/edit/delete a game outside their own course access
  - create_room rejects a game/course mismatch
  - JSON import via ?course_id= round-trips an unmodified version-1 sample game file
  - an ADMIN calling the new host list endpoints sees the full dataset, not an empty one
  - editing/deleting a game, or one of its questions (including reorder), returns 409
    while that game has a LOBBY/IN_PROGRESS session -- for both a HOST and an ADMIN caller
  - the report_service escaping audit: a question prompt with disallowed HTML never
    reaches the host-facing report unescaped
"""
from __future__ import annotations

import json
import pathlib

import httpx
import pytest

from .conftest import _admin_headers, create_room

_REPO_ROOT = pathlib.Path(__file__).parent.parent.parent
_SAMPLE_GAME = _REPO_ROOT / "sample_games" / "cs_first_day.json"


def _host_headers(host_setup: dict) -> dict:
    return {"Authorization": f"Bearer {host_setup['token']}"}


# ---------------------------------------------------------------------------
# Game creation requires course_id
# ---------------------------------------------------------------------------


def test_create_game_requires_course_id(base_url, host_setup):
    r = httpx.post(
        f"{base_url}/api/game/games",
        json={"title": "No course"},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# A host can't create/edit/delete a game outside their own course access
# ---------------------------------------------------------------------------


def test_host_cannot_create_game_outside_own_course_access(base_url, admin_token, host_setup):
    # A second course the host has no access to.
    r = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": "Other Course", "semester": "Test"},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    other_course_id = r.json()["id"]

    r = httpx.post(
        f"{base_url}/api/game/games",
        json={"course_id": other_course_id, "title": "Should not be allowed"},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 403, r.text


def test_host_cannot_edit_or_delete_game_outside_own_course_access(
    base_url, admin_token, host_setup
):
    # A game that belongs to a course the host has no access to.
    r = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": "Other Course 2", "semester": "Test"},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    other_course_id = r.json()["id"]

    r = httpx.post(
        f"{base_url}/api/admin/games",
        json={"course_id": other_course_id, "title": "Not the host's game"},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    other_game_id = r.json()["id"]

    r = httpx.put(
        f"{base_url}/api/game/games/{other_game_id}",
        json={"title": "Hijacked"},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 403, r.text

    r = httpx.delete(
        f"{base_url}/api/game/games/{other_game_id}",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# create_room rejects a game/course mismatch
# ---------------------------------------------------------------------------


def test_create_room_rejects_game_course_mismatch(base_url, admin_token):
    r = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": "Course A", "semester": "Test"},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    course_a = r.json()["id"]
    r = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": "Course B", "semester": "Test"},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    course_b = r.json()["id"]

    r = httpx.post(
        f"{base_url}/api/admin/games",
        json={"course_id": course_a, "title": "Game under A"},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    game_under_a = r.json()["id"]

    # Game belongs to course A, but the room is requested under course B.
    r = httpx.post(
        f"{base_url}/api/game/rooms",
        json={"game_id": game_under_a, "course_id": course_b},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# JSON import round-trips an unmodified version-1 sample game file
# ---------------------------------------------------------------------------


def test_import_game_round_trips_sample_file(base_url, host_setup):
    assert _SAMPLE_GAME.exists(), f"Expected sample file at {_SAMPLE_GAME}"
    raw = _SAMPLE_GAME.read_bytes()
    bundle = json.loads(raw)
    assert "course_id" not in bundle.get("game", {}), (
        "Sanity check: the sample file must NOT carry a course_id, "
        "the exact thing this test is confirming stays importable."
    )

    r = httpx.post(
        f"{base_url}/api/game/games/import",
        params={"course_id": host_setup["course_id"]},
        files={"file": (_SAMPLE_GAME.name, raw, "application/json")},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    game_id = r.json()["game_id"]

    r = httpx.get(
        f"{base_url}/api/game/games/{game_id}",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 200, r.text
    assert r.json()["course_id"] == host_setup["course_id"]
    assert r.json()["title"] == bundle["game"]["title"]

    r = httpx.get(
        f"{base_url}/api/game/games/{game_id}/questions",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 200, r.text
    assert len(r.json()) == len(bundle["questions"])

    httpx.delete(
        f"{base_url}/api/game/games/{game_id}",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )


# ---------------------------------------------------------------------------
# ADMIN sees the full dataset on the new host list endpoints, not an empty one
# ---------------------------------------------------------------------------


def test_admin_sees_full_dataset_on_host_list_endpoints(base_url, admin_token, host_setup):
    # A game under the host's course, created by the host (not the admin).
    r = httpx.post(
        f"{base_url}/api/game/games",
        json={"course_id": host_setup["course_id"], "title": "Host-created game"},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    game_id = r.json()["id"]

    # Opened with the HOST's own token, so the session's host_user_id is the
    # host, not the admin -- otherwise "ADMIN sees it" would be trivially
    # true just because the admin opened it.
    room_code = create_room(base_url, host_setup["token"], host_setup["course_id"], game_id)

    r = httpx.get(
        f"{base_url}/api/game/my-courses", headers=_admin_headers(admin_token), timeout=10.0
    )
    assert r.status_code == 200
    assert any(c["id"] == host_setup["course_id"] for c in r.json()), (
        "ADMIN must see a course it has no explicit HOST grant on"
    )

    r = httpx.get(
        f"{base_url}/api/game/my-games", headers=_admin_headers(admin_token), timeout=10.0
    )
    assert r.status_code == 200
    assert any(g["id"] == game_id for g in r.json()), (
        "ADMIN must see a game it didn't create and has no explicit access to"
    )

    r = httpx.get(
        f"{base_url}/api/game/my-sessions", headers=_admin_headers(admin_token), timeout=10.0
    )
    assert r.status_code == 200
    matching = [s for s in r.json() if s["room_code"] == room_code]
    assert matching, "ADMIN must see a session hosted by someone else, not just its own"

    httpx.delete(
        f"{base_url}/api/game/sessions/{matching[0]['session_id']}",
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    httpx.delete(
        f"{base_url}/api/game/games/{game_id}", headers=_admin_headers(admin_token), timeout=10.0
    )


# ---------------------------------------------------------------------------
# 409 while the game has a LOBBY/IN_PROGRESS session -- HOST and ADMIN both
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("caller", ["host", "admin"])
def test_edit_delete_reorder_409_while_session_live(
    base_url, admin_token, host_setup, caller
):
    r = httpx.post(
        f"{base_url}/api/game/games",
        json={"course_id": host_setup["course_id"], "title": "Live game"},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    game_id = r.json()["id"]

    r = httpx.post(
        f"{base_url}/api/game/games/{game_id}/questions",
        json={
            "type": "true_false",
            "grading_type": "COMPLETENESS",
            "prompt": "Q1",
        },
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    question_id = r.json()["id"]

    # Opening a room puts the session in LOBBY, which the guard already covers.
    room_code = create_room(base_url, admin_token, host_setup["course_id"], game_id)

    headers = (
        _host_headers(host_setup) if caller == "host" else _admin_headers(admin_token)
    )

    r = httpx.put(
        f"{base_url}/api/game/games/{game_id}",
        json={"title": "Edited while live"},
        headers=headers,
        timeout=10.0,
    )
    assert r.status_code == 409, r.text

    r = httpx.put(
        f"{base_url}/api/game/games/{game_id}/questions/{question_id}",
        json={"prompt": "Edited while live"},
        headers=headers,
        timeout=10.0,
    )
    assert r.status_code == 409, r.text

    r = httpx.post(
        f"{base_url}/api/game/games/{game_id}/questions/reorder",
        json={"order": [question_id]},
        headers=headers,
        timeout=10.0,
    )
    assert r.status_code == 409, r.text

    r = httpx.delete(
        f"{base_url}/api/game/games/{game_id}/questions/{question_id}",
        headers=headers,
        timeout=10.0,
    )
    assert r.status_code == 409, r.text

    r = httpx.delete(f"{base_url}/api/game/games/{game_id}", headers=headers, timeout=10.0)
    assert r.status_code == 409, r.text

    # Cleanup: end the session, then delete for real.
    r = httpx.get(
        f"{base_url}/api/game/rooms/{room_code}",
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    session_id = r.json()["session_id"]
    httpx.delete(
        f"{base_url}/api/game/sessions/{session_id}",
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    httpx.delete(
        f"{base_url}/api/game/games/{game_id}", headers=_admin_headers(admin_token), timeout=10.0
    )


# ---------------------------------------------------------------------------
# GET /game/courses/{id}/games -- discovered necessary during MR3 (the Host
# frontend's course-scoped GamesPage): my-games has no course_id in its
# response to filter on, so this is the actual list source for that page.
# ---------------------------------------------------------------------------


def test_games_for_course_scoped_and_access_controlled(base_url, admin_token, host_setup):
    r = httpx.post(
        f"{base_url}/api/game/games",
        json={"course_id": host_setup["course_id"], "title": "In-course game"},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    game_id = r.json()["id"]

    r = httpx.get(
        f"{base_url}/api/game/courses/{host_setup['course_id']}/games",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 200, r.text
    assert [g["id"] for g in r.json()] == [game_id]

    r = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": "No Access Course 2", "semester": "Test"},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    other_course_id = r.json()["id"]
    r = httpx.get(
        f"{base_url}/api/game/courses/{other_course_id}/games",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 403, r.text

    httpx.delete(
        f"{base_url}/api/game/games/{game_id}", headers=_host_headers(host_setup), timeout=10.0
    )


# ---------------------------------------------------------------------------
# Roster management: a host can manage their own course's roster, and
# cannot touch a course they have no HOST access to.
# ---------------------------------------------------------------------------


def test_host_roster_import_list_and_patch_own_course(base_url, host_setup):
    r = httpx.post(
        f"{base_url}/api/game/courses/{host_setup['course_id']}/roster/import",
        json={
            "rows": [
                {"netid": "abc123", "full_name": "Alice Example", "email": "alice@wisc.edu"}
            ]
        },
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1

    r = httpx.get(
        f"{base_url}/api/game/courses/{host_setup['course_id']}/roster",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 200, r.text
    entries = r.json()
    assert len(entries) == 1
    assert entries[0]["netid"] == "abc123"
    roster_id = entries[0]["id"]

    r = httpx.patch(
        f"{base_url}/api/game/courses/{host_setup['course_id']}/roster/{roster_id}",
        json={"is_active": False},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 200, r.text
    assert r.json()["is_active"] is False


def test_host_roster_endpoints_reject_course_without_access(base_url, admin_token, host_setup):
    r = httpx.post(
        f"{base_url}/api/admin/courses",
        json={"name": "No Access Course", "semester": "Test"},
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    other_course_id = r.json()["id"]

    r = httpx.get(
        f"{base_url}/api/game/courses/{other_course_id}/roster",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 403, r.text

    r = httpx.post(
        f"{base_url}/api/game/courses/{other_course_id}/roster/import",
        json={"rows": [{"netid": "x", "full_name": "X", "email": "x@wisc.edu"}]},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# report_service escaping audit: a disallowed-HTML prompt never reaches the
# host-facing report unescaped (see the "Security check" in the MR2 spec).
# ---------------------------------------------------------------------------


def test_host_session_report_never_contains_raw_script_tag(base_url, admin_token, host_setup):
    r = httpx.post(
        f"{base_url}/api/game/games",
        json={"course_id": host_setup["course_id"], "title": "XSS probe game"},
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    game_id = r.json()["id"]

    malicious_prompt = "<script>alert(1)</script>What is 2+2?"
    r = httpx.post(
        f"{base_url}/api/game/games/{game_id}/questions",
        json={
            "type": "true_false",
            "grading_type": "COMPLETENESS",
            "prompt": malicious_prompt,
        },
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 201, r.text
    # bleach must have already stripped the <script> tag at write time.
    assert "<script>" not in r.json()["prompt"]

    # Opened with the host's own token, so the host actually owns this
    # session and is allowed to download its report.
    room_code = create_room(base_url, host_setup["token"], host_setup["course_id"], game_id)
    r = httpx.get(
        f"{base_url}/api/game/rooms/{room_code}",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    session_id = r.json()["session_id"]

    r = httpx.get(
        f"{base_url}/api/game/sessions/{session_id}/report",
        headers=_host_headers(host_setup),
        timeout=10.0,
    )
    assert r.status_code == 200, r.text
    assert "<script>" not in r.text

    httpx.delete(
        f"{base_url}/api/game/sessions/{session_id}",
        headers=_admin_headers(admin_token),
        timeout=10.0,
    )
    httpx.delete(
        f"{base_url}/api/game/games/{game_id}", headers=_admin_headers(admin_token), timeout=10.0
    )
