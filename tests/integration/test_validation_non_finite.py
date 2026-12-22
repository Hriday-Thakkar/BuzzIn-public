"""
A non-finite number (NaN, Infinity) in a request body that fails validation must be
a 422, not a 500.

Python's `json` accepts the literals NaN / Infinity by default, so a hostile client
can send them. When the body then fails validation, the 422 handler echoes the
offending `input` back in `detail`, and JSONResponse refuses to render a non-finite
float (`allow_nan=False`): the client got an opaque 500 instead of a 422.

Uses an existing question type, so it exercises the shared handler and not any one
type's rules.
"""
from __future__ import annotations

import json

import httpx
import pytest

from .conftest import _admin_headers

_TIMEOUT = 10.0


def _post_raw(base_url: str, token: str, game_id: int, payload: dict) -> httpx.Response:
    # json.dumps, not httpx's json=: httpx refuses to encode NaN/Infinity, which is
    # exactly the hostile input under test.
    return httpx.post(
        f"{base_url}/api/admin/games/{game_id}/questions",
        content=json.dumps(payload),
        headers={**_admin_headers(token), "Content-Type": "application/json"},
        timeout=_TIMEOUT,
    )


@pytest.mark.parametrize(
    "bad", [float("nan"), float("inf"), float("-inf")], ids=["NaN", "Infinity", "-Infinity"]
)
def test_a_non_finite_number_in_an_invalid_body_is_a_422_not_a_500(
    base_url, admin_token, game_setup, bad
):
    payload = {
        "type": "multi_select",
        "grading_type": "ACCURACY",
        "prompt": "Pick the right ones",
        "config": {"options": ["a", "b"]},
        # One option too few in answer_points, so validation fails and echoes the input.
        "answer_data": {"answer_points": [bad]},
        "points_value": 1,
    }
    r = _post_raw(base_url, admin_token, game_setup["game_id"], payload)
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["error"] == "VALIDATION_ERROR"
    assert body["detail"], "the 422 must still say what was wrong"


def test_a_valid_question_with_ordinary_numbers_is_unaffected(
    base_url, admin_token, game_setup
):
    payload = {
        "type": "multi_select",
        "grading_type": "ACCURACY",
        "prompt": "Pick the right ones",
        "config": {"options": ["a", "b"]},
        "answer_data": {"answer_points": [1, 0]},
        "points_value": 1,
    }
    r = _post_raw(base_url, admin_token, game_setup["game_id"], payload)
    assert r.status_code == 201, r.text
