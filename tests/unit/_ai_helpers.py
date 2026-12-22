"""Shared fixtures for the AI authoring unit tests (no network, no Docker)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.config import Settings
from app.services.ai_authoring.provider import ProviderResult
from app.services.ai_authoring.schemas import GenerationOptions

SOURCE = (
    "The Great Barrier Reef is the world's largest coral reef system. "
    "It stretches for about 2,300 kilometres along the coast of Queensland, Australia. "
    "The reef is made of more than 2,900 individual reefs and was named a World Heritage Site in 1981. "
    "Rising ocean temperatures cause coral bleaching, which threatens the survival of marine ecosystems. "
    "Scientists monitor seagrass meadows, mangrove forests and migrating humpback whales every winter. "
    "Tourism contributes billions of dollars to the regional economy of northern Queensland each year."
)
TOPICS = [
    "The reef is found off the coast of Queensland.",
    "Coral bleaching is caused by rising ocean temperatures.",
    "More than 2,900 individual reefs make up the system.",
    "The reef became a World Heritage Site during 1981.",
    "Humpback whales migrate past the reef every winter.",
    "Tourism brings billions of dollars to northern Queensland.",
    "Mangrove forests and seagrass meadows are monitored by scientists.",
    "Marine ecosystems depend on healthy coral to survive.",
    "Australia is the country that borders the reef system.",
    "Coral reef systems are the largest living structures.",
]
EXCERPT = (
    "It stretches for about 2,300 kilometres along the coast of Queensland, Australia."
)


def settings(**overrides: Any) -> Settings:
    """Settings that ignore .env and the shell's variables for the keys under test."""
    base: dict[str, Any] = {"LLM_PROVIDER": "mock", "GOOGLE_CLOUD_PROJECT": ""}
    base.update(overrides)
    return Settings(_env_file=None, **base)


def options(**kw: Any) -> GenerationOptions:
    return GenerationOptions(**kw)


def raw_q(qtype: str = "multiple_choice", **kw: Any) -> dict[str, Any]:
    """A valid flat question as the model would emit it."""
    base: dict[str, Any] = {
        "type": qtype,
        "prompt": "How long does the reef stretch along the Queensland coast?",
        "options": [],
        "correct_indices": [],
        "tf_answer": None,
        "accepted_answers": [],
        "num_target": None,
        "num_min": None,
        "num_max": None,
        "num_full_tol": None,
        "num_partial_tol": None,
        "unit": None,
        "source_excerpt": EXCERPT,
        "confidence": "high",
    }
    if qtype == "multiple_choice":
        base.update(options=["500 km", "2,300 km", "9,000 km"], correct_indices=[1])
    elif qtype == "true_false":
        base.update(prompt="The reef is in Queensland.", tf_answer=True)
    elif qtype == "fill_in_the_blank":
        base.update(
            prompt="The reef lies off the coast of _____.",
            accepted_answers=["Queensland"],
        )
    elif qtype == "multi_select":
        base.update(
            prompt="Select all that are places named in the text.",
            options=["Queensland", "Australia", "Norway", "Peru"],
            correct_indices=[0, 1],
        )
    elif qtype == "numeric_estimate":
        base.update(
            prompt="About how many kilometres does the reef stretch?",
            num_target=2300,
            num_min=0,
            num_max=5000,
            num_full_tol=100,
            num_partial_tol=500,
            unit="km",
        )
    base.update(kw)
    return base


class ScriptedProvider:
    """Returns one scripted ProviderResult (or raises) per call; records the requests."""

    name = "mock"
    model = "scripted"

    def __init__(self, *steps: ProviderResult | Exception):
        self.steps = list(steps)
        self.requests: list[Any] = []

    async def generate_questions(self, request: Any) -> ProviderResult:
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def result(
    items: list[Any], tin: int = 100, tout: int = 50, **kw: Any
) -> ProviderResult:
    return ProviderResult(
        items=items,
        title="T",
        description="D",
        input_tokens=tin,
        output_tokens=tout,
        **kw,
    )


def question_row(q: dict[str, Any]) -> SimpleNamespace:
    """A stand-in for the ORM Question, enough for calculate_score."""
    return SimpleNamespace(
        type=q["type"],
        grading_type=q["grading_type"],
        answer_data=q["answer_data"],
        points_value=q["points_value"],
        config=q["config"],
    )


class FakeRedis:
    """Just the Redis calls AI authoring uses."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.data[key] = int(self.data.get(key, 0)) + 1
        return self.data[key]

    async def decr(self, key: str) -> int:
        self.data[key] = int(self.data.get(key, 0)) - 1
        return self.data[key]

    async def ttl(self, key: str) -> int:
        return self.ttls.get(key, -1)

    async def expire(self, key: str, seconds: int) -> bool:
        self.ttls[key] = seconds
        return True

    async def set(self, key: str, value: Any, ex: int | None = None) -> bool:
        self.data[key] = value
        if ex:
            self.ttls[key] = ex
        return True

    async def get(self, key: str) -> Any:
        return self.data.get(key)
