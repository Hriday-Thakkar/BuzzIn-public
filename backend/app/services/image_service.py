"""
Course image library (T8, docs/plans/image-support.md).

- `validate_and_normalize`: the upload pipeline (§7). Pure and CPU-bound: callers
  run it with `async with PILLOW_SLOTS: await run_in_threadpool(...)`, after
  releasing their DB connection with `await db.commit()`.
- `check_course_quota`: the pure per-course quota rule (§7).
- `report_data_uri`: a stored image as a small data: URI for the session report
  (§13). Pure and CPU-bound, like `validate_and_normalize`.
- Reference helpers over `schemas.image_refs.IMAGE_CONFIG_KEYS` (§13).
- Serving caches with single-flight lookups (§11). They assume one process.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import re
import struct
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import TypeVar

import structlog
from PIL import Image as PILImage
from PIL import ImageOps, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer
from starlette.concurrency import run_in_threadpool

from ..common.exceptions import (
    BuzzerError,
    ConflictError,
    InvalidReferenceError,
    NotFoundError,
    PayloadTooLargeError,
    UnsupportedMediaError,
)
from ..config import settings
from ..database import AsyncSessionLocal
from ..models.game import Game, Question
from ..models.image import Image
from ..models.session import GameSession
from ..schemas.image_refs import IMAGE_CONFIG_KEYS, UUID_RE
from . import game_service

logger = structlog.get_logger()

_MB = 1024 * 1024
MAX_PIXELS = 50_000_000
MAX_SIDE = 1600
REPORT_MAX_SIDE = 800  # images embedded in the session report (§13)

# Set once at import (never through a warnings filter, which is process-global and
# not thread-safe): Pillow raises DecompressionBombError at twice this. The explicit
# header check in validate_and_normalize rejects anything over MAX_PIXELS first.
PILImage.MAX_IMAGE_PIXELS = MAX_PIXELS

# At most two Pillow jobs at once: a 50 MP decode needs ~200 MB.
PILLOW_SLOTS = asyncio.Semaphore(2)

_CONTENT_TYPES = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
}
_HEIC_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"mif1", b"avif"}
_SIXTEEN_BIT_MODES = {"I;16", "I;16B", "I;16L", "I"}

MSG_GENERIC = "Unsupported image. Upload a PNG, JPEG, WebP or GIF."
MSG_HEIC = "HEIC/AVIF isn't supported. Export the photo as JPEG or PNG and upload that."
MSG_PIXELS = "Image is too large (over 50 megapixels). Resize it and try again."
MSG_ANIMATED = "Animation is only supported for GIF."
MSG_GIF_TOO_LARGE = (
    f"GIF is too large (over {MAX_SIDE} px). Resize it, or upload a PNG or JPEG."
)


# ---------------------------------------------------------------------------
# Upload pipeline (§7)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NormalizedImage:
    content_type: str
    data: bytes
    width: int
    height: int
    sha256: str
    size_bytes: int
    filename: str


def _reject(exc_cls: type[BuzzerError], message: str, reason: str) -> BuzzerError:
    """An error carrying a `reason`, so callers can log `image_rejected` (§16)."""
    exc = exc_cls(message)
    exc.reason = reason  # type: ignore[attr-defined]
    return exc


def clean_filename(name: object) -> str:
    """Rule R-f: basename on both separators, no control chars, ≤ 255, else "image"."""
    if not isinstance(name, str):
        return "image"
    base = re.split(r"[\\/]", name)[-1]
    base = "".join(ch for ch in base if ch.isprintable())[:255].strip()
    return base or "image"


def _is_heic(raw: bytes) -> bool:
    return raw[4:8] == b"ftyp" and raw[8:12] in _HEIC_BRANDS


def _webp_is_lossless(raw: bytes) -> bool:
    """Walk the RIFF chunks for a VP8L chunk (also finds it after a VP8X header)."""
    pos = 12
    while pos + 8 <= len(raw):
        chunk_id = raw[pos : pos + 4]
        (size,) = struct.unpack("<I", raw[pos + 4 : pos + 8])
        if chunk_id == b"VP8L":
            return True
        pos += 8 + size + (size & 1)
    return False


def _normalize_mode(img: PILImage.Image, fmt: str) -> PILImage.Image:
    """Rule R-c's single mode rule for every non-GIF."""
    if img.mode in _SIXTEEN_BIT_MODES:
        # Scale to 8 bits before converting: convert() can clip 16-bit values
        # instead of scaling them, turning greyscale almost white.
        if img.mode != "I":
            img = img.convert("I")
        img = img.point(lambda v: v * (1 / 256)).convert("L")
    if img.mode not in ("RGB", "RGBA", "L"):
        has_alpha = "A" in img.getbands() or "transparency" in img.info
        img = img.convert("RGBA" if has_alpha else "RGB")
    if fmt == "JPEG" and img.mode != "RGB":
        img = img.convert("RGB")  # JPEG has no alpha
    if fmt == "WEBP" and img.mode == "L":
        img = img.convert("RGB")  # the WebP encoder takes only RGB/RGBA
    return img


