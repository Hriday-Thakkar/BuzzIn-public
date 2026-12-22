"""
Orchestration for AI quiz authoring (spec D5, D7, D8): limits, one generation request,
response assembly. Business logic only; the router handles HTTP and access checks.

Logs carry ids, counts, token usage and durations only: never source text, prompts,
answers, the project id or credentials.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import structlog

from ...config import Settings, settings as default_settings
from . import rate_limit, source_store
from .cost import estimate_cost_usd
from .errors import (
    SIGN_IN_MESSAGE,
    AIProviderFailedError,
    AIUnavailableError,
    NoVerifiedQuestionError,
    RateLimitedError,
)
from .pipeline import Outcome, build_notes, run_generation
from .provider import AIProviderError, Provider, effective_provider_name, get_provider
from .schemas import (
    ConfigResponse,
    DraftGame,
    DraftMeta,
    DraftQuestion,
    DraftResponse,
    GenerationOptions,
    Limits,
    RegenerateResponse,
    UsageOut,
)
from .extraction import MIN_INPUT_CHARS

logger = structlog.get_logger()

SEMAPHORE_WAIT_SECONDS = 5
_semaphore: asyncio.Semaphore | None = None
_semaphore_size = 0
_in_flight: set[str] = set()


def _get_semaphore(cfg: Settings) -> asyncio.Semaphore:
    global _semaphore, _semaphore_size
    size = max(1, cfg.AI_MAX_CONCURRENT_GENERATIONS)
    if _semaphore is None or _semaphore_size != size:
        _semaphore, _semaphore_size = asyncio.Semaphore(size), size
    return _semaphore


def get_config(cfg: Settings | None = None) -> ConfigResponse:
    cfg = cfg or default_settings
    name, _ = effective_provider_name(cfg)
    return ConfigResponse(
        enabled=cfg.AI_AUTHORING_ENABLED,
        provider=name,
        model=cfg.LLM_MODEL if name == "vertex" else "mock",
        limits=Limits(
            max_input_chars=cfg.AI_MAX_INPUT_CHARS,
            min_input_chars=MIN_INPUT_CHARS,
            max_upload_bytes=cfg.AI_MAX_UPLOAD_BYTES,
            max_pdf_pages=cfg.AI_MAX_PDF_PAGES,
            max_questions=cfg.AI_MAX_QUESTIONS,
            requests_per_hour=cfg.AI_REQUESTS_PER_USER_PER_HOUR,
        ),
    )


def map_provider_error(exc: AIProviderError) -> Exception:
    """The HTTP error for a provider failure, with a user-safe message."""
    if exc.kind == "auth":
        return AIUnavailableError(SIGN_IN_MESSAGE, "AI_NOT_SIGNED_IN")
    if exc.kind == "quota":
        return AIUnavailableError(
            "The AI service is rate limited by Google Cloud right now. Try again in a minute.",
            "AI_QUOTA",
        )
    if exc.kind == "timeout":
        return AIUnavailableError(
            "The AI service took too long to answer. Try again, or ask for fewer questions.",
            "AI_TIMEOUT",
        )
    return AIProviderFailedError("The AI service returned an error. Try again later.")


def _usage(outcome: Outcome, cfg: Settings, provider_name: str) -> UsageOut:
    cost = (
        0.0
        if provider_name == "mock"
        else estimate_cost_usd(outcome.input_tokens, outcome.output_tokens, cfg)
    )
    return UsageOut(
        input_tokens=outcome.input_tokens,
        output_tokens=outcome.output_tokens,
        estimated_cost_usd=cost,
    )


async def _guarded_run(
    *,
    redis: Any,
    user_id: str,
    cfg: Settings,
    provider: Provider,
    options: GenerationOptions,
    count: int,
    source: str,
    existing_prompts: list[str] | None = None,
    feedback: str | None = None,
    course_id: int,
    kind: str,
) -> Outcome:
    """Rate limit, per-user in-flight cap, global concurrency, then the pipeline."""
    if user_id in _in_flight:
        raise RateLimitedError(
            "You already have a generation running. Wait for it to finish, then try again."
        )
    # Claim the slot before any await so two concurrent requests cannot both pass the check.
    _in_flight.add(user_id)
    started = time.monotonic()
    sem = _get_semaphore(cfg)
    try:
        await rate_limit.check_and_count(
            redis, user_id, cfg.AI_REQUESTS_PER_USER_PER_HOUR
        )
        try:
            await asyncio.wait_for(sem.acquire(), timeout=SEMAPHORE_WAIT_SECONDS)
        except (asyncio.TimeoutError, TimeoutError):
            await redis.decr(f"ai:rate:{user_id}")  # no provider call was made: refund
            raise AIUnavailableError(
                "AI generation is busy right now. Try again in a few seconds.",
                "AI_BUSY",
            ) from None
        try:
            outcome = await run_generation(
                provider,
                options=options,
                count=count,
                source=source,
                existing_prompts=existing_prompts,
                feedback=feedback,
                timeout_seconds=cfg.AI_REQUEST_TIMEOUT_SECONDS + 2,
            )
        except AIProviderError as exc:
            logger.warning(
                "ai_provider_error",
                kind=kind,
                user_id=user_id,
                course_id=course_id,
                provider=provider.name,
                error_kind=exc.kind,
                error_class=exc.cause_class,
                upstream_status=exc.upstream_status,
            )
            raise map_provider_error(exc) from None
        finally:
            sem.release()
    finally:
        _in_flight.discard(user_id)
    logger.info(
        f"ai_{kind}",
        user_id=user_id,
        course_id=course_id,
        provider=provider.name,
        model=provider.model,
        requested=count,
        produced=len(outcome.accepted),
        provider_calls=outcome.calls,
        input_tokens=outcome.input_tokens,
        output_tokens=outcome.output_tokens,
        dropped=sum(outcome.drops.values()),
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return outcome


async def generate_draft(
    *,
    redis: Any,
    user_id: str,
    course_id: int,
    options: GenerationOptions,
    source: str,
    source_id: str | None = None,
    cfg: Settings | None = None,
    provider: Provider | None = None,
) -> DraftResponse:
    cfg = cfg or default_settings
    provider = provider or get_provider()
    count = min(options.count, cfg.AI_MAX_QUESTIONS)
    outcome = await _guarded_run(
        redis=redis,
        user_id=user_id,
        cfg=cfg,
        provider=provider,
        options=options,
        count=count,
        source=source,
        course_id=course_id,
        kind="generate",
    )
    produced = len(outcome.accepted)
    if produced == 0:
        raise AIProviderFailedError(
            "The AI could not produce any questions that passed verification. Try a longer "
            "or clearer source, different question types, or party mode.",
            "AI_NO_USABLE_OUTPUT",
        )
    if source_id is None:
        source_id = await source_store.put(redis, user_id, source)
    title = outcome.title or options.title_hint or "AI-generated quiz"
    return DraftResponse(
        source_id=source_id,
        provider=provider.name,
        model=provider.model,
        requested=count,
        produced=produced,
        notes=build_notes(outcome, requested=count, setting=options.setting),
        usage=_usage(outcome, cfg, provider.name),
        game=DraftGame(
            title=(options.title_hint or title)[:255],
            description=outcome.description,
            max_players=150 if options.setting == "classroom" else 100,
        ),
        questions=[
            DraftQuestion(question=a.question, meta=DraftMeta(**a.meta))
            for a in outcome.accepted
        ],
    )


async def regenerate_question(
    *,
    redis: Any,
    user_id: str,
    course_id: int,
    source: str,
    options: GenerationOptions,
    current_question: dict[str, Any],
    question_index: int,
    existing_prompts: list[str],
    feedback: str | None,
    cfg: Settings | None = None,
    provider: Provider | None = None,
) -> RegenerateResponse:
    cfg = cfg or default_settings
    provider = provider or get_provider()
    qtype = current_question.get("type")
    allowed = [qtype] if qtype in options.question_types else options.question_types
    one = options.model_copy(
        update={"count": 1, "question_types": allowed, "min_per_type": {}}
    )
    current_prompt = current_question.get("prompt")
    prompts = [
        *existing_prompts,
        *([current_prompt] if isinstance(current_prompt, str) else []),
    ]
    outcome = await _guarded_run(
        redis=redis,
        user_id=user_id,
        cfg=cfg,
        provider=provider,
        options=one,
        count=1,
        source=source,
        existing_prompts=prompts,
        feedback=feedback,
        course_id=course_id,
        kind="regenerate",
    )
    logger.info("ai_regenerate_index", question_index=question_index)
    if not outcome.accepted:
        raise NoVerifiedQuestionError()
    accepted = outcome.accepted[0]
    return RegenerateResponse(
        provider=provider.name,
        model=provider.model,
        notes=build_notes(outcome, requested=1, setting=options.setting)
        if outcome.calls > 1
        else [],
        usage=_usage(outcome, cfg, provider.name),
        question=accepted.question,
        meta=DraftMeta(**accepted.meta),
    )
