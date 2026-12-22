"""Rate limit, cost, provider selection, source cache, error mapping, service guards."""

from __future__ import annotations

import asyncio

import pytest

from app.services.ai_authoring import rate_limit, service, source_store
from app.services.ai_authoring.cost import estimate_cost_usd
from app.services.ai_authoring.errors import (
    AIProviderFailedError,
    AIUnavailableError,
    NoVerifiedQuestionError,
    RateLimitedError,
)
from app.services.ai_authoring.provider import (
    AIProviderError,
    build_provider,
    effective_provider_name,
)

from ._ai_helpers import (
    SOURCE,
    TOPICS,
    FakeRedis,
    ScriptedProvider,
    options,
    raw_q,
    result,
    settings,
)


# --- provider selection ---------------------------------------------------------------


def test_default_is_mock_and_safe():
    assert effective_provider_name(settings()) == ("mock", None)
    assert build_provider(settings()).name == "mock"


def test_vertex_needs_a_project_otherwise_falls_back_with_warning():
    name, warning = effective_provider_name(
        settings(LLM_PROVIDER="vertex", GOOGLE_CLOUD_PROJECT="")
    )
    assert name == "mock" and "GOOGLE_CLOUD_PROJECT is empty" in warning
    assert (
        effective_provider_name(
            settings(LLM_PROVIDER="vertex", GOOGLE_CLOUD_PROJECT="  ")
        )[0]
        == "mock"
    )
    name, warning = effective_provider_name(
        settings(LLM_PROVIDER=" Vertex ", GOOGLE_CLOUD_PROJECT="p-1")
    )
    assert (name, warning) == ("vertex", None)


def test_unknown_provider_is_mock_with_warning():
    name, warning = effective_provider_name(settings(LLM_PROVIDER="openai"))
    assert name == "mock" and "Unknown" in warning


def test_vertex_provider_is_built_from_settings_without_touching_the_sdk():
    p = build_provider(
        settings(
            LLM_PROVIDER="vertex",
            GOOGLE_CLOUD_PROJECT="p-1",
            LLM_MODEL="m-1",
            AI_REQUEST_TIMEOUT_SECONDS=9,
        )
    )
    assert (p.name, p.model) == ("vertex", "m-1")


def test_config_endpoint_payload_never_contains_the_project():
    cfg = service.get_config(
        settings(
            LLM_PROVIDER="vertex", GOOGLE_CLOUD_PROJECT="proj-secret-9", LLM_MODEL="m-1"
        )
    )
    dumped = cfg.model_dump_json()
    assert "proj-secret-9" not in dumped
    assert (
        cfg.provider == "vertex"
        and cfg.model == "m-1"
        and cfg.limits.max_questions == 30
    )
    mock = service.get_config(settings())
    assert (mock.provider, mock.model, mock.enabled) == ("mock", "mock", True)


# --- cost ---------------------------------------------------------------------------------


def test_cost_math():
    assert estimate_cost_usd(1_000_000, 0, settings()) == 0.30
    assert estimate_cost_usd(0, 1_000_000, settings()) == 2.50
    assert estimate_cost_usd(1000, 2000, settings()) == 0.0053
    assert estimate_cost_usd(0, 0, settings()) == 0
    assert (
        estimate_cost_usd(
            1000, 1000, settings(AI_COST_PER_M_INPUT_USD=1, AI_COST_PER_M_OUTPUT_USD=2)
        )
        == 0.003
    )
    assert estimate_cost_usd(-5, -5, settings()) == 0


# --- rate limit -----------------------------------------------------------------------------


async def test_rate_limit_counts_and_blocks():
    r = FakeRedis()
    for expected in (1, 2, 3):
        assert await rate_limit.check_and_count(r, "u1", 3) == expected
    with pytest.raises(RateLimitedError, match="3 requests per hour"):
        await rate_limit.check_and_count(r, "u1", 3)
    assert await rate_limit.check_and_count(r, "u2", 3) == 1  # per user
    assert r.ttls["ai:rate:u1"] == 3600


async def test_rate_limit_heals_a_key_without_expiry():
    r = FakeRedis()
    r.data["ai:rate:u"] = 5  # a key that lost its TTL
    await rate_limit.check_and_count(r, "u", 100)
    assert r.ttls["ai:rate:u"] == 3600


# --- source store ----------------------------------------------------------------------------


