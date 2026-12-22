"""
Unit tests for the replace aspect-ratio lock (docs/plans/image-support.md §8 step
4): an image used under a `locks_dimensions` key (T7's canvas) can't be replaced
by one whose aspect ratio differs by more than 1%. No key sets it until T7, so the
tests register a temporary one. Run from the repo root with
`PYTHONPATH=backend python -m pytest tests/unit -q`.
"""
from __future__ import annotations

import pytest

from app.common.exceptions import ConflictError
from app.schemas.image_refs import IMAGE_CONFIG_KEYS, ImageKeySpec
from app.services.image_service import _assert_aspect_kept


@pytest.fixture(autouse=True)
def canvas_key(monkeypatch):
    monkeypatch.setitem(
        IMAGE_CONFIG_KEYS,
        "test_canvas_image_id",
        ImageKeySpec(kind="single", allowed_types=frozenset(), locks_dimensions=True),
    )


def _ref(key: str) -> tuple:
    # (game_id, game_title, question_id, order_index, key), as find_references returns
    return (1, "Game", 10, 0, key)


def test_same_ratio_at_a_higher_resolution_is_allowed():
    _assert_aspect_kept("img", [_ref("test_canvas_image_id")], (800, 600), (1600, 1200))


def test_ratio_change_within_one_percent_is_allowed():
    # 800/600 = 1.3333; 1210/900 = 1.3444 (0.8% off)
    _assert_aspect_kept("img", [_ref("test_canvas_image_id")], (800, 600), (1210, 900))


def test_ratio_change_over_one_percent_is_409():
    with pytest.raises(ConflictError) as excinfo:
        _assert_aspect_kept("img", [_ref("test_canvas_image_id")], (800, 600), (800, 800))
    assert "canvas" in excinfo.value.message


def test_keys_without_the_lock_allow_any_shape():
    _assert_aspect_kept("img", [_ref("prompt_image_id")], (800, 600), (100, 900))


def test_one_locked_reference_is_enough():
    refs = [_ref("prompt_image_id"), _ref("test_canvas_image_id")]
    with pytest.raises(ConflictError):
        _assert_aspect_kept("img", refs, (800, 600), (600, 800))