def _process(raw: bytes) -> tuple[str, bytes, int, int]:
    """Pipeline steps 2-8. Returns (format, stored bytes, width, height)."""
    if _is_heic(raw):
        raise _reject(UnsupportedMediaError, MSG_HEIC, "heic")
    img = PILImage.open(io.BytesIO(raw))  # reads the header only
    fmt = img.format
    if fmt not in _CONTENT_TYPES:
        raise _reject(UnsupportedMediaError, MSG_GENERIC, "format")
    width, height = img.size
    if width * height > MAX_PIXELS:
        raise _reject(UnsupportedMediaError, MSG_PIXELS, "pixels")
    # is_animated, not n_frames: n_frames seeks through every GIF frame.
    if fmt != "GIF" and getattr(img, "is_animated", False):
        raise _reject(UnsupportedMediaError, MSG_ANIMATED, "animated")

    if fmt == "GIF":
        # Stored as uploaded, so animation survives; resizing would drop frames.
        if max(width, height) > MAX_SIDE:
            raise _reject(UnsupportedMediaError, MSG_GIF_TOO_LARGE, "pixels")
        img.load()  # surfaces truncated or corrupt data
        return fmt, raw, width, height

    if fmt == "JPEG":
        img.draft("RGB", (2 * MAX_SIDE, 2 * MAX_SIDE))
    img.load()
    # Before any conversion or resize, while the EXIF is still attached.
    img = ImageOps.exif_transpose(img)
    img = _normalize_mode(img, fmt)
    img.thumbnail((MAX_SIDE, MAX_SIDE), PILImage.Resampling.LANCZOS)

    # Strip all metadata (GPS EXIF, ICC profile...): some save plugins fall back to
    # img.info, so clearing it matters as much as passing no exif=/icc_profile=.
    img.info = {}
    out = io.BytesIO()
    if fmt == "JPEG":
        img.save(out, "JPEG", quality=90)
    elif fmt == "PNG":
        img.save(out, "PNG", optimize=True)
    elif _webp_is_lossless(raw):
        img.save(out, "WEBP", lossless=True)
    else:
        img.save(out, "WEBP", quality=90)
    return fmt, out.getvalue(), img.width, img.height