async def test_source_store_is_namespaced_by_user_and_refreshes_ttl():
    r = FakeRedis()
    sid = await source_store.put(r, "alice", "hello source")
    assert len(sid) >= 16 and r.ttls[f"ai:source:alice:{sid}"] == 3600
    assert await source_store.get(r, "alice", sid) == "hello source"
    assert await source_store.get(r, "bob", sid) is None
    assert await source_store.get(r, "alice", "nonexistent") is None
    r.ttls[f"ai:source:alice:{sid}"] = 10
    await source_store.get(r, "alice", sid)
    assert r.ttls[f"ai:source:alice:{sid}"] == 3600
    r.data[f"ai:source:alice:{sid}"] = "{not json"
    assert await source_store.get(r, "alice", sid) is None


# --- error mapping -------------------------------------------------------------------------


def test_provider_errors_map_to_safe_http_errors():
    auth = service.map_provider_error(AIProviderError("auth", 403, "PermissionDenied"))
    assert isinstance(auth, AIUnavailableError) and auth.status_code == 503
    assert "gcloud auth application-default login" in auth.message
    assert service.map_provider_error(AIProviderError("quota", 429)).status_code == 503
    assert service.map_provider_error(AIProviderError("timeout")).status_code == 503
    other = service.map_provider_error(AIProviderError("upstream", 500))
    assert isinstance(other, AIProviderFailedError) and other.status_code == 502


# --- the service ------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_service_state():
    service._in_flight.clear()
    service._semaphore = None
    yield
    service._in_flight.clear()
    service._semaphore = None


async def generate(provider, redis=None, cfg=None, **kw):
    return await service.generate_draft(
        redis=redis or FakeRedis(),
        user_id=kw.pop("user_id", "u1"),
        course_id=1,
        options=kw.pop("opts", options(count=2)),
        source=SOURCE,
        cfg=cfg or settings(),
        provider=provider,
    )


async def test_generate_assembles_the_response_and_stores_the_source():
    r = FakeRedis()
    p = ScriptedProvider(
        result(
            [
                raw_q("true_false"),
                raw_q("true_false", prompt="The reef lies off Australia."),
            ],
            2000,
            1000,
        )
    )
    p.name, p.model = "vertex", "gemini-x"
    draft = await generate(p, r)
    assert (draft.requested, draft.produced, draft.provider, draft.model) == (
        2,
        2,
        "vertex",
        "gemini-x",
    )
    assert draft.usage.input_tokens == 2000 and draft.usage.estimated_cost_usd == 0.0031
    assert draft.game.title == "T" and draft.game.max_players == 150
    assert set(draft.questions[0].question) == {
        "type",
        "grading_type",
        "prompt",
        "config",
        "answer_data",
        "time_limit_seconds",
        "points_value",
    }
    assert set(draft.questions[0].meta.model_dump()) == {
        "source_excerpt",
        "confidence",
        "warnings",
    }
    assert await source_store.get(r, "u1", draft.source_id) == SOURCE


async def test_mock_cost_is_zero_and_party_game_size():
    p = ScriptedProvider(result([raw_q("true_false")], 5000, 5000))
    draft = await generate(p, opts=options(count=1, setting="party"))
    assert draft.usage.estimated_cost_usd == 0 and draft.game.max_players == 100


async def test_count_is_capped_by_setting():
    p = ScriptedProvider(
        result([raw_q("true_false", prompt=topic) for topic in TOPICS])
    )
    draft = await generate(p, cfg=settings(AI_MAX_QUESTIONS=3), opts=options(count=10))
    assert draft.requested == 3 and draft.produced == 3


async def test_partial_result_is_disclosed():
    p = ScriptedProvider(result([raw_q("true_false")]), result([]), result([]))
    draft = await generate(p, opts=options(count=4))
    assert (
        draft.produced == 1
        and draft.notes[0]
        == "1 of 4 requested questions could be generated and verified."
    )


async def test_nothing_usable_is_a_502():
    p = ScriptedProvider(result([]), result([]), result([]))
    with pytest.raises(AIProviderFailedError) as exc:
        await generate(p)
    assert exc.value.status_code == 502


async def test_provider_failure_maps_and_frees_the_user_slot():
    r = FakeRedis()
    with pytest.raises(AIUnavailableError):
        await generate(ScriptedProvider(AIProviderError("auth", 403, "X")), r)
    assert "u1" not in service._in_flight
    assert (
        await generate(
            ScriptedProvider(result([raw_q("true_false")])), r, opts=options(count=1)
        )
    ).produced == 1


