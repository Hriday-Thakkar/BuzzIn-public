from __future__ import annotations

import base64
import binascii
import copy
import json
import random
import secrets
import uuid
from datetime import datetime, timezone

import bleach
import structlog
from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from rapidfuzz.distance import Levenshtein
from redis.asyncio import Redis
from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from ..common.exceptions import (
    BuzzerError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from ..models.course import Course, CourseRoster, UserCourseAccess
from ..models.game import Game, Question
from ..models.image import Image
from ..models.session import GameSession, SessionScore
from ..models.user import User
from ..schemas.admin import GameCreate, QuestionCreate, QuestionUpdate
from ..schemas.game import ScoreResult
from ..schemas import image_labeling, numeric_estimate
from ..schemas.image_labeling import TYPE as IMAGE_LABELING
from ..schemas.numeric_estimate import TYPE as NUMERIC_ESTIMATE
from ..schemas.image_labeling import spot_spacing_error
from ..schemas.image_refs import IMAGE_COMPANION_KEYS, IMAGE_CONFIG_KEYS
from . import image_service
from . import state_service as state

logger = structlog.get_logger()

# Character set from spec: unambiguous alphanumeric (no 0/O/1/I/L)
_ROOM_CHARSET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
_MAX_CODE_ATTEMPTS = 5

# Question prompts allow limited inline formatting; everything else is
# stripped. report_service.py relies on every Question.prompt in the
# database having already passed through this exact sanitization -- it
# embeds the prompt as raw HTML (not html.escape'd) on the assumption that
# bleach already removed anything dangerous. See the T4 host/admin
# restructure design doc's "Security check before ship" section.
_PROMPT_TAGS = ["b", "i", "br", "u"]

# Exports are always v2 (images embedded, T8); imports accept v1 and v2.
GAME_BUNDLE_VERSION = 2


def _sanitize_prompt(prompt: str) -> str:
    return bleach.clean(prompt, tags=_PROMPT_TAGS, attributes={}, strip=True)


# ---------------------------------------------------------------------------
# image_labeling (T7, docs/plans/image-labeling.md)
# ---------------------------------------------------------------------------

_shuffler = random.SystemRandom()


def _shuffled_labels(config: dict) -> dict:
    """
    A copy of an image_labeling config with its labels in a fresh random order.
    `config` is broadcast to every player, so labels must never be stored in spot
    order: that would reveal the answer. Applied on every save.
    """
    labels = list(config["labels"])
    _shuffler.shuffle(labels)
    return {**config, "labels": labels}


def _spacing_validation_error(message: str) -> RequestValidationError:
    # The same 422 VALIDATION_ERROR body as the schema rules.
    return RequestValidationError(
        [{"type": "value_error", "loc": ["body", "config", "spots"], "msg": message}]
    )


async def _check_spot_spacing(db: AsyncSession, config: dict) -> None:
    width, height = await image_service.get_dimensions(db, config["canvas_image_id"])
    message = spot_spacing_error(config["spots"], width, height)
    if message:
        raise _spacing_validation_error(message)


# ---------------------------------------------------------------------------
# Room code generation
# ---------------------------------------------------------------------------


async def generate_room_code(redis: Redis) -> str:
    for _ in range(_MAX_CODE_ATTEMPTS):
        code = "".join(secrets.choice(_ROOM_CHARSET) for _ in range(6))
        if not await redis.exists(f"room:{code}"):
            return code
    raise ConflictError("Could not generate a unique room code — try again")


# ---------------------------------------------------------------------------
# Access validation helpers
# ---------------------------------------------------------------------------


async def assert_host_can_use_course(
    db: AsyncSession, user: User, course_id: int
) -> None:
    """Admin can use any course; USER must have HOST role in user_course_access."""
    if user.role == "ADMIN":
        course = await db.get(Course, course_id)
        if not course:
            raise NotFoundError(f"Course {course_id} not found")
        return

    result = await db.execute(
        select(UserCourseAccess).where(
            UserCourseAccess.user_id == user.id,
            UserCourseAccess.course_id == course_id,
            UserCourseAccess.role == "HOST",
        )
    )
    if not result.scalar_one_or_none():
        raise ForbiddenError("You do not have HOST access to this course")


async def assert_host_can_use_game(db: AsyncSession, user: User, game_id: int) -> None:
    """
    Admin can use any game; USER must have HOST access to the game's course.

    Redefined from the pre-course-scoping meaning ("has an explicit
    user_game_access row for this exact game") -- games now belong to
    exactly one course, so access is derived transitively through course
    membership rather than granted per game. See
    docs/plans/host-admin-restructure.md.
    """
    game = await db.get(Game, game_id)
    if not game:
        raise NotFoundError(f"Game {game_id} not found")

    if user.role == "ADMIN":
        return

    result = await db.execute(
        select(UserCourseAccess).where(
            UserCourseAccess.user_id == user.id,
            UserCourseAccess.course_id == game.course_id,
            UserCourseAccess.role == "HOST",
        )
    )
    if not result.scalar_one_or_none():
        raise ForbiddenError("You do not have access to this game")


# ---------------------------------------------------------------------------
# Live-session concurrency guard (MR2 -- T4)
# ---------------------------------------------------------------------------


async def assert_game_not_live(db: AsyncSession, game_id: int) -> None:
    """
    Reject edit/delete of a game, or edit/delete/reorder of one of its
    questions, while the game has any LOBBY/IN_PROGRESS session.

    Course-HOST access now implies access to every game in that course, so
    one host could otherwise edit or delete a game -- or pull a question out
    from under it -- that a *different* co-host currently has live in a
    room. This guard applies to every caller, including ADMIN; it is
    deliberately not part of the existing ADMIN-bypass pattern used by the
    assert_host_can_use_* helpers above. See
    docs/plans/host-admin-restructure.md.
    """
    result = await db.execute(
        select(GameSession.id)
        .where(
            GameSession.game_id == game_id,
            GameSession.status.in_(("LOBBY", "IN_PROGRESS")),
        )
        .limit(1)
    )
    if result.scalar_one_or_none() is not None:
        raise ConflictError(
            "This game has a live session in progress — stop or complete it before editing"
        )


# ---------------------------------------------------------------------------
# Game CRUD (shared by routers/admin.py and routers/game.py -- MR2, T4)
# ---------------------------------------------------------------------------


async def create_game(
    db: AsyncSession,
    user: User,
    course_id: int,
    title: str,
    description: str,
    max_players: int,
) -> Game:
    await assert_host_can_use_course(db, user, course_id)
    game = Game(
        course_id=course_id,
        title=title,
        description=description,
        max_players=max_players,
    )
    db.add(game)
    await db.flush()
    await db.refresh(game)
    await db.commit()
    logger.info(
        "game_created",
        game_id=game.id,
        title=title,
        course_id=course_id,
        created_by=user.id,
    )
    return game


async def update_game(
    db: AsyncSession,
    user: User,
    game_id: int,
    title: str | None,
    description: str | None,
    max_players: int | None,
) -> Game:
    await assert_host_can_use_game(db, user, game_id)
    await assert_game_not_live(db, game_id)
    game = await db.get(Game, game_id)
    if title is not None:
        game.title = title
    if description is not None:
        game.description = description
    if max_players is not None:
        game.max_players = max_players
    return game


async def delete_game(db: AsyncSession, user: User, game_id: int, redis: Redis) -> None:
    await assert_host_can_use_game(db, user, game_id)
    await assert_game_not_live(db, game_id)
    game = await db.get(Game, game_id)
    # Nullify game_sessions references before delete -- game_sessions.game_id is
    # NOT NULL so SQLAlchemy's default SET-NULL cascade would fail without this.
    # COMPLETED/ABANDONED sessions are still hard-deleted here, same as before
    # this extraction; redesigning that cascade is explicitly out of scope for
    # T4 (see docs/plans/host-admin-restructure.md).
    sessions = (
        await db.execute(
            select(GameSession.id, GameSession.room_code).where(
                GameSession.game_id == game_id
            )
        )
    ).all()
    session_ids = [s.id for s in sessions]
    if session_ids:
        await db.execute(
            sa_delete(SessionScore).where(SessionScore.session_id.in_(session_ids))
        )
    await db.execute(sa_delete(GameSession).where(GameSession.game_id == game_id))
    await db.delete(game)
    # complete_game leaves a finished room's Redis state to expire on its own (90
    # min), and every such room still counts toward MAX_ROOMS and still answers the
    # public ping. Once its session row is gone nothing else will ever clean it up,
    # so wipe it here. Done last: if Redis fails the request errors and get_db rolls
    # the deletes back, so a retry starts from a consistent state.
    for s in sessions:
        await state.delete_room_state(redis, s.room_code, s.id)
    logger.info("game_deleted", game_id=game_id, deleted_by=user.id)


# ---------------------------------------------------------------------------
# Question CRUD (shared by routers/admin.py and routers/game.py -- MR2, T4)
# ---------------------------------------------------------------------------


async def create_question(
    db: AsyncSession, user: User, game_id: int, body: QuestionCreate
) -> Question:
    await assert_host_can_use_game(db, user, game_id)
    game = await db.get(Game, game_id)
    # T8: every image the config references must be in this game's course.
    await image_service.assert_images_usable(
        db, game.course_id, image_service.image_ids_in_config(body.config)
    )
    config = body.config
    if body.type == IMAGE_LABELING:
        await _check_spot_spacing(db, config)
        config = _shuffled_labels(config)

    clean_prompt = _sanitize_prompt(body.prompt)

    if body.order_index is None:
        result = await db.execute(
            select(Question.order_index)
            .where(Question.game_id == game_id)
            .order_by(Question.order_index.desc())
            .limit(1)
        )
        max_idx = result.scalar_one_or_none()
        order_index = (max_idx + 1) if max_idx is not None else 0
    else:
        order_index = body.order_index

    question = Question(
        game_id=game_id,
        type=body.type,
        grading_type=body.grading_type,
        prompt=clean_prompt,
        config=config,
        answer_data=body.answer_data,
        time_limit_seconds=body.time_limit_seconds,
        points_value=body.points_value,
        order_index=order_index,
    )
    db.add(question)
    await db.flush()
    await db.refresh(question)
    await db.commit()
    return question


# The stored fields update_question re-validates. Never the whole ORM row:
# QuestionCreate has extra="forbid", so id/game_id/created_at would 422 every update.
_QUESTION_FIELDS = (
    "type",
    "grading_type",
    "prompt",
    "config",
    "answer_data",
    "time_limit_seconds",
    "points_value",
    "order_index",
)


async def update_question(
    db: AsyncSession, user: User, game_id: int, question_id: int, body: QuestionUpdate
) -> Question:
    await assert_host_can_use_game(db, user, game_id)
    await assert_game_not_live(db, game_id)

    result = await db.execute(
        select(Question).where(Question.id == question_id, Question.game_id == game_id)
    )
    question = result.scalar_one_or_none()
    if not question:
        raise NotFoundError(f"Question {question_id} not found in game {game_id}")

    # Validate the question as it will be after this update, exactly as create
    # does (image-support spec §13; closes schemas gotcha 1).
    stored = {field: getattr(question, field) for field in _QUESTION_FIELDS}
    patch = body.model_dump(exclude_none=True)
    merged = {**stored, **patch}
    if "prompt" not in patch:
        # The stored prompt was already through bleach, which can push it past
        # QuestionCreate's rules (escaped "<", or emptied); don't re-check it.
        merged["prompt"] = "x"
    try:
        QuestionCreate(**merged)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from None

    # Check only image ids this update adds, so an existing dangling reference
    # never blocks an unrelated edit such as a time-limit change.
    new_ids = set(image_service.image_ids_in_config(merged["config"])) - set(
        image_service.image_ids_in_config(stored["config"])
    )
    game = await db.get(Game, game_id)
    await image_service.assert_images_usable(
        db, game.course_id, sorted(new_ids), question_id=question_id
    )
    if merged["type"] == IMAGE_LABELING:
        old, new = stored["config"], merged["config"]
        # Only when the spots or the image change, so an unrelated edit still
        # works if the image row is gone or a same-ratio replace shifted its size.
        if (
            stored["type"] != IMAGE_LABELING
            or new.get("spots") != old.get("spots")
            or new.get("canvas_image_id") != old.get("canvas_image_id")
        ):
            await _check_spot_spacing(db, new)

    if body.type is not None:
        question.type = body.type
    if body.grading_type is not None:
        question.grading_type = body.grading_type
    if body.prompt is not None:
        question.prompt = _sanitize_prompt(body.prompt)
    if body.config is not None:
        question.config = (
            _shuffled_labels(body.config)
            if merged["type"] == IMAGE_LABELING
            else body.config
        )
    if body.answer_data is not None:
        question.answer_data = body.answer_data
    if body.time_limit_seconds is not None:
        question.time_limit_seconds = body.time_limit_seconds
    if body.points_value is not None:
        question.points_value = body.points_value
    if body.order_index is not None:
        question.order_index = body.order_index
    return question


async def delete_question(
    db: AsyncSession, user: User, game_id: int, question_id: int
) -> None:
    await assert_host_can_use_game(db, user, game_id)
    await assert_game_not_live(db, game_id)

    result = await db.execute(
        select(Question).where(Question.id == question_id, Question.game_id == game_id)
    )
    question = result.scalar_one_or_none()
    if not question:
        raise NotFoundError(f"Question {question_id} not found in game {game_id}")
    await db.delete(question)


async def reorder_questions(
    db: AsyncSession, user: User, game_id: int, order: list[int]
) -> None:
    await assert_host_can_use_game(db, user, game_id)
    await assert_game_not_live(db, game_id)

    result = await db.execute(select(Question).where(Question.game_id == game_id))
    questions = {q.id: q for q in result.scalars().all()}

    if set(order) != set(questions.keys()):
        raise ConflictError(
            "order list must contain exactly the IDs of all questions in this game"
        )

    for idx, qid in enumerate(order):
        questions[qid].order_index = idx


# ---------------------------------------------------------------------------
# Game JSON export / import (shared by routers/admin.py and routers/game.py)
# ---------------------------------------------------------------------------


def _config_to_local_keys(config: dict, local_keys: dict[str, str]) -> dict:
    """
    Export: image ids become bundle-local keys. A dangling id (no row) becomes
    null, and a nulled single key also drops its alt key, so the bundle's own
    import accepts it. A nulled list entry keeps its position.
    """
    if not isinstance(config, dict):
        return config
    out = copy.deepcopy(config)
    for key, spec in IMAGE_CONFIG_KEYS.items():
        value = out.get(key)
        if spec.kind == "single" and isinstance(value, str):
            out[key] = local_keys.get(value)
            if out[key] is None and spec.alt_key:
                out.pop(spec.alt_key, None)
        elif spec.kind == "list" and isinstance(value, list):
            out[key] = [local_keys.get(v) if isinstance(v, str) else v for v in value]
    return out


def _bundle_error(detail: str) -> HTTPException:
    # Bundle errors keep import's existing shape: a 422 with a string `detail`.
    return HTTPException(status_code=422, detail=detail)


def _walk_v2_image_refs(questions_raw: list[dict], images: dict) -> list[str]:
    """
    v2 import, step 1: check every image reference before any shape validation
    or decoding, never raising TypeError/KeyError (which would be a 500). Every
    non-null value must be a key of `images`. Returns the keys used, in order.
    """
    used: dict[str, None] = {}
    for n, q in enumerate(questions_raw, start=1):
        config = q.get("config", {})
        if not isinstance(config, dict):
            raise _bundle_error(f"Question {n} invalid: 'config' must be an object")
        for key, spec in IMAGE_CONFIG_KEYS.items():
            if key not in config:
                continue
            values = config[key]
            if spec.kind == "list":
                if not isinstance(values, list):
                    raise _bundle_error(f"Question {n} invalid: '{key}' must be a list")
            else:
                values = [values]
            for value in values:
                if value is None:
                    continue
                if not isinstance(value, str):
                    raise _bundle_error(
                        f"Question {n} invalid: '{key}' must hold strings or null"
                    )
                if value not in images:
                    raise _bundle_error(
                        f"Question {n} invalid: unknown image key '{value}'"
                    )
                used[value] = None
    return list(used)


def _remap_config(config: dict, new_ids: dict[str, str]) -> dict:
    """Swap a v2 bundle's local image keys for the freshly minted image ids."""
    out = dict(config)
    for key, spec in IMAGE_CONFIG_KEYS.items():
        if key not in out:
            continue
        if spec.kind == "single":
            out[key] = new_ids.get(out[key]) if out[key] is not None else None
        else:
            out[key] = [new_ids.get(v) if v is not None else None for v in out[key]]
    return out


async def _bundle_images(
    db: AsyncSession, user: User, course_id: int, images: dict, used: list[str]
) -> tuple[list[Image], dict[str, str]]:
    """v2 import, step 2-3: decode and normalize each used image, check the quota."""
    usage = await image_service.course_usage(db, course_id)
    await db.commit()  # release the connection before any Pillow work (§7)
    normalized = {}
    for key in used:
        entry = images[key]
        if not isinstance(entry, dict):
            raise _bundle_error(f"Image {key} invalid: must be an object")
        data_b64 = entry.get("data_base64")
        if not isinstance(data_b64, str):
            raise _bundle_error(f"Image {key} invalid: 'data_base64' is missing")
        try:
            data = base64.b64decode(data_b64, validate=True)
        except (binascii.Error, ValueError):
            raise _bundle_error(
                f"Image {key} invalid: 'data_base64' isn't valid base64"
            ) from None
        # Only the filename comes from the entry; type and size are recomputed.
        filename = entry.get("filename")
        if not isinstance(filename, str):
            filename = "image"
        try:
            normalized[key] = await image_service.normalize_upload(
                data, filename, course_id
            )
        except BuzzerError as exc:
            raise _bundle_error(f"Image {key} invalid: {exc.message}") from None
    image_service.check_import_quota(
        course_id, usage, sum(img.size_bytes for img in normalized.values())
    )

    new_ids = {key: str(uuid.uuid4()) for key in used}
    rows = [
        Image(
            id=new_ids[key],
            course_id=course_id,
            filename=img.filename,
            content_type=img.content_type,
            data=img.data,
            size_bytes=img.size_bytes,
            width=img.width,
            height=img.height,
            sha256=img.sha256,
            created_by=user.id,
        )
        for key, img in normalized.items()
    ]
    return rows, new_ids


async def import_game_bundle(
    db: AsyncSession, user: User, course_id: int, raw: bytes
) -> Game:
    """
    Import a buzzer/game bundle (v1 or v2) into `course_id` (image-support spec
    §13). Shared by the admin and host routers, which run their own access check
    before reading the file. Bundle problems are 422s with a string `detail`;
    nothing is written until everything has validated.
    """
    try:
        bundle = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise _bundle_error(f"Invalid JSON: {exc}") from exc
    if not isinstance(bundle, dict):
        raise _bundle_error("Bundle invalid: expected a JSON object")
    if bundle.get("format") != "buzzer/game":
        raise _bundle_error("Unrecognised file format")
    version = bundle.get("version")
    if version not in (1, 2):
        raise _bundle_error(
            f"Unsupported version {version!r}; server supports versions 1 and 2"
        )

    # course_id comes from the query parameter, not the file -- keeps the
    # version-1 sample_games/*.json (no course_id field) importable unmodified.
    game_raw = bundle.get("game", {})
    if not isinstance(game_raw, dict):
        raise _bundle_error("Invalid game metadata: 'game' must be an object")
    try:
        game_meta = GameCreate(**{**game_raw, "course_id": course_id})
    except Exception as exc:
        raise _bundle_error(f"Invalid game metadata: {exc}") from exc

    questions_raw = bundle.get("questions", [])
    if not isinstance(questions_raw, list):
        raise _bundle_error("Bundle invalid: 'questions' must be a list")
    for n, q in enumerate(questions_raw, start=1):
        if not isinstance(q, dict):
            raise _bundle_error(f"Question {n} invalid: must be an object")

    new_images: list[Image] = []
    if version == 1:
        # A v1 file can't legitimately carry image keys, and one could otherwise
        # point at another course's image without passing assert_images_usable.
        image_keys = set(IMAGE_CONFIG_KEYS) | IMAGE_COMPANION_KEYS
        for n, q in enumerate(questions_raw, start=1):
            config = q.get("config")
            if isinstance(config, dict) and image_keys & config.keys():
                raise _bundle_error(
                    f"Question {n}: image references need a version 2 bundle"
                )
    else:
        images = bundle.get("images")
        if not isinstance(images, dict):
            raise _bundle_error("Bundle invalid: 'images' must be an object")
        used = _walk_v2_image_refs(questions_raw, images)
        # Unused bundle images are skipped: neither validated nor created.
        new_images, new_ids = await _bundle_images(db, user, course_id, images, used)
        questions_raw = [
            {**q, "config": _remap_config(q.get("config", {}), new_ids)}
            for q in questions_raw
        ]

    validated_questions: list[QuestionCreate] = []
    for n, q in enumerate(questions_raw, start=1):
        try:
            validated_questions.append(QuestionCreate(**q))
        except Exception as exc:
            raise _bundle_error(f"Question {n} invalid: {exc}") from exc

    # image_labeling spot spacing, with the dimensions the pipeline computed for
    # this bundle's images (their rows don't exist yet).
    dimensions = {img.id: (img.width, img.height) for img in new_images}
    for n, q in enumerate(validated_questions, start=1):
        if q.type == IMAGE_LABELING:
            width, height = dimensions[q.config["canvas_image_id"]]
            message = spot_spacing_error(q.config["spots"], width, height)
            if message:
                raise _bundle_error(f"Question {n} invalid: {message}")

    # No assert_images_usable: every id was just minted for an image created in
    # this same transaction (and before the flush the check would fail).
    return await create_game_with_questions(
        db, user, course_id, game_meta, validated_questions, new_images
    )


async def export_game_bundle(db: AsyncSession, game_id: int) -> tuple[str, dict]:
    """Returns (safe_filename, bundle_dict). Caller is responsible for the
    access check (assert_host_can_use_game) before calling this."""
    game = await db.get(Game, game_id)
    if not game:
        raise NotFoundError(f"Game {game_id} not found")

    result = await db.execute(
        select(Question)
        .where(Question.game_id == game_id)
        .order_by(Question.order_index)
    )
    questions = result.scalars().all()

    # T8 (image-support spec §13): images are embedded under local keys
    # ("img1", ... in first-use order), so course UUIDs never leave the server.
    used = list(
        dict.fromkeys(
            i for q in questions for i in image_service.image_ids_in_config(q.config)
        )
    )
    rows: dict[str, Image] = {}
    if used:
        result = await db.execute(
            select(Image)
            .options(undefer(Image.data))
            .where(Image.course_id == game.course_id, Image.id.in_(used))
        )
        rows = {img.id: img for img in result.scalars().all()}
    local_keys = {
        image_id: f"img{n}"
        for n, image_id in enumerate((i for i in used if i in rows), start=1)
    }
    # A dangling optional image exports as null, but image_labeling's canvas image
    # is required, so such a bundle couldn't be re-imported. Refuse clearly instead.
    for n, q in enumerate(questions, start=1):
        if q.type == IMAGE_LABELING and q.config.get("canvas_image_id") not in rows:
            raise ConflictError(
                f"Question {n} (image labeling) uses an image that no longer exists; "
                "choose a new image before exporting."
            )

    bundle = {
        "format": "buzzer/game",
        "version": GAME_BUNDLE_VERSION,
        "game": {
            "title": game.title,
            "description": game.description,
            "max_players": game.max_players,
        },
        "questions": [
            {
                "type": q.type,
                "grading_type": q.grading_type,
                "prompt": q.prompt,
                "config": _config_to_local_keys(q.config, local_keys),
                "answer_data": q.answer_data,
                "time_limit_seconds": q.time_limit_seconds,
                "points_value": q.points_value,
            }
            for q in questions
        ],
        "images": {
            key: {
                "filename": rows[image_id].filename,
                "content_type": rows[image_id].content_type,
                "width": rows[image_id].width,
                "height": rows[image_id].height,
                "data_base64": base64.b64encode(rows[image_id].data).decode("ascii"),
            }
            for image_id, key in local_keys.items()
        },
    }

    safe_title = "".join(c if c.isalnum() or c in " _-" else "_" for c in game.title)
    return f"{safe_title}.json", bundle


async def create_game_with_questions(
    db: AsyncSession,
    user: User,
    course_id: int,
    game_meta: GameCreate,
    questions: list[QuestionCreate],
    images: list[Image] | None = None,
) -> Game:
    """
    Insert a Game plus its Questions (and a v2 bundle's images) from an
    already-validated import bundle, in one transaction.

    The course-access check deliberately happens in the caller (the router),
    before the uploaded file is even read -- see
    docs/plans/host-admin-restructure.md and the import ordering documented
    in ../schemas/CLAUDE.md -- not here, so this function trusts the caller
    already verified access via assert_host_can_use_course.
    """
    for image in images or []:
        db.add(image)

    game = Game(
        course_id=course_id,
        title=game_meta.title,
        description=game_meta.description,
        max_players=game_meta.max_players,
    )
    db.add(game)
    await db.flush()

    for idx, q in enumerate(questions):
        db.add(
            Question(
                game_id=game.id,
                type=q.type,
                grading_type=q.grading_type,
                prompt=_sanitize_prompt(q.prompt),
                config=(
                    _shuffled_labels(q.config) if q.type == IMAGE_LABELING else q.config
                ),
                answer_data=q.answer_data,
                time_limit_seconds=q.time_limit_seconds,
                points_value=q.points_value,
                order_index=idx,
            )
        )

    await db.commit()
    logger.info(
        "game_imported",
        game_id=game.id,
        title=game.title,
        course_id=course_id,
        question_count=len(questions),
        imported_by=user.id,
    )
    return game


async def list_games_for_course(db: AsyncSession, course_id: int) -> list[Game]:
    """
    Games under one course, for the Host app's course-first IA (MR3). Caller
    does the access check (assert_host_can_use_course) first -- this just
    queries, same split as list_roster below.
    """
    result = await db.execute(
        select(Game).where(Game.course_id == course_id).order_by(Game.title)
    )
    return result.scalars().all()


# ---------------------------------------------------------------------------
# Roster (shared by routers/admin.py and routers/game.py -- MR2, T4)
# ---------------------------------------------------------------------------


async def list_roster(db: AsyncSession, course_id: int) -> list[CourseRoster]:
    course = await db.get(Course, course_id)
    if not course:
        raise NotFoundError(f"Course {course_id} not found")
    result = await db.execute(
        select(CourseRoster)
        .where(CourseRoster.course_id == course_id)
        .order_by(CourseRoster.full_name)
    )
    return result.scalars().all()


async def patch_roster_entry(
    db: AsyncSession,
    course_id: int,
    roster_id: int,
    is_active: bool | None,
    netid: str | None,
    full_name: str | None,
    email: str | None,
) -> CourseRoster:
    result = await db.execute(
        select(CourseRoster).where(
            CourseRoster.id == roster_id,
            CourseRoster.course_id == course_id,
        )
    )
    entry = result.scalar_one_or_none()
    if not entry:
        raise NotFoundError(f"Roster entry {roster_id} not found in course {course_id}")
    if is_active is not None:
        entry.is_active = is_active
    if netid is not None:
        entry.netid = netid.strip().lower()
    if full_name is not None:
        entry.full_name = full_name.strip()
    if email is not None:
        entry.email = str(email).lower()
    return entry


# ---------------------------------------------------------------------------
# Session lifecycle
# ---------------------------------------------------------------------------


async def create_room(
    db: AsyncSession,
    redis: Redis,
    host: User,
    game_id: int,
    course_id: int,
    max_rooms: int = 50,
) -> GameSession:
    # Validate access: host must have HOST access to the room's course, AND
    # the game must actually belong to that course (games are course-scoped
    # since T4 -- see docs/plans/host-admin-restructure.md). This replaces
    # the pre-course-scoping two-independent-checks validation.
    await assert_host_can_use_course(db, host, course_id)
    game = await db.get(Game, game_id)
    if not game:
        raise NotFoundError(f"Game {game_id} not found")
    if game.course_id != course_id:
        raise ForbiddenError("This game does not belong to the selected course")

    # Enforce global room limit — count only LOBBY/IN_PROGRESS rooms.
    # COMPLETED/ABANDONED rooms may linger in Redis briefly for reconnection
    # but do not consume a concurrent-room slot.
    all_room_keys = await redis.keys("room:*")
    room_count = 0
    for key in all_room_keys:
        key_str = key if isinstance(key, str) else key.decode()
        if len(key_str) != 11:  # "room:" (5 chars) + 6-char code
            continue
        room_state_data = await state.get_room_state(redis, key_str[5:])
        if room_state_data and room_state_data.get("status") in (
            "LOBBY",
            "IN_PROGRESS",
        ):
            room_count += 1
    if room_count >= max_rooms:
        raise ConflictError(f"Maximum of {max_rooms} concurrent rooms reached")

    room_code = await generate_room_code(redis)

    session = GameSession(
        id=str(uuid.uuid4()),
        room_code=room_code,
        game_id=game_id,
        course_id=course_id,
        host_user_id=host.id,
        status="LOBBY",
    )
    db.add(session)
    await db.flush()
    await db.refresh(session)

    # Store room state in Redis
    await state.set_room_state(
        redis,
        room_code,
        {
            "session_id": session.id,
            "game_id": game_id,
            "course_id": course_id,
            "host_user_id": host.id,
            "status": "LOBBY",
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    # Commit before returning: get_db commits only after the response is sent, so
    # without this a client that reads or joins the room straight away can 404.
    await db.commit()

    logger.info(
        "room_created",
        room_code=room_code,
        session_id=session.id,
        host_id=host.id,
        game_id=game_id,
        course_id=course_id,
    )
    return session


async def get_session_by_code(
    db: AsyncSession, redis: Redis, room_code: str
) -> tuple[GameSession, dict | None]:
    """
    Return (session, redis_state). redis_state is None if Redis has no record
    (session may still be in MySQL as COMPLETED/ABANDONED).
    """
    redis_state = await state.get_room_state(redis, room_code)

    result = await db.execute(
        select(GameSession)
        .where(GameSession.room_code == room_code)
        .options(selectinload(GameSession.game))
    )
    session = result.scalar_one_or_none()
    if not session:
        raise NotFoundError(f"Room '{room_code}' not found or has expired")

    return session, redis_state


async def start_game(
    db: AsyncSession, redis: Redis, session: GameSession
) -> list[Question]:
    """Transition LOBBY → IN_PROGRESS. Returns ordered question list."""
    if session.status != "LOBBY":
        raise ConflictError(f"Cannot start a game in '{session.status}' state")

    result = await db.execute(
        select(Question)
        .where(Question.game_id == session.game_id)
        .order_by(Question.order_index)
    )
    questions = result.scalars().all()
    if not questions:
        raise ConflictError(
            "This game has no questions — add questions before starting"
        )

    session.status = "IN_PROGRESS"
    # Commit immediately so concurrent on_submit_answer handlers in separate DB
    # sessions see IN_PROGRESS rather than the unflushed LOBBY status.
    await db.commit()

    # Update Redis status
    room_state = await state.get_room_state(redis, session.room_code)
    if room_state:
        room_state["status"] = "IN_PROGRESS"
        await state.set_room_state(redis, session.room_code, room_state)

    logger.info("game_started", session_id=session.id, question_count=len(questions))
    return list(questions)


async def complete_game(db: AsyncSession, redis: Redis, session: GameSession) -> None:
    session.status = "COMPLETED"
    session.completed_at = datetime.now(timezone.utc)
    # Commit so player join attempts racing with game_over see COMPLETED.
    await db.commit()
    logger.info("game_completed", session_id=session.id)
    # Keep Redis state 10 more minutes for reconnection, then let it expire naturally


async def abandon_game(db: AsyncSession, redis: Redis, session: GameSession) -> None:
    session.status = "ABANDONED"
    session.completed_at = datetime.now(timezone.utc)
    await db.flush()
    await state.delete_room_state(redis, session.room_code, session.id)
    logger.info("game_abandoned", session_id=session.id)


# ---------------------------------------------------------------------------
# Player authorisation at join time
# ---------------------------------------------------------------------------


async def authorise_player(db: AsyncSession, user: User, session: GameSession) -> str:
    """
    Check whether the player is permitted to join this session.
    Returns the display name to use for the player.
    Raises ForbiddenError / NotFoundError if not authorised.
    """
    if user.role == "GUEST":
        return user.display_name or "Guest"

    if user.role == "ADMIN":
        return user.display_name or user.username or "Admin"

    # OAuth2 user — check course roster
    if user.netid:
        result = await db.execute(
            select(CourseRoster).where(
                CourseRoster.course_id == session.course_id,
                CourseRoster.netid == user.netid,
                CourseRoster.is_active == True,  # noqa: E712
            )
        )
        roster_entry = result.scalar_one_or_none()
        if roster_entry:
            return roster_entry.full_name  # first name from CSV

    # Local account with explicit PLAYER role for this course
    result = await db.execute(
        select(UserCourseAccess).where(
            UserCourseAccess.user_id == user.id,
            UserCourseAccess.course_id == session.course_id,
            UserCourseAccess.role == "PLAYER",
        )
    )
    if result.scalar_one_or_none():
        return user.display_name or user.username or "Player"

    # Local account with HOST role can also join as player
    result = await db.execute(
        select(UserCourseAccess).where(
            UserCourseAccess.user_id == user.id,
            UserCourseAccess.course_id == session.course_id,
            UserCourseAccess.role == "HOST",
        )
    )
    if result.scalar_one_or_none():
        return user.display_name or user.username or "Host"

    raise ForbiddenError("You are not enrolled in the course roster for this game")


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def calculate_score(question: Question, answer_data: dict) -> ScoreResult:
    """
    Calculate points for a player's answer.
    COMPLETENESS: any answer = full points, no answer = 0
    ACCURACY:     points come from answer_data.answer_points per selected option
    """
    if not answer_data:
        return ScoreResult(points_awarded=0, is_correct=False)

    if question.grading_type == "COMPLETENESS":
        return ScoreResult(points_awarded=question.points_value, is_correct=True)

    # ACCURACY
    if question.type == "multiple_choice":
        selected = answer_data.get("selectedIndex")
        if selected is None:
            return ScoreResult(points_awarded=0, is_correct=False)
        pts_list: list[float] = question.answer_data.get("answer_points", [])
        if not (0 <= selected < len(pts_list)):
            return ScoreResult(points_awarded=0, is_correct=False)
        points = pts_list[selected]
        return ScoreResult(
            points_awarded=points,
            is_correct=(points == question.points_value),
        )

    if question.type == "true_false":
        selected = answer_data.get("selectedValue")
        if selected is None:
            return ScoreResult(points_awarded=0, is_correct=False)
        pts_map: dict = question.answer_data.get("answer_points", {})
        key = "true" if selected else "false"
        points = pts_map.get(key, 0)
        return ScoreResult(
            points_awarded=points,
            is_correct=(points == question.points_value),
        )

    if question.type == "fill_in_the_blank":
        text = " ".join((answer_data.get("text") or "").lower().split())
        if not text:
            return ScoreResult(points_awarded=0, is_correct=False)
        accepted = [
            " ".join(a.lower().split())
            for a in question.answer_data.get("acceptedAnswers", [])
        ]
        answer_pts: list[float] = question.answer_data.get("answerPoints", [])
        max_dist = int(question.answer_data.get("editDistance", 0))
        best: float = 0.0
        for i, a in enumerate(accepted):
            if Levenshtein.distance(text, a) <= max_dist:
                pts = answer_pts[i] if i < len(answer_pts) else question.points_value
                best = max(best, pts)
        return ScoreResult(
            points_awarded=best,
            is_correct=(best >= question.points_value),
        )

    if question.type == "multi_select":
        selected = answer_data.get("selectedIndices")
        if not isinstance(selected, list):
            return ScoreResult(points_awarded=0, is_correct=False)
        pts_list: list[float] = question.answer_data.get("answer_points", [])
        raw = sum(
            pts_list[i]
            for i in selected
            if isinstance(i, int) and 0 <= i < len(pts_list)
        )
        score = max(0.0, raw)
        return ScoreResult(
            points_awarded=score,
            is_correct=(score >= question.points_value and question.points_value > 0),
        )

    if question.type == IMAGE_LABELING:
        # Partial credit per correctly placed spot; a full board scores exactly
        # points_value (no float drift from pv * n / n).
        placements = answer_data.get("placements")
        correct: dict = question.answer_data.get("correct", {})
        if not isinstance(placements, dict) or not correct:
            return ScoreResult(points_awarded=0, is_correct=False)
        right = sum(1 for sid, lid in correct.items() if placements.get(sid) == lid)
        if right == len(correct):
            return ScoreResult(points_awarded=question.points_value, is_correct=True)
        return ScoreResult(
            points_awarded=question.points_value * right / len(correct),
            is_correct=False,
        )

    if question.type == NUMERIC_ESTIMATE:
        # Tiered by distance from the target (schemas/numeric_estimate.py).
        points, is_correct = numeric_estimate.score_estimate(
            answer_data.get("value"), question.answer_data, question.points_value
        )
        return ScoreResult(points_awarded=points, is_correct=is_correct)

    return ScoreResult(points_awarded=0, is_correct=False)


async def record_answer(
    db: AsyncSession,
    redis: Redis,
    session_id: str,
    user_id: str,
    question: Question,
    answer_data: dict,
    answer_time_ms: int | None,
) -> ScoreResult:
    """
    Score an answer, write it to MySQL immediately, and update Redis score.
    Returns the score result.
    """
    result = calculate_score(question, answer_data)

    # Persist to MySQL immediately (per-question persistence guarantee)
    score_row = SessionScore(
        session_id=session_id,
        user_id=user_id,
        question_id=question.id,
        points_awarded=result.points_awarded,
        answer_time_ms=answer_time_ms,
        is_correct=result.is_correct,
        answer_data=answer_data or None,
    )
    db.add(score_row)
    await db.flush()

    # Update Redis running score and answered set
    await state.update_player_score(redis, session_id, user_id, result.points_awarded)
    await state.mark_answered(redis, session_id, question.id, user_id)

    # Increment per-option distribution counter for the results bar chart
    dist_key: str | None = None
    if question.type == "multiple_choice":
        idx = answer_data.get("selectedIndex")
        if idx is not None:
            dist_key = str(idx)
    elif question.type == "true_false":
        val = answer_data.get("selectedValue")
        if val is not None:
            dist_key = "true" if val else "false"
    elif question.type == "fill_in_the_blank":
        text = " ".join((answer_data.get("text") or "").lower().split())
        if text:
            dist_key = text
    elif question.type == "multi_select":
        indices = answer_data.get("selectedIndices")
        if isinstance(indices, list):
            for idx in indices:
                if isinstance(idx, int):
                    await state.increment_answer_dist(
                        redis, session_id, question.id, str(idx)
                    )
    elif question.type == IMAGE_LABELING:
        # One "<spot_id>:<label_id>" key per placement: how many players put each
        # label on each spot.
        placements = answer_data.get("placements")
        if isinstance(placements, dict):
            for sid, lid in placements.items():
                if isinstance(sid, str) and isinstance(lid, str):
                    await state.increment_answer_dist(
                        redis, session_id, question.id, f"{sid}:{lid}"
                    )
    elif question.type == NUMERIC_ESTIMATE:
        # One key per answer: the histogram bin of the guess.
        for key in numeric_estimate.distribution_keys(question.config, answer_data):
            await state.increment_answer_dist(redis, session_id, question.id, key)
    if dist_key is not None:
        await state.increment_answer_dist(redis, session_id, question.id, dist_key)

    return result


# ---------------------------------------------------------------------------
# Leaderboard
# ---------------------------------------------------------------------------


async def get_leaderboard(db: AsyncSession, session_id: str) -> list[dict]:
    """
    Aggregate session_scores from MySQL to produce a leaderboard.
    Used for QUESTION_RESULTS and GAME_OVER broadcasts.
    """
    from sqlalchemy import func as sqlfunc

    rows = await db.execute(
        select(
            SessionScore.user_id,
            sqlfunc.sum(SessionScore.points_awarded).label("total_score"),
        )
        .where(SessionScore.session_id == session_id)
        .group_by(SessionScore.user_id)
        .order_by(sqlfunc.sum(SessionScore.points_awarded).desc())
    )
    return [{"user_id": r.user_id, "score": float(r.total_score or 0)} for r in rows]


async def get_player_question_summary(
    db: AsyncSession, session_id: str, user_id: str
) -> list[dict]:
    """
    Per-question breakdown for a single player — used in GAME_OVER payload.
    """
    rows = await db.execute(
        select(
            Question.id.label("question_id"),
            Question.prompt,
            Question.points_value,
            Question.type.label("q_type"),
            Question.grading_type,
            Question.config,
            Question.answer_data.label("q_answer_data"),
            SessionScore.points_awarded,
            SessionScore.answer_time_ms,
            SessionScore.answer_data.label("player_answer"),
        )
        .join(GameSession, GameSession.game_id == Question.game_id)
        .outerjoin(
            SessionScore,
            (SessionScore.question_id == Question.id)
            & (SessionScore.session_id == session_id)
            & (SessionScore.user_id == user_id),
        )
        .where(GameSession.id == session_id)
        .order_by(Question.order_index)
    )

    result = []
    for r in rows:
        q_type = r.q_type
        grading_type = r.grading_type
        q_ans = r.q_answer_data or {}
        pts_val = r.points_value

        if q_type == IMAGE_LABELING:  # both gradings (COMPLETENESS keeps the mapping)
            reveal: dict = image_labeling.answer_reveal(
                r.config or {}, q_ans, grading_type
            )
        elif grading_type == "COMPLETENESS":
            reveal = {"type": "completeness"}
        elif q_type == NUMERIC_ESTIMATE:
            reveal = numeric_estimate.answer_reveal(r.config or {}, q_ans, grading_type)
        elif q_type == "multiple_choice":
            pts = q_ans.get("answer_points", [])
            correct_indices = [i for i, p in enumerate(pts) if p >= pts_val]
            reveal = {"type": "multiple_choice", "correctIndices": correct_indices}
        elif q_type == "true_false":
            pts_map = q_ans.get("answer_points", {})
            correct_true = pts_map.get("true", 0) >= pts_val
            reveal = {"type": "true_false", "correctValue": correct_true}
        elif q_type == "fill_in_the_blank":
            reveal = {
                "type": "fill_in_the_blank",
                "acceptedAnswers": q_ans.get("acceptedAnswers", []),
                "editDistance": q_ans.get("editDistance", 0),
            }
        elif q_type == "multi_select":
            reveal = {
                "type": "multi_select",
                "answerPoints": q_ans.get("answer_points", []),
            }
        else:
            reveal = {}

        item = {
            "questionId": r.question_id,
            "prompt": r.prompt,
            "type": q_type,
            "gradingType": grading_type,
            "config": r.config or {},
            "pointsAwarded": r.points_awarded or 0,
            "maxPoints": pts_val,
            "answerTimeMs": r.answer_time_ms,
            "playerAnswer": r.player_answer,
            "answerReveal": reveal,
        }
        if q_type == NUMERIC_ESTIMATE:
            item["playerAnswerText"] = numeric_estimate.answer_text(r.player_answer)
        result.append(item)

    return result


async def get_host_question_summary(
    db: AsyncSession, session_id: str, total_players: int
) -> list[dict]:
    """Per-question breakdown for the host game-over screen.
    Returns prompt, answer reveal, distribution, and correct/answered counts."""
    from collections import defaultdict

    rows = await db.execute(
        select(
            Question.id.label("question_id"),
            Question.order_index,
            Question.prompt,
            Question.type.label("q_type"),
            Question.grading_type,
            Question.config,
            Question.answer_data.label("q_answer_data"),
            Question.points_value,
            SessionScore.user_id,
            SessionScore.points_awarded,
            SessionScore.answer_data.label("player_answer"),
            SessionScore.answer_time_ms,
            SessionScore.is_correct,
        )
        .join(GameSession, GameSession.game_id == Question.game_id)
        .outerjoin(
            SessionScore,
            (SessionScore.question_id == Question.id)
            & (SessionScore.session_id == session_id),
        )
        .where(GameSession.id == session_id)
        .order_by(Question.order_index)
    )

    questions_meta: dict[int, dict] = {}
    questions_order: list[int] = []
    scores_by_q: dict[int, list[dict]] = defaultdict(list)

    for r in rows:
        qid = r.question_id
        if qid not in questions_meta:
            questions_meta[qid] = {
                "order_index": r.order_index,
                "prompt": r.prompt,
                "type": r.q_type,
                "grading_type": r.grading_type,
                "config": r.config or {},
                "answer_data": r.q_answer_data or {},
                "points_value": r.points_value,
            }
            questions_order.append(qid)
        if r.user_id is not None:
            scores_by_q[qid].append(
                {
                    "player_answer": r.player_answer,
                    "is_correct": bool(r.is_correct),
                    "answer_time_ms": r.answer_time_ms,
                }
            )

    result = []
    for qnum, qid in enumerate(questions_order, start=1):
        q = questions_meta[qid]
        scores = scores_by_q[qid]
        q_type = q["type"]
        q_ans = q["answer_data"]
        pts_val = q["points_value"]
        grading_type = q["grading_type"]

        if q_type == IMAGE_LABELING:  # both gradings (COMPLETENESS keeps the mapping)
            reveal: dict = image_labeling.answer_reveal(
                q["config"], q_ans, grading_type
            )
        elif grading_type == "COMPLETENESS":
            reveal = {"type": "completeness"}
        elif q_type == NUMERIC_ESTIMATE:
            reveal = numeric_estimate.answer_reveal(q["config"], q_ans, grading_type)
        elif q_type == "multiple_choice":
            pts_list = q_ans.get("answer_points", [])
            reveal = {
                "type": "multiple_choice",
                "correctIndices": [i for i, p in enumerate(pts_list) if p >= pts_val],
            }
        elif q_type == "true_false":
            pts_map = q_ans.get("answer_points", {})
            reveal = {
                "type": "true_false",
                "correctValue": pts_map.get("true", 0) >= pts_val,
            }
        elif q_type == "fill_in_the_blank":
            reveal = {
                "type": "fill_in_the_blank",
                "acceptedAnswers": q_ans.get("acceptedAnswers", []),
                "editDistance": q_ans.get("editDistance", 0),
            }
        elif q_type == "multi_select":
            reveal = {
                "type": "multi_select",
                "answerPoints": q_ans.get("answer_points", []),
            }
        else:
            reveal = {}

        dist: dict[str, int] = {}
        correct_count = 0
        total_time = 0
        time_count = 0
        for s in scores:
            ans = s["player_answer"]
            if ans:
                if q_type == "multiple_choice":
                    idx = ans.get("selectedIndex")
                    if idx is not None:
                        k = str(idx)
                        dist[k] = dist.get(k, 0) + 1
                elif q_type == "true_false":
                    val = ans.get("selectedValue")
                    if val is not None:
                        k = "true" if val else "false"
                        dist[k] = dist.get(k, 0) + 1
                elif q_type == "fill_in_the_blank":
                    text = (ans.get("text") or "").strip().lower()
                    if text:
                        dist[text] = dist.get(text, 0) + 1
                elif q_type == "multi_select":
                    indices = ans.get("selectedIndices")
                    if isinstance(indices, list):
                        for idx in indices:
                            if isinstance(idx, int):
                                k = str(idx)
                                dist[k] = dist.get(k, 0) + 1
                elif q_type == IMAGE_LABELING:
                    for k in image_labeling.distribution_keys(
                        q["config"], ans.get("placements")
                    ):
                        dist[k] = dist.get(k, 0) + 1
                elif q_type == NUMERIC_ESTIMATE:
                    for k in numeric_estimate.distribution_keys(q["config"], ans):
                        dist[k] = dist.get(k, 0) + 1
            if s["is_correct"]:
                correct_count += 1
            if s["answer_time_ms"] is not None:
                total_time += s["answer_time_ms"]
                time_count += 1

        item = {
            "questionId": qid,
            "questionNumber": qnum,
            "prompt": q["prompt"],
            "type": q_type,
            "gradingType": grading_type,
            "config": q["config"],
            "pointsValue": pts_val,
            "answerReveal": reveal,
            "answerDistribution": dist,
            "totalAnswered": len(scores),
            "totalPlayers": total_players,
            "correctCount": correct_count,
            "avgAnswerTimeMs": round(total_time / time_count) if time_count else None,
        }
        if q_type == NUMERIC_ESTIMATE:
            item.update(numeric_estimate.question_extras(q["config"]))
        result.append(item)

    return result
