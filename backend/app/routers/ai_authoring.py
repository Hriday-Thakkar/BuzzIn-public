"""
AI quiz authoring endpoints (docs/plans/ai-quiz-authoring.md, D5).

    GET  /api/authoring/config       provider, model, limits (for UI gating)
    POST /api/authoring/generate     source text/file/source_id + options -> DRAFT quiz
    POST /api/authoring/regenerate   one replacement question for a draft

Nothing here creates a Game: saving a reviewed draft goes through the EXISTING import
endpoints (POST /api/game/games/import, POST /api/admin/games/import).
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Annotated, Any, TypeVar

import structlog
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from ..common.dependencies import require_user
from ..common.exceptions import BuzzerError, NotFoundError, PayloadTooLargeError
from ..config import settings
from ..database import get_db
from ..models.user import User
from ..redis_client import get_redis
from ..services import game_service
from ..services.ai_authoring import extraction, service, source_store
from ..services.ai_authoring.errors import InvalidSourceError
from ..services.ai_authoring.schemas import (
    ConfigResponse,
    DraftResponse,
    GenerationOptions,
    RegenerateRequest,
    RegenerateResponse,
)

T = TypeVar("T")
logger = structlog.get_logger()
router = APIRouter(prefix="/authoring", tags=["ai-authoring"])

EXTRACTION_TIMEOUT_SECONDS = 20
SOURCE_GONE = (
    "That source has expired or was not found. Provide the text or file again."
)


async def _until_disconnect_cancels(
    request: Request, work: Coroutine[Any, Any, T]
) -> T:
    """Run `work`, but cancel it if the browser goes away (its Cancel button aborts the
    fetch), so the provider call stops and the user's in-flight slot is freed at once.
    The body was already read, so the next ASGI `receive()` only returns on disconnect."""
    task = asyncio.ensure_future(work)
    gone = False

    async def watch() -> None:
        nonlocal gone
        while not task.done():
            message = await request.receive()
            if message.get("type") == "http.disconnect":
                gone = True
                task.cancel()
                return

    watcher = asyncio.ensure_future(watch())
    try:
        return await task
    except asyncio.CancelledError:
        if gone:
            raise BuzzerError(
                "CLIENT_CLOSED", "The request was cancelled.", 499
            ) from None
        raise
    finally:
        watcher.cancel()


def _require_enabled() -> None:
    if not settings.AI_AUTHORING_ENABLED:
        raise NotFoundError("AI authoring is not enabled")


def _parse_options(raw: str) -> GenerationOptions:
    try:
        options = GenerationOptions.model_validate_json(raw or "{}")
    except ValidationError as exc:
        raise RequestValidationError(
            [
                {
                    "type": e["type"],
                    "loc": ["body", "options", *e["loc"]],
                    "msg": e["msg"],
                }
                for e in exc.errors()
            ]
        ) from None
    if options.count > settings.AI_MAX_QUESTIONS:
        raise InvalidSourceError(
            f"You can request at most {settings.AI_MAX_QUESTIONS} questions at a time."
        )
    return options


async def _read_upload(file: UploadFile) -> str:
    limit = settings.AI_MAX_UPLOAD_BYTES
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(
            f"That file is larger than {limit // (1024 * 1024)} MB. Upload a smaller file."
        )
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                extraction.extract_text,
                file.filename or "",
                data,
                max_chars=settings.AI_MAX_INPUT_CHARS,
                max_pdf_pages=settings.AI_MAX_PDF_PAGES,
            ),
            timeout=EXTRACTION_TIMEOUT_SECONDS,
        )
    except (asyncio.TimeoutError, TimeoutError):
        raise InvalidSourceError("That file took too long to read.") from None


@router.get("/config", response_model=ConfigResponse)
async def authoring_config(
    _: Annotated[User, Depends(require_user)],
) -> ConfigResponse:
    return service.get_config()


@router.post("/generate", response_model=DraftResponse)
async def generate(
    request: Request,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    course_id: Annotated[int, Form()],
    options: Annotated[str, Form()] = "{}",
    text: Annotated[str | None, Form()] = None,
    source_id: Annotated[str | None, Form()] = None,
    file: Annotated[UploadFile | None, File()] = None,
) -> DraftResponse:
    _require_enabled()
    # Access first, before the source is read (same ordering as game import).
    await game_service.assert_host_can_use_course(db, user, course_id)
    opts = _parse_options(options)

    has_file = file is not None and bool(file.filename)
    given = [bool(text and text.strip()), has_file, bool(source_id)]
    if sum(given) != 1:
        raise InvalidSourceError(
            "Provide exactly one of: pasted text, a file, or a previous source."
        )
    redis = await get_redis()
    reuse_id: str | None = None
    if has_file:
        assert file is not None
        source = await _read_upload(file)
    elif text and text.strip():
        source = extraction.clean_text(text, max_chars=settings.AI_MAX_INPUT_CHARS)
    else:
        assert source_id is not None
        found = await source_store.get(redis, user.id, source_id)
        if found is None:
            raise NotFoundError(SOURCE_GONE)
        source, reuse_id = found, source_id

    return await _until_disconnect_cancels(
        request,
        service.generate_draft(
            redis=redis,
            user_id=user.id,
            course_id=course_id,
            options=opts,
            source=source,
            source_id=reuse_id,
        ),
    )


@router.post("/regenerate", response_model=RegenerateResponse)
async def regenerate(
    request: Request,
    body: RegenerateRequest,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RegenerateResponse:
    _require_enabled()
    await game_service.assert_host_can_use_course(db, user, body.course_id)
    if body.options.count > settings.AI_MAX_QUESTIONS:
        raise InvalidSourceError("Too many questions requested.")
    redis = await get_redis()
    source = await source_store.get(redis, user.id, body.source_id)
    if source is None:
        raise NotFoundError(SOURCE_GONE)
    return await _until_disconnect_cancels(
        request,
        service.regenerate_question(
            redis=redis,
            user_id=user.id,
            course_id=body.course_id,
            source=source,
            options=body.options,
            current_question=body.current_question,
            question_index=body.question_index,
            existing_prompts=body.existing_prompts,
            feedback=body.feedback,
        ),
    )
