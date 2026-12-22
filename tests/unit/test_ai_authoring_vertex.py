"""The Vertex provider with a FAKE client: no network, no credentials."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from google.auth.exceptions import DefaultCredentialsError

from app.services.ai_authoring.provider import AIProviderError, ProviderRequest
from app.services.ai_authoring.schemas import RawDraft
from app.services.ai_authoring.vertex_provider import (
    VertexProvider,
    classify_exception,
    parse_response_text,
)

from ._ai_helpers import options, raw_q

SECRET = "my-secret-project-id-123"


class FakeApiError(Exception):
    def __init__(self, code: int):
        super().__init__(
            f"{code} projects/{SECRET} denied"
        )  # an upstream message with the project id
        self.code = code


class FakeClient:
    def __init__(
        self, response=None, error: BaseException | None = None, delay: float = 0
    ):
        self.calls: list[dict] = []
        self._response, self._error, self._delay = response, error, delay
        self.aio = SimpleNamespace(
            models=SimpleNamespace(generate_content=self._generate)
        )

    async def _generate(self, **kw):
        self.calls.append(kw)
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error:
            raise self._error
        return self._response


def response(text, usage=True, **meta):
    r = SimpleNamespace(text=text)
    if usage:
        r.usage_metadata = SimpleNamespace(
            prompt_token_count=meta.get("p", 500),
            candidates_token_count=meta.get("c", 200),
            thoughts_token_count=meta.get("t", 0),
        )
    return r


def request():
    return ProviderRequest(
        system="SYS", user="USER", source_text="s", options=options(count=2), count=2
    )


def provider(client, timeout=5):
    return VertexProvider(
        project=SECRET,
        location="global",
        model="gemini-test",
        timeout_seconds=timeout,
        client=client,
    )


async def test_success_parses_items_and_sums_thinking_tokens():
    body = json.dumps(
        {
            "title": "Reef",
            "description": "About reefs",
            "questions": [raw_q(), raw_q("true_false")],
        }
    )
    client = FakeClient(response(body, p=1000, c=300, t=450))
    out = await provider(client).generate_questions(request())
    assert len(out.items) == 2 and out.title == "Reef" and not out.unparsable
    assert (out.input_tokens, out.output_tokens) == (1000, 750)
    call = client.calls[0]
    assert call["model"] == "gemini-test" and call["contents"] == "USER"
    cfg = call["config"]
    assert cfg.system_instruction == "SYS" and cfg.temperature == 0.3
    assert (
        cfg.response_mime_type == "application/json" and cfg.response_schema is RawDraft
    )
    assert cfg.http_options.timeout == 5000  # milliseconds


async def test_missing_usage_metadata_counts_as_zero():
    out = await provider(
        FakeClient(response(json.dumps({"questions": [raw_q()]}), usage=False))
    ).generate_questions(request())
    assert (out.input_tokens, out.output_tokens) == (0, 0) and len(out.items) == 1


async def test_none_usage_fields_count_as_zero():
    r = SimpleNamespace(
        text='{"questions": []}',
        usage_metadata=SimpleNamespace(
            prompt_token_count=None, candidates_token_count=7, thoughts_token_count=None
        ),
    )
    out = await provider(FakeClient(r)).generate_questions(request())
    assert (out.input_tokens, out.output_tokens) == (0, 7)


@pytest.mark.parametrize(
    "text", [None, "", "   ", "not json at all", '{"nope": 1}', "[1, 2", "42"]
)
async def test_malformed_output_is_unparsable_not_an_exception(text):
    out = await provider(FakeClient(response(text))).generate_questions(request())
    assert out.unparsable and out.items == []


def test_fenced_json_and_bare_list_are_accepted():
    items, _, _, bad = parse_response_text('```json\n{"questions": [{"a": 1}]}\n```')
    assert items == [{"a": 1}] and not bad
    items, _, _, bad = parse_response_text('[{"a": 1}]')
    assert items == [{"a": 1}] and not bad


def test_truncated_json_keeps_the_complete_questions():
    full = json.dumps(
        {
            "title": "T",
            "description": "D",
            "questions": [raw_q(), raw_q("true_false"), raw_q("multi_select")],
        }
    )
    cut = full[: full.rindex('{"type"') + 40]  # cut inside the last question
    items, _, _, bad = parse_response_text(cut)
    assert len(items) == 2 and not bad


@pytest.mark.parametrize(
    "error,kind,status",
    [
        (
            DefaultCredentialsError("could not find default credentials for " + SECRET),
            "auth",
            None,
        ),
        (FakeApiError(401), "auth", 401),
        (FakeApiError(403), "auth", 403),
        (FakeApiError(429), "quota", 429),
        (FakeApiError(500), "upstream", 500),
        (FakeApiError(503), "upstream", 503),
        (FakeApiError(400), "unknown", 400),
        (ValueError("boom " + SECRET), "unknown", None),
    ],
)
async def test_failures_are_classified_and_leak_nothing(error, kind, status):
    with pytest.raises(AIProviderError) as exc:
        await provider(FakeClient(error=error)).generate_questions(request())
    err = exc.value
    assert (err.kind, err.upstream_status) == (kind, status)
    assert err.cause_class == type(error).__name__
    assert (
        SECRET not in str(err)
        and SECRET not in repr(err)
        and SECRET not in err.cause_class
    )
    assert err.__cause__ is None and err.__suppress_context__


async def test_timeout():
    with pytest.raises(AIProviderError) as exc:
        await provider(
            FakeClient(response("{}"), delay=2), timeout=0.05
        ).generate_questions(request())
    assert exc.value.kind == "timeout"


def test_classify_timeout_like_errors():
    class ReadTimeout(Exception):
        pass

    assert classify_exception(ReadTimeout()).kind == "timeout"
    assert classify_exception(TimeoutError()).kind == "timeout"


async def test_no_automatic_retry():
    client = FakeClient(error=FakeApiError(503))
    with pytest.raises(AIProviderError):
        await provider(client).generate_questions(request())
    assert len(client.calls) == 1


async def test_blocked_response_text_error_is_unparsable():
    class Blocked:
        usage_metadata = None

        @property
        def text(self):
            raise ValueError("blocked")

    out = await provider(FakeClient(Blocked())).generate_questions(request())
    assert out.unparsable
