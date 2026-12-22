"""
Structure rules for the image_labeling question type (T7, canvas;
docs/plans/image-labeling.md, "Validation").

    config      = {canvas_image_id, canvas_image_alt,
                   spots: [{id, x, y}, ...] (2-6, x/y normalized to the image),
                   labels: [{id, text}, ...] (n_spots..8, real + distractors)}
    answer_data = {correct: {spot_id: label_id, ...}}   # private

Pure: no DB. The image-key format and its alt are checked by
image_refs.validate_image_config; the spot spacing needs the image's stored
dimensions and is checked in the service layer (spot_spacing_error).
"""

from __future__ import annotations

import math
import re

from .image_refs import CONFIG_KEYS_BY_TYPE

TYPE = "image_labeling"
ID_RE = re.compile(r"^[a-z0-9]{6,12}$")
MIN_SPOTS, MAX_SPOTS = 2, 6
MAX_LABELS = 8
LABEL_MAX_LEN = 40
MIN_TIME_LIMIT_SECONDS = 20
# Spot centres at least 0.04 image-widths apart (~14 CSS px on a 360 px phone).
MIN_SPOT_GAP = 0.04


def _is_coordinate(value: object) -> bool:
    # bool is an int subclass, so it must be excluded explicitly.
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0 <= value <= 1
    )


def validate_image_labeling(
    config: dict, answer_data: dict, time_limit_seconds: int
) -> None:
    """Raise ValueError (a 422 through QuestionCreate) on the first problem."""
    allowed = CONFIG_KEYS_BY_TYPE[TYPE]
    foreign = sorted(set(config) - allowed)
    if foreign:
        raise ValueError(f"image_labeling config doesn't allow {foreign}")
    if config.get("canvas_image_id") is None:
        raise ValueError("image_labeling needs a canvas image ('canvas_image_id')")

    spots = config.get("spots")
    if not isinstance(spots, list) or not MIN_SPOTS <= len(spots) <= MAX_SPOTS:
        raise ValueError(f"'spots' must be a list of {MIN_SPOTS}-{MAX_SPOTS} spots")
    spot_ids: list[str] = []
    for n, spot in enumerate(spots, start=1):
        if not isinstance(spot, dict) or set(spot) != {"id", "x", "y"}:
            raise ValueError(f"spot {n} must have exactly 'id', 'x' and 'y'")
        if not isinstance(spot["id"], str) or not ID_RE.match(spot["id"]):
            raise ValueError(f"spot {n} has an invalid id")
        if not _is_coordinate(spot["x"]) or not _is_coordinate(spot["y"]):
            raise ValueError(f"spot {n} 'x' and 'y' must be numbers from 0 to 1")
        spot_ids.append(spot["id"])
    if len(set(spot_ids)) != len(spot_ids):
        raise ValueError("spot ids must be unique")

    labels = config.get("labels")
    if not isinstance(labels, list) or not len(spots) <= len(labels) <= MAX_LABELS:
        raise ValueError(
            f"'labels' must be a list of {len(spots)}-{MAX_LABELS} labels "
            "(one per spot plus optional distractors)"
        )
    label_ids: list[str] = []
    texts: set[str] = set()
    for n, label in enumerate(labels, start=1):
        if not isinstance(label, dict) or set(label) != {"id", "text"}:
            raise ValueError(f"label {n} must have exactly 'id' and 'text'")
        if not isinstance(label["id"], str) or not ID_RE.match(label["id"]):
            raise ValueError(f"label {n} has an invalid id")
        text = label["text"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"label {n} needs text")
        if len(text) > LABEL_MAX_LEN:
            raise ValueError(f"label {n} is over {LABEL_MAX_LEN} characters")
        key = text.strip().lower()
        if key in texts:
            raise ValueError(f"label '{text.strip()}' appears twice")
        texts.add(key)
        label_ids.append(label["id"])
    if len(set(label_ids)) != len(label_ids):
        raise ValueError("label ids must be unique")
    if set(label_ids) & set(spot_ids):
        raise ValueError("a label id can't also be a spot id")

    # The answer key is required under COMPLETENESS too: results still show it.
    if set(answer_data) != {"correct"} or not isinstance(answer_data["correct"], dict):
        raise ValueError(
            "image_labeling answer_data must be exactly {'correct': {...}}"
        )
    correct = answer_data["correct"]
    if set(correct) != set(spot_ids):
        raise ValueError("'correct' must name a label for exactly every spot")
    values = list(correct.values())
    if any(v not in label_ids for v in values):
        raise ValueError("'correct' may only use label ids from 'labels'")
    if len(set(values)) != len(values):
        raise ValueError("each spot needs a different label")

    if time_limit_seconds < MIN_TIME_LIMIT_SECONDS:
        raise ValueError(
            f"image_labeling needs at least {MIN_TIME_LIMIT_SECONDS} seconds"
        )


def spot_spacing_error(spots: list[dict], width: int, height: int) -> str | None:
    """
    The first pair of spots closer than MIN_SPOT_GAP, aspect-corrected:
    sqrt(dx² + (dy·h/w)²), in image-width units. None when every pair is fine.
    """
    ratio = height / width
    for i in range(len(spots)):
        for j in range(i + 1, len(spots)):
            dx = spots[i]["x"] - spots[j]["x"]
            dy = (spots[i]["y"] - spots[j]["y"]) * ratio
            if math.hypot(dx, dy) < MIN_SPOT_GAP:
                return (
                    f"spots {i + 1} and {j + 1} are too close together "
                    "to tell apart on a phone; move them further apart"
                )
    return None


def _known_ids(config: dict) -> tuple[set[str], set[str]]:
    spots = config.get("spots") if isinstance(config, dict) else None
    labels = config.get("labels") if isinstance(config, dict) else None
    return (
        {s["id"] for s in spots or [] if isinstance(s, dict) and "id" in s},
        {lb["id"] for lb in labels or [] if isinstance(lb, dict) and "id" in lb},
    )


def answer_reveal(config: dict, answer_data: dict, grading_type: str) -> dict:
    """
    The correct-answer reveal sent at results time: {spot_id: label_id}. Safe to
    send then, because config already holds the label texts. Ids no longer in
    the current config (an edited question) are dropped.

    Under COMPLETENESS the type stays "completeness" (clients show their usual
    "answer recorded" message) but the mapping is still included, so the host
    can show each spot's intended label.
    """
    spot_ids, label_ids = _known_ids(config)
    correct = (answer_data or {}).get("correct") or {}
    mapping = {
        sid: lid for sid, lid in correct.items() if sid in spot_ids and lid in label_ids
    }
    kind = "completeness" if grading_type == "COMPLETENESS" else TYPE
    return {"type": kind, "correct": mapping}


def distribution_keys(config: dict, placements: object) -> list[str]:
    """
    One "<spot_id>:<label_id>" key per placement, skipping ids no longer in the
    current config, so summaries of an edited question never count or raise on
    an orphaned placement.
    """
    if not isinstance(placements, dict):
        return []
    spot_ids, label_ids = _known_ids(config)
    return [
        f"{sid}:{lid}"
        for sid, lid in placements.items()
        if sid in spot_ids and lid in label_ids
    ]
