"""
The one canonical definition of which question `config` keys hold image IDs
(T8, docs/plans/image-support.md §13). Shape validation, the service checks, the
delete scan, export and the report all read it, so they always agree.

This module is imported by `schemas/`, so it must stay free of DB and service
imports (schemas never import services).

**Adding a question type** (T7): add it to `CONFIG_KEYS_BY_TYPE`, and to the
`allowed_types` of every image key it may use. A type missing from
`prompt_image_id.allowed_types` gets a 422 for any prompt image.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Lowercase canonical UUIDv4 only. images.id uses MySQL's case-insensitive
# collation, so an uppercase reference would resolve in SQL but be missed by the
# exact-match Python reference scan, letting a used image be deleted (§6).
UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

ALT_MAX_LEN = 255


@dataclass(frozen=True)
class ImageKeySpec:
    kind: str  # "single" (one id or None) | "list" (list of id-or-None)
    allowed_types: frozenset[str]
    # True for keys whose answers are tied to the image's shape (T7's canvas):
    # replace then refuses an aspect-ratio change over 1% (§8).
    locks_dimensions: bool = False
    alt_key: str | None = None  # only for kind "single"


IMAGE_CONFIG_KEYS: dict[str, ImageKeySpec] = {
    # Every type except image_labeling (T7), whose canvas image is already on the
    # projector (docs/plans/image-labeling.md, Validation, D4).
    "prompt_image_id": ImageKeySpec(
        kind="single",
        allowed_types=frozenset(
            {
                "multiple_choice",
                "true_false",
                "fill_in_the_blank",
                "multi_select",
                "numeric_estimate",
            }
        ),
        alt_key="prompt_image_alt",
    ),
    # Parallel to config.options; option text is the label, so no alt key (§9).
    "option_image_ids": ImageKeySpec(
        kind="list", allowed_types=frozenset({"multiple_choice", "multi_select"})
    ),
    # The image_labeling board (T7, docs/plans/image-labeling.md). Spots are stored
    # relative to the image, so a replace may not change its aspect ratio.
    "canvas_image_id": ImageKeySpec(
        kind="single",
        allowed_types=frozenset({"image_labeling"}),
        locks_dimensions=True,
        alt_key="canvas_image_alt",
    ),
}

# Derived, never hand-maintained: {"prompt_image_alt", "canvas_image_alt"}.
IMAGE_COMPANION_KEYS: frozenset[str] = frozenset(
    spec.alt_key for spec in IMAGE_CONFIG_KEYS.values() if spec.alt_key
)

# The config keys each type uses. Editors drop keys outside this set on a type
# change (§12). The server rejects keys outside it only for types that opt in
# (T7's image_labeling), so stored questions with a stray key keep working.
_PROMPT_IMAGE_KEYS = frozenset({"prompt_image_id", "prompt_image_alt"})
CONFIG_KEYS_BY_TYPE: dict[str, frozenset[str]] = {
    "multiple_choice": frozenset({"options", "option_image_ids"}) | _PROMPT_IMAGE_KEYS,
    "multi_select": frozenset({"options", "option_image_ids"}) | _PROMPT_IMAGE_KEYS,
    "fill_in_the_blank": frozenset({"maxLength"}) | _PROMPT_IMAGE_KEYS,
    "true_false": _PROMPT_IMAGE_KEYS,
    # Opts in to rejecting other keys (T7, docs/plans/numeric-estimate.md): the
    # config is public, so a secret placed in it must be a 422.
    "numeric_estimate": frozenset({"min", "max", "unit"}) | _PROMPT_IMAGE_KEYS,
    "image_labeling": frozenset(
        {"canvas_image_id", "canvas_image_alt", "spots", "labels"}
    ),
}


def _is_image_id(value: object) -> bool:
    return isinstance(value, str) and bool(UUID_RE.match(value))


def validate_image_config(question_type: str, config: dict) -> None:
    """
    The image shape rules for a question config (§9). Raises ValueError, which
    QuestionCreate turns into a 422. Existence and course checks need the DB and
    live in image_service.assert_images_usable.
    """
    # Unknown image-like keys, snake_case or camelCase (prompt_imageid, promptImageId).
    for key in config:
        norm = key.lower().replace("_", "").replace("-", "")
        if ("imageid" in norm or "imagealt" in norm) and (
            key not in IMAGE_CONFIG_KEYS and key not in IMAGE_COMPANION_KEYS
        ):
            raise ValueError(f"unknown image key '{key}' in config")

    for key, spec in IMAGE_CONFIG_KEYS.items():
        if key not in config:
            continue
        if question_type not in spec.allowed_types:
            raise ValueError(f"'{key}' is not allowed on {question_type} questions")
        value = config[key]
        if spec.kind == "single":
            if value is not None and not _is_image_id(value):
                raise ValueError(f"'{key}' must be a lowercase image id or null")
        else:
            if not isinstance(value, list):
                raise ValueError(f"'{key}' must be a list")
            if any(v is not None and not _is_image_id(v) for v in value):
                raise ValueError(f"'{key}' entries must be lowercase image ids or null")

    # Alt text: required with a non-null image, absent otherwise.
    for key, spec in IMAGE_CONFIG_KEYS.items():
        if spec.alt_key is None:
            continue
        if config.get(key) is not None:
            alt = config.get(spec.alt_key)
            if not isinstance(alt, str) or not alt.strip():
                raise ValueError(f"'{spec.alt_key}' is required when '{key}' is set")
            if len(alt) > ALT_MAX_LEN:
                raise ValueError(
                    f"'{spec.alt_key}' must be at most {ALT_MAX_LEN} characters"
                )
        elif spec.alt_key in config:
            raise ValueError(f"'{spec.alt_key}' must be removed when '{key}' isn't set")

    if "option_image_ids" in config:
        options = config.get("options")
        if not isinstance(options, list) or len(config["option_image_ids"]) != len(
            options
        ):
            raise ValueError("'option_image_ids' must be the same length as 'options'")
