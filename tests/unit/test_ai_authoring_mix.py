"""Per-type minimums ("at least N of this type"): validation, slot reservation, repair
rounds that ask only for the missing types, backfill, and what regenerate ignores."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.services.ai_authoring import pipeline as pl
from app.services.ai_authoring import service
from app.services.ai_authoring.mock_provider import MockProvider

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

SELECT_PROMPTS = [
    "Which of these places does the text name? Select all that apply.",
    "Select every threat or feature the text mentions for the reef.",
    "Which of the following do scientists monitor? Select all that apply.",
]


def tf(n: int, start: int = 0) -> list[dict]:
    return [raw_q("true_false", prompt=TOPICS[start + i]) for i in range(n)]


def ms(n: int) -> list[dict]:
    return [raw_q("multi_select", prompt=SELECT_PROMPTS[i]) for i in range(n)]


def kinds(out: pl.Outcome) -> dict[str, int]:
    found: dict[str, int] = {}
    for a in out.accepted:
        found[a.question["type"]] = found.get(a.question["type"], 0) + 1
    return found


async def run(provider, **opt):
    opts = options(**opt)
    return opts, await pl.run_generation(
        provider, options=opts, count=opts.count, source=SOURCE, timeout_seconds=5
    )


# --- validation ----------------------------------------------------------------------------------


def test_minimums_default_to_none_and_zeroes_are_dropped():
    assert options(count=5).min_per_type == {}
    assert options(count=5, min_per_type={"true_false": 0}).min_per_type == {}


@pytest.mark.parametrize(
    "kw",
    [
        {"count": 5, "min_per_type": {"multi_select": 6}},
        {
            "count": 5,
            "min_per_type": {"multi_select": 3, "true_false": 3},
        },
        {
            "count": 5,
            "question_types": ["true_false"],
            "min_per_type": {"multi_select": 1},
        },
        {"count": 5, "min_per_type": {"multi_select": -1}},
        {"count": 5, "min_per_type": {"image_labeling": 1}},
    ],
)
def test_impossible_minimums_are_rejected(kw):
    with pytest.raises(ValidationError):
        options(**kw)


# --- the loop ------------------------------------------------------------------------------------


async def test_minimum_met_in_the_first_round_needs_one_call():
    p = ScriptedProvider(result([*tf(2), *ms(1), *tf(1, 2)]))
    _, out = await run(p, count=4, min_per_type={"multi_select": 1})
    assert out.calls == 1 and kinds(out)["multi_select"] == 1 and out.unmet == {}
    assert p.requests[0].minimums == {"multi_select": 1}
    assert "at least 1 of multi_select" in p.requests[0].user


async def test_missing_type_is_requested_alone_and_slots_are_reserved():
    p = ScriptedProvider(result(tf(6)), result(ms(2)))
    opts, out = await run(p, count=4, min_per_type={"multi_select": 2})
    # Round 0 kept only two true/false so two slots stayed open for multi-select.
    assert out.calls == 2 and len(out.accepted) == 4
    assert kinds(out) == {"true_false": 2, "multi_select": 2}
    second = p.requests[1]
    assert second.count == 2 and second.minimums == {"multi_select": 2}
    assert second.options.question_types == ["multi_select"]  # asked for that type only
    assert out.unmet == {}
    assert pl.build_notes(out, requested=4, setting="classroom") == [
        "The AI needed 1 repair round to fill the draft."
    ]
    assert opts.question_types  # the caller's options were not narrowed


async def test_unmet_minimum_backfills_from_held_back_questions_and_says_so():
    p = ScriptedProvider(result(tf(6)), result([]), result([]))
    _, out = await run(p, count=4, min_per_type={"multi_select": 2})
    assert out.calls == 3 and len(out.accepted) == 4  # the draft is not left short
    assert kinds(out) == {"true_false": 4}
    assert out.unmet == {"multi_select": 2}
    notes = pl.build_notes(out, requested=4, setting="classroom")
    assert any("Could not generate 2 of the requested multi-select" in n for n in notes)


async def test_held_back_questions_are_used_once_the_minimum_is_met():
    # Round 0 gives 3 multi-select up front plus plenty of true/false: nothing is wasted.
    p = ScriptedProvider(result([*tf(3), *ms(1), *tf(2, 3)]))
    _, out = await run(p, count=4, min_per_type={"multi_select": 1})
    assert out.calls == 1 and len(out.accepted) == 4 and kinds(out)["multi_select"] == 1


async def test_without_minimums_nothing_changes():
    p = ScriptedProvider(result(tf(3)))
    _, out = await run(p, count=3)
    assert out.calls == 1 and out.reserve == [] and out.unmet == {}
    assert p.requests[0].minimums == {} and "Required mix" not in p.requests[0].user


# --- regenerate and the mock -----------------------------------------------------------------------


async def test_regenerate_ignores_minimums():
    p = ScriptedProvider(result(tf(1, 4)))
    opts = options(count=4, min_per_type={"multi_select": 2})
    got = await service.regenerate_question(
        redis=FakeRedis(),
        user_id="u1",
        course_id=1,
        source=SOURCE,
        options=opts,
        current_question={"type": "true_false", "prompt": TOPICS[0]},
        question_index=0,
        existing_prompts=[],
        feedback=None,
        cfg=settings(),
        provider=p,
    )
    assert got.question["type"] == "true_false"
    assert p.requests[0].minimums == {} and p.requests[0].count == 1


async def test_mock_provider_meets_a_numeric_minimum():
    _, out = await run(MockProvider(), count=6, min_per_type={"numeric_estimate": 2})
    assert kinds(out).get("numeric_estimate", 0) >= 2 and out.unmet == {}