def report_data_uri(raw: bytes) -> str:
    """
    A stored image as a standalone `data:` URI for the session report (§13 step 2):
    a GIF's first frame, the §7 mode rule, at most REPORT_MAX_SIDE px on the long
    side, WebP at quality 80. Stored bytes already passed validate_and_normalize, so
    nothing here rejects; a corrupt row raises and the caller leaves it out.
    Pure and CPU-bound: run it under PILLOW_SLOTS in a threadpool, one image per
    slot, after releasing the DB connection.
    """
    img = PILImage.open(io.BytesIO(raw))
    img.seek(0)  # a GIF's first frame; a no-op for every other format
    img.load()
    img = _normalize_mode(img, "WEBP")
    img.thumbnail((REPORT_MAX_SIDE, REPORT_MAX_SIDE), PILImage.Resampling.LANCZOS)
    img.info = {}
    out = io.BytesIO()
    img.save(out, "WEBP", quality=80)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def validate_and_normalize(raw: bytes, filename: object) -> NormalizedImage:
    """
    The whole upload pipeline (§7): size, format, pixel and animation checks, then
    orientation, mode, downscale and metadata-stripping re-encode. Shared by upload,
    replace and bundle import. Nothing in it surfaces as a 500.
    """
    if len(raw) > settings.IMAGE_MAX_UPLOAD_BYTES:
        raise _reject(
            PayloadTooLargeError,
            f"Image is larger than {settings.IMAGE_MAX_UPLOAD_BYTES // _MB} MB.",
            "too_large_raw",
        )
    try:
        fmt, data, width, height = _process(raw)
    except BuzzerError:
        raise
    except PILImage.DecompressionBombError:
        raise _reject(UnsupportedMediaError, MSG_PIXELS, "pixels") from None
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        struct.error,
        IndexError,
        EOFError,
    ):
        raise _reject(UnsupportedMediaError, MSG_GENERIC, "format") from None
    except Exception:
        # Deliberate catch-all: a bug in this pipeline shows as a 415, but logged.
        logger.exception("image_pipeline_unexpected", filename=clean_filename(filename))
        raise _reject(UnsupportedMediaError, MSG_GENERIC, "format") from None

    if len(data) > settings.IMAGE_MAX_BYTES:
        raise _reject(
            PayloadTooLargeError,
            f"Image is still over {settings.IMAGE_MAX_BYTES // _MB} MB after "
            "resizing. Try saving it as JPEG.",
            "too_large_stored",
        )
    return NormalizedImage(
        content_type=_CONTENT_TYPES[fmt],
        data=data,
        width=width,
        height=height,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        filename=clean_filename(filename),
    )


def check_course_quota(usage: int, new_size: int, old_size: int, limit: int) -> None:
    """Raise 413 if replacing `old_size` bytes with `new_size` would exceed `limit`."""
    if usage - old_size + new_size > limit:
        raise _reject(
            PayloadTooLargeError,
            f"This course's image library is full: {usage / _MB:.1f} MB of "
            f"{limit / _MB:.0f} MB used.",
            "quota",
        )


async def course_usage(db: AsyncSession, course_id: int) -> int:
    result = await db.execute(
        select(func.coalesce(func.sum(Image.size_bytes), 0)).where(
            Image.course_id == course_id
        )
    )
    return int(result.scalar_one())


# ---------------------------------------------------------------------------
# References (§13)
# ---------------------------------------------------------------------------


def image_refs_in_config(config: object) -> list[tuple[str, str]]:
    """(key, image_id) for every non-null image reference in a question config."""
    refs: list[tuple[str, str]] = []
    if not isinstance(config, dict):
        return refs
    for key, spec in IMAGE_CONFIG_KEYS.items():
        value = config.get(key)
        if spec.kind == "single":
            if isinstance(value, str):
                refs.append((key, value))
        elif isinstance(value, list):
            refs.extend((key, entry) for entry in value if isinstance(entry, str))
    return refs


def image_ids_in_config(config: object) -> list[str]:
    return [image_id for _, image_id in image_refs_in_config(config)]


async def assert_images_usable(
    db: AsyncSession,
    course_id: int,
    ids: Iterable[str],
    question_id: int | None = None,
) -> None:
    """422 naming the first id that isn't an image in this course."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return
    result = await db.execute(
        select(Image.id).where(Image.course_id == course_id, Image.id.in_(wanted))
    )
    found = set(result.scalars().all())
    for image_id in wanted:
        if image_id not in found:
            logger.warning(
                "image_reference_invalid",
                course_id=course_id,
                question_id=question_id,
                image_id=image_id,
            )
            raise InvalidReferenceError(
                f"Image {image_id} doesn't exist in this course. Choose another image."
            )


async def get_dimensions(db: AsyncSession, image_id: str) -> tuple[int, int]:
    """(width, height) of a stored image, for T7's spot-spacing check."""
    row = (
        await db.execute(select(Image.width, Image.height).where(Image.id == image_id))
    ).first()
    if row is None:
        raise InvalidReferenceError(
            "The canvas image no longer exists; choose a new image."
        )
    return row.width, row.height


async def _course_questions(db: AsyncSession, course_id: int):
    result = await db.execute(
        select(Game.id, Game.title, Question.id, Question.order_index, Question.config)
        .join(Question, Question.game_id == Game.id)
        .where(Game.course_id == course_id)
    )
    return result.all()