async def test_hourly_limit_applies_before_the_provider_is_called():
    r = FakeRedis()
    cfg = settings(AI_REQUESTS_PER_USER_PER_HOUR=1)
    await generate(
        ScriptedProvider(result([raw_q("true_false")])), r, cfg, opts=options(count=1)
    )
    p = ScriptedProvider()
    with pytest.raises(RateLimitedError):
        await generate(p, r, cfg, opts=options(count=1))
    assert p.requests == []


async def test_one_request_in_flight_per_user():
    service._in_flight.add("u1")
    with pytest.raises(RateLimitedError, match="already have a generation running"):
        await generate(ScriptedProvider())
    # another user is unaffected
    assert (
        await generate(
            ScriptedProvider(result([raw_q("true_false")])),
            user_id="u2",
            opts=options(count=1),
        )
    ).produced == 1


async def test_concurrent_requests_from_one_user_cannot_both_start():
    """The in-flight slot is claimed before any await (a yielding Redis must not open a gap)."""

    class SlowRedis(FakeRedis):
        async def incr(self, key):
            await asyncio.sleep(0.01)
            return await super().incr(key)

    r = SlowRedis()
    provider_calls = 0

    class Counting:
        name, model = "mock", "t"

        async def generate_questions(self, request):
            nonlocal provider_calls
            provider_calls += 1
            await asyncio.sleep(0.05)
            return result([raw_q("true_false")])

    outcomes = await asyncio.gather(
        *(
            generate(Counting(), r, opts=options(count=1), user_id="same")
            for _ in range(2)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(o, RateLimitedError) for o in outcomes) == 1
    assert provider_calls == 1


async def test_busy_server_is_a_503_and_refunds_the_counter(monkeypatch):
    monkeypatch.setattr(service, "SEMAPHORE_WAIT_SECONDS", 0.05)
    cfg = settings(AI_MAX_CONCURRENT_GENERATIONS=1)
    sem = service._get_semaphore(cfg)
    await sem.acquire()
    r = FakeRedis()
    with pytest.raises(AIUnavailableError, match="busy"):
        await generate(ScriptedProvider(), r, cfg)
    assert r.data["ai:rate:u1"] == 0 and "u1" not in service._in_flight
    sem.release()


async def test_global_concurrency_cap_is_enforced():
    cfg = settings(AI_MAX_CONCURRENT_GENERATIONS=2)
    running = peak = 0

    class Tracking:
        name, model = "mock", "t"

        async def generate_questions(self, request):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            running -= 1
            return result([raw_q("true_false")])

    await asyncio.gather(
        *(
            generate(Tracking(), cfg=cfg, user_id=f"u{i}", opts=options(count=1))
            for i in range(5)
        )
    )
    assert peak == 2


async def test_regenerate_keeps_type_and_avoids_siblings():
    cur = {"type": "true_false", "prompt": "The reef is in Queensland."}
    p = ScriptedProvider(
        result(
            [
                raw_q("multiple_choice"),
                raw_q("true_false", prompt="The reef is in Queensland."),
                raw_q("true_false", prompt="Coral bleaching threatens the reef."),
            ]
        )
    )
    out = await service.regenerate_question(
        redis=FakeRedis(),
        user_id="u1",
        course_id=1,
        source=SOURCE,
        options=options(count=10),
        current_question=cur,
        question_index=2,
        existing_prompts=[],
        feedback="make it harder",
        cfg=settings(),
        provider=p,
    )
    assert out.question["type"] == "true_false" and out.question["prompt"].startswith(
        "Coral bleaching"
    )
    assert (
        p.requests[0].options.question_types == ["true_false"]
        and p.requests[0].count == 1
    )
    assert p.requests[0].feedback == "make it harder"
    assert "The reef is in Queensland." in p.requests[0].existing_prompts


async def test_regenerate_with_no_verified_result_is_a_422():
    with pytest.raises(NoVerifiedQuestionError) as exc:
        await service.regenerate_question(
            redis=FakeRedis(),
            user_id="u1",
            course_id=1,
            source=SOURCE,
            options=options(),
            question_index=0,
            current_question={"type": "true_false", "prompt": "x"},
            existing_prompts=[],
            feedback=None,
            cfg=settings(),
            provider=ScriptedProvider(result([]), result([]), result([])),
        )
    assert exc.value.status_code == 422
