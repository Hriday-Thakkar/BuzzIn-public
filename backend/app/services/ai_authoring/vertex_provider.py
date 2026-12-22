"""
Gemini on Google Cloud Vertex AI via the google-genai SDK (spec D1), following the
pattern course-copilot already runs: `genai.Client(vertexai=True, project, location)`,
NO API key, sign-in by Application Default Credentials from the mounted gcloud folder.

No retries here. `google.genai` is imported lazily so unit tests inject a fake client
and never need credentials. Errors are classified into `AIProviderError` carrying only a
kind, an HTTP status and an exception CLASS name: upstream messages can contain the
project id and are never kept.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .provider import AIProviderError, ProviderRequest, ProviderResult, run_with_timeout
from .schemas import RawDraft

TEMPERATURE = 0.3
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def classify_exception(exc: BaseException) -> AIProviderError:
    """Map any exception from the SDK or auth libraries to an AIProviderError."""
    cls = type(exc).__name__
    module = type(exc).__module__ or ""
    status = getattr(exc, "code", None)
    if not isinstance(status, int):
        status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = None
    if isinstance(exc, (TimeoutError,)) or "Timeout" in cls:
        return AIProviderError("timeout", status, cls)
    if module.startswith("google.auth") or cls in {
        "DefaultCredentialsError",
        "RefreshError",
    }:
        return AIProviderError("auth", status, cls)
    if status in (401, 403):
        return AIProviderError("auth", status, cls)
    if status == 429:
        return AIProviderError("quota", status, cls)
    if status is not None and status >= 500:
        return AIProviderError("upstream", status, cls)
    return AIProviderError("unknown", status, cls)


def parse_response_text(text: str | None) -> tuple[list[Any], str, str, bool]:
    """(items, title, description, unparsable). A cut-off response keeps the complete
    question objects before the cut."""
    if not text or not text.strip():
        return [], "", "", True
    body = _FENCE.sub("", text.strip()).strip()
    try:
        data = json.loads(body)
    except ValueError:
        return _salvage(body)
    if isinstance(data, list):
        return data, "", "", False
    if isinstance(data, dict) and isinstance(data.get("questions"), list):
        return (
            data["questions"],
            str(data.get("title") or ""),
            str(data.get("description") or ""),
            False,
        )
    return [], "", "", True


def _salvage(body: str) -> tuple[list[Any], str, str, bool]:
    start = body.find('"questions"')
    bracket = body.find("[", start) if start != -1 else -1
    if bracket == -1:
        return [], "", "", True
    decoder = json.JSONDecoder()
    items: list[Any] = []
    pos = bracket + 1
    while pos < len(body):
        while pos < len(body) and body[pos] in " \n\r\t,":
            pos += 1
        if pos >= len(body) or body[pos] != "{":
            break
        try:
            obj, pos = decoder.raw_decode(body, pos)
        except ValueError:
            break
        items.append(obj)
    return items, "", "", not items


def _usage(response: Any) -> tuple[int, int]:
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return 0, 0

    def n(name: str) -> int:
        value = getattr(meta, name, None)
        return value if isinstance(value, int) and value > 0 else 0

    return n("prompt_token_count"), n("candidates_token_count") + n(
        "thoughts_token_count"
    )


class VertexProvider:
    name = "vertex"

    def __init__(
        self,
        *,
        project: str,
        location: str,
        model: str,
        timeout_seconds: float = 60,
        client: Any = None,
    ) -> None:
        self.model = model
        self._project = project
        self._location = location
        self._timeout = timeout_seconds
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai

            self._client = genai.Client(
                vertexai=True, project=self._project, location=self._location
            )
        return self._client

    def _config(self, request: ProviderRequest) -> Any:
        from google.genai import types

        return types.GenerateContentConfig(
            system_instruction=request.system,
            temperature=TEMPERATURE,
            response_mime_type="application/json",
            response_schema=RawDraft,
            http_options=types.HttpOptions(timeout=int(self._timeout * 1000)),
        )

    async def generate_questions(self, request: ProviderRequest) -> ProviderResult:
        try:
            client = self._get_client()
            response = await run_with_timeout(
                client.aio.models.generate_content(
                    model=self.model,
                    contents=request.user,
                    config=self._config(request),
                ),
                self._timeout,
            )
        except AIProviderError:
            raise
        except Exception as exc:  # classified, never re-raised with its message
            raise classify_exception(exc) from None
        try:
            text = response.text
        except Exception:  # e.g. a blocked response: treated as unparsable
            text = None
        items, title, description, unparsable = parse_response_text(text)
        tokens_in, tokens_out = _usage(response)
        return ProviderResult(
            items=items,
            title=title,
            description=description,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            unparsable=unparsable,
        )