async def find_references(
    db: AsyncSession, course_id: int, image_id: str
) -> list[tuple[int, str, int, int, str]]:
    """(game_id, game_title, question_id, order_index, key) for each use of the image."""
    refs = []
    for game_id, title, question_id, order_index, config in await _course_questions(
        db, course_id
    ):
        for key, ref_id in image_refs_in_config(config):
            if ref_id == image_id:
                refs.append((game_id, title, question_id, order_index, key))
    return refs


async def reference_counts(db: AsyncSession, course_id: int) -> dict[str, int]:
    """{image_id: number of distinct questions using it}, in one scan of the course."""
    counts: dict[str, int] = {}
    for *_, config in await _course_questions(db, course_id):
        for image_id in set(image_ids_in_config(config)):
            counts[image_id] = counts.get(image_id, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Management: list, upload, replace, delete (§7, §8). Callers have already run
# require_user + game_service.assert_host_can_use_course for the course.
# ---------------------------------------------------------------------------


def image_response(image: Image, reference_count: int) -> dict:
    return {
        "id": image.id,
        "course_id": image.course_id,
        "filename": image.filename,
        "content_type": image.content_type,
        "size_bytes": image.size_bytes,
        "width": image.width,
        "height": image.height,
        "sha256": image.sha256,
        "created_at": image.created_at,
        "updated_at": image.updated_at,
        "url": f"/api/images/{image.id}",
        "reference_count": reference_count,
    }


async def list_images(db: AsyncSession, course_id: int) -> list[dict]:
    """Metadata only (data stays deferred), newest first."""
    images = (
        (
            await db.execute(
                select(Image)
                .where(Image.course_id == course_id)
                .order_by(Image.created_at.desc(), Image.id)
            )
        )
        .scalars()
        .all()
    )
    counts = await reference_counts(db, course_id)
    return [image_response(img, counts.get(img.id, 0)) for img in images]


async def read_upload(file) -> bytes:
    """Read at most one byte past the raw limit, so a huge body isn't held in memory."""
    return await file.read(settings.IMAGE_MAX_UPLOAD_BYTES + 1)


async def normalize_upload(
    raw: bytes, filename: object, course_id: int
) -> NormalizedImage:
    """validate_and_normalize under PILLOW_SLOTS, off the event loop, logging rejections."""
    try:
        async with PILLOW_SLOTS:
            return await run_in_threadpool(validate_and_normalize, raw, filename)
    except BuzzerError as exc:
        _log_rejected(exc, course_id, len(raw))
        raise


def _log_rejected(exc: BuzzerError, course_id: int, size_raw: int) -> None:
    logger.warning(
        "image_rejected",
        course_id=course_id,
        reason=getattr(exc, "reason", "format"),
        size_raw=size_raw,
    )


def _quota(course_id: int, usage: int, new: int, old: int, size_raw: int) -> None:
    try:
        check_course_quota(usage, new, old, settings.IMAGE_COURSE_QUOTA_BYTES)
    except BuzzerError as exc:
        _log_rejected(exc, course_id, size_raw)
        raise


def check_import_quota(course_id: int, usage: int, new_total: int) -> None:
    """Quota for a bundle import: the combined size of every image it creates."""
    _quota(course_id, usage, new_total, 0, new_total)


async def upload_image(db: AsyncSession, user, course_id: int, file) -> dict:
    usage = await course_usage(db, course_id)
    await db.commit()  # release the pooled connection before the Pillow wait (§7)
    raw = await read_upload(file)
    img = await normalize_upload(raw, file.filename, course_id)
    _quota(course_id, usage, img.size_bytes, 0, len(raw))
    image = Image(
        id=str(uuid.uuid4()),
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
    db.add(image)
    await db.commit()
    await db.refresh(image, ["created_at", "updated_at"])
    logger.info(
        "image_uploaded",
        course_id=course_id,
        image_id=image.id,
        size_bytes=image.size_bytes,
        width=image.width,
        height=image.height,
        user_id=user.id,
    )
    return image_response(image, 0)


async def _get_course_image(db: AsyncSession, course_id: int, image_id: str) -> Image:
    """404 for a missing image *or* one in another course (no cross-course leak)."""
    image = None
    if UUID_RE.match(image_id):
        image = await db.get(Image, image_id, populate_existing=True)
    if image is None or image.course_id != course_id:
        raise NotFoundError("Image not found")
    return image


async def _assert_refs_not_live(db: AsyncSession, image_id: str, refs) -> None:
    for game_id in dict.fromkeys(r[0] for r in refs):
        try:
            await game_service.assert_game_not_live(db, game_id)
        except ConflictError:
            room = (
                await db.execute(
                    select(GameSession.room_code)
                    .where(
                        GameSession.game_id == game_id,
                        GameSession.status.in_(("LOBBY", "IN_PROGRESS")),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            logger.info("image_replace_blocked", image_id=image_id, reason="live")
            raise ConflictError(
                f"This image is used by a game with an open session (room {room}). "
                "End or delete that session first (Host Home → Active Sessions)."
            ) from None


def _assert_aspect_kept(image_id: str, refs, old: tuple, new: tuple) -> None:
    locked = any(IMAGE_CONFIG_KEYS[r[4]].locks_dimensions for r in refs)
    if not locked:
        return
    old_ratio = old[0] / old[1]
    new_ratio = new[0] / new[1]
    if abs(new_ratio - old_ratio) / old_ratio > 0.01:
        logger.info("image_replace_blocked", image_id=image_id, reason="aspect")
        raise ConflictError(
            "A canvas question uses this image; replacing it with a different shape "
            "would move its answer regions."
        )


async def replace_image(
    db: AsyncSession, user, course_id: int, image_id: str, file
) -> dict:
    # 1-2: checks that need no new bytes, so a blocked replace never waits for Pillow.
    image = await _get_course_image(db, course_id, image_id)
    old_size, old_dims = image.size_bytes, (image.width, image.height)
    usage = await course_usage(db, course_id)
    refs = await find_references(db, course_id, image_id)
    await _assert_refs_not_live(db, image_id, refs)
    await db.commit()  # release the connection before the Pillow wait (§7)

    # 3-4: new bytes, quota, aspect lock.
    raw = await read_upload(file)
    img = await normalize_upload(raw, file.filename, course_id)
    _quota(course_id, usage, img.size_bytes, old_size, len(raw))
    _assert_aspect_kept(image_id, refs, old_dims, (img.width, img.height))

    # 5: re-check against the current state; a room may have opened, or a canvas
    # question been saved, during the Pillow wait.
    image = await _get_course_image(db, course_id, image_id)
    refs = await find_references(db, course_id, image_id)
    await _assert_refs_not_live(db, image_id, refs)
    _assert_aspect_kept(image_id, refs, old_dims, (img.width, img.height))
    image.data = img.data
    image.content_type = img.content_type
    image.filename = img.filename
    image.size_bytes = img.size_bytes
    image.width = img.width
    image.height = img.height
    image.sha256 = img.sha256
    image.updated_at = func.now()

    # 6: commit explicitly, then evict (get_db's own commit would be too late).
    await db.commit()
    evict(image_id)
    await db.refresh(image, ["created_at", "updated_at"])
    logger.info(
        "image_replaced",
        course_id=course_id,
        image_id=image_id,
        old_width=old_dims[0],
        old_height=old_dims[1],
        width=img.width,
        height=img.height,
        user_id=user.id,
    )
    return image_response(image, len({r[2] for r in refs}))


async def delete_image(db: AsyncSession, user, course_id: int, image_id: str) -> None:
    image = await _get_course_image(db, course_id, image_id)
    refs = await find_references(db, course_id, image_id)
    if refs:
        questions = list(
            dict.fromkeys((r[2], f"{r[1]} question {r[3] + 1}") for r in refs)
        )
        logger.info(
            "image_delete_blocked", image_id=image_id, reference_count=len(questions)
        )
        named = ", ".join(label for _, label in questions[:5])
        more = f" and {len(questions) - 5} more" if len(questions) > 5 else ""
        raise ConflictError(
            f"This image is still used by {named}{more}. "
            "Remove it from those questions first."
        )
    await db.delete(image)
    await db.commit()
    evict(image_id)
    logger.info(
        "image_deleted", course_id=course_id, image_id=image_id, user_id=user.id
    )


# ---------------------------------------------------------------------------
# Serving caches with single-flight lookups (§11). One process assumed.
# ---------------------------------------------------------------------------

META_TTL_SECONDS = 10.0
BYTES_CACHE_LIMIT = 64 * _MB

_meta_cache: dict[str, tuple[str, str, float]] = {}  # id -> (sha256, type, stored at)
_bytes_cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()  # (id, sha) -> data
_bytes_cache_size = 0
_pending_meta: dict[str, asyncio.Future] = {}
_pending_bytes: dict[tuple[str, str], asyncio.Future] = {}

T = TypeVar("T")


async def _single_flight(
    pending: dict, key: object, load: Callable[[], Awaitable[T]]
) -> T:
    """
    One lookup per key at a time; concurrent callers await the same result.

    The lookup runs as its own task and every caller awaits it through
    asyncio.shield, so a cancelled caller (a phone that dropped its connection,
    including the one that started the lookup) never cancels it for the others.
    """
    task = pending.get(key)
    if task is None:
        task = asyncio.ensure_future(load())
        pending[key] = task

        def done(t: asyncio.Task, key: object = key) -> None:
            if pending.get(key) is t:
                pending.pop(key, None)
            # Mark a failure as retrieved even if every caller has gone away,
            # so asyncio doesn't log "Task exception was never retrieved".
            if not t.cancelled():
                t.exception()

        task.add_done_callback(done)
    return await asyncio.shield(task)


def _remember_meta(image_id: str, sha256: str, content_type: str) -> None:
    _meta_cache[image_id] = (sha256, content_type, time.monotonic())


def _remember_bytes(image_id: str, sha256: str, data: bytes) -> None:
    global _bytes_cache_size
    key = (image_id, sha256)
    if key in _bytes_cache or len(data) > BYTES_CACHE_LIMIT:
        return
    _bytes_cache[key] = data
    _bytes_cache_size += len(data)
    while _bytes_cache_size > BYTES_CACHE_LIMIT:
        _, old = _bytes_cache.popitem(last=False)
        _bytes_cache_size -= len(old)


async def get_image_meta(image_id: str) -> tuple[str, str]:
    """(sha256, content_type), cached for 10 s. NotFoundError if there's no row."""
    cached = _meta_cache.get(image_id)
    if cached and time.monotonic() - cached[2] < META_TTL_SECONDS:
        return cached[0], cached[1]

    async def load() -> tuple[str, str]:
        logger.debug("image_meta_cache_miss", image_id=image_id)
        async with AsyncSessionLocal() as session:  # never get_db (§11)
            row = (
                await session.execute(
                    select(Image.sha256, Image.content_type).where(Image.id == image_id)
                )
            ).first()
        if row is None:
            raise NotFoundError("Image not found")
        _remember_meta(image_id, row.sha256, row.content_type)
        return row.sha256, row.content_type

    return await _single_flight(_pending_meta, image_id, load)


async def get_image_bytes(image_id: str, sha256: str) -> tuple[str, str, bytes]:
    """
    (sha256, content_type, data). On a miss, data, sha256 and content type are loaded
    together, so a replace landing in between can't pair new bytes with an old ETag.
    """
    data = _bytes_cache.get((image_id, sha256))
    if data is not None:
        _bytes_cache.move_to_end((image_id, sha256))
        _, content_type = await get_image_meta(image_id)
        return sha256, content_type, data

    async def load() -> tuple[str, str, bytes]:
        logger.debug("image_bytes_cache_miss", image_id=image_id)
        async with AsyncSessionLocal() as session:
            row = (
                await session.execute(
                    select(Image)
                    .options(undefer(Image.data))
                    .where(Image.id == image_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError("Image not found")
            result = (row.sha256, row.content_type, row.data)
        _remember_bytes(image_id, result[0], result[2])
        _remember_meta(image_id, result[0], result[1])
        return result

    return await _single_flight(_pending_bytes, (image_id, sha256), load)


def evict(image_id: str) -> None:
    """Drop an image's cache entries. Call only after the replace/delete commits."""
    global _bytes_cache_size
    _meta_cache.pop(image_id, None)
    for key in [k for k in _bytes_cache if k[0] == image_id]:
        _bytes_cache_size -= len(_bytes_cache.pop(key))
