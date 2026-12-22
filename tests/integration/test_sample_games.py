"""
Every game file under sample_games/ imports cleanly into the running application (T6 / R6),
through both the host route and the admin route, and exports back with the same questions.

The v2 file carries an embedded image, so it also proves the bundle's image survives a
round trip. This runs over every file in the folder, so a game added later is covered too.
"""
from __future__ import annotations

import json
import pathlib

import httpx
import pytest

from .conftest import _admin_headers

SAMPLES = pathlib.Path(__file__).resolve().parents[2] / "sample_games"
FILES = sorted(SAMPLES.glob("*.json"))
_TIMEOUT = 30.0
ROUTES = ["/api/game/games/import", "/api/admin/games/import"]


@pytest.mark.parametrize("route", ROUTES, ids=["host_route", "admin_route"])
@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_sample_game_imports_and_round_trips(base_url, admin_token, host_setup, path, route):
    raw = path.read_bytes()
    source = json.loads(raw)
    headers = _admin_headers(admin_token)

    r = httpx.post(
        f"{base_url}{route}",
        params={"course_id": host_setup["course_id"]},
        files={"file": (path.name, raw, "application/json")},
        headers=headers,
        timeout=_TIMEOUT,
    )
    assert r.status_code == 201, f"{path.name} failed to import: {r.text}"
    game_id = r.json()["game_id"]
    try:
        stored = httpx.get(
            f"{base_url}/api/game/games/{game_id}/questions", headers=headers, timeout=_TIMEOUT
        ).json()
        assert [q["type"] for q in stored] == [q["type"] for q in source["questions"]]
        assert [q["grading_type"] for q in stored] == [q["grading_type"] for q in source["questions"]]

        exported = httpx.get(
            f"{base_url}/api/game/games/{game_id}/export", headers=headers, timeout=_TIMEOUT
        ).json()
        assert len(exported["questions"]) == len(source["questions"])
        for before, after in zip(source["questions"], exported["questions"]):
            assert before["prompt"] == after["prompt"]
            assert before["answer_data"] == after["answer_data"]
        # An embedded image survives the round trip (a v1 file has none).
        assert len(exported["images"]) == len(source.get("images", {}))
    finally:
        httpx.delete(f"{base_url}/api/admin/games/{game_id}", headers=headers, timeout=_TIMEOUT)
