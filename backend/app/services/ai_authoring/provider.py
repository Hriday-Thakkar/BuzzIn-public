"""
Provider interface for AI quiz authoring (spec D1).

A provider turns a `ProviderRequest` into raw, UNVALIDATED question dicts plus token
usage. It never validates, retries or falls back: the pipeline validates, the service
decides what a failure means. Two implementations: `mock_provider` and
`vertex_provider`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import structlog

from ...config import Settings, settings as default_settings
from .schemas import GenerationOptions

logger = structlog.get_logger()

ProviderErrorKind = Literal["auth", "quota", "timeout", "upstream", "unknown"]


@dataclass
class ProviderRequest:
    system: str  # system instructions (prompt.py)
    user: str  # options + delimited source (prompt.py)
    source_text: str  # the cleaned source, for providers that work from structure
    options: GenerationOptions
    count: int  # how many questions THIS call must produce
    round_index: int = 0  # 0 = first call; >0 = repair round
    existing_prompts: list[str] = field(default_factory=list)
    feedback: str | None = None
    minimums: dict[str, int] = field(default_factory=dict)  # still-needed, per type


@dataclass
class ProviderResult:
    items: list[Any]  # raw question dicts (anything the model emitted)
    title: str = ""
    description: str = ""
    input_tokens: int = 0
    output_tokens: int = 0  # includes thinking tokens
    unparsable: bool = False  # the response could not be parsed as JSON at all


class AIProviderError(Exception):
    """A provider failure, already classified. `upstream_status` is the HTTP status
    when there was one; `cause_class` the name of the underlying exception class.
    Neither carries a message from the upstream (it can contain the project id)."""

    def __init__(
        self,
        kind: ProviderErrorKind,
        upstream_status: int | None = None,
        cause_class: str = "",
    ):
        super().__init__(kind)
        self.kind = kind
        self.upstream_status = upstream_status
        self.cause_class = cause_class


class Provider(Protocol):
    name: str
    model: str

    async def generate_questions(self, request: ProviderRequest) -> ProviderResult: ...


async def run_with_timeout(awaitable: Any, seconds: float) -> Any:
    try:
        return await asyncio.wait_for(awaitable, timeout=seconds)
    except (asyncio.TimeoutError, TimeoutError):
        raise AIProviderError("timeout", None, "TimeoutError") from None


def effective_provider_name(cfg: Settings | None = None) -> tuple[str, str | None]:
    """(provider name, startup warning or None). `vertex` only when it was asked for AND
    GOOGLE_CLOUD_PROJECT is set; anything else is `mock`."""
    cfg = cfg or default_settings
    wanted = (cfg.LLM_PROVIDER or "mock").strip().lower()
    if wanted == "mock":
        return "mock", None
    if wanted == "vertex":
        if not (cfg.GOOGLE_CLOUD_PROJECT or "").strip():
            return "mock", (
                "LLM_PROVIDER=vertex but GOOGLE_CLOUD_PROJECT is empty; "
                "AI authoring is using the mock provider"
            )
        return "vertex", None
    return (
        "mock",
        f"Unknown LLM_PROVIDER {wanted!r}; AI authoring is using the mock provider",
    )


def build_provider(cfg: Settings | None = None, client: Any = None) -> Provider:
    cfg = cfg or default_settings
    name, _ = effective_provider_name(cfg)
    if name == "vertex":
        from .vertex_provider import VertexProvider

        return VertexProvider(
            project=cfg.GOOGLE_CLOUD_PROJECT,
            location=cfg.GOOGLE_CLOUD_LOCATION,
            model=cfg.LLM_MODEL,
            timeout_seconds=cfg.AI_REQUEST_TIMEOUT_SECONDS,
            client=client,
        )
    from .mock_provider import MockProvider

    return MockProvider()


_provider: Provider | None = None


def get_provider() -> Provider:
    global _provider
    if _provider is None:
        _provider = build_provider()
    return _provider


def reset_provider() -> None:
    global _provider
    _provider = None


def log_startup_status(cfg: Settings | None = None) -> None:
    """Called once at startup: one info line, plus a warning for a bad selection."""
    cfg = cfg or default_settings
    name, warning = effective_provider_name(cfg)
    if warning:
        logger.warning("ai_authoring_provider_fallback", detail=warning)
    logger.info(
        "ai_authoring_status",
        enabled=cfg.AI_AUTHORING_ENABLED,
        provider=name,
        model=cfg.LLM_MODEL if name == "vertex" else "mock",
    )
