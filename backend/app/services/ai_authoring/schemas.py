"""
Pydantic models for AI quiz authoring.

`RawQuestion` / `RawDraft` are the FLAT shape Gemini is asked for (it is also the
`response_schema` sent to Vertex), so no field has a default. Code, not the model,
turns a RawQuestion into the import format (`pipeline.build_question`). The API models
at the bottom are the HTTP shapes (spec D5/D6).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

QuestionType = Literal[
    "multiple_choice",
    "true_false",
    "fill_in_the_blank",
    "multi_select",
    "numeric_estimate",
]
ALL_TYPES: tuple[str, ...] = (
    "multiple_choice",
    "true_false",
    "fill_in_the_blank",
    "multi_select",
    "numeric_estimate",
)
Confidence = Literal["high", "medium", "low"]


class GenerationOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int = Field(10, ge=1, le=100)
    setting: Literal["classroom", "party"] = "classroom"
    question_types: list[QuestionType] = Field(
        default_factory=lambda: list(ALL_TYPES), min_length=1
    )
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    grading_mode: Literal["ACCURACY", "COMPLETENESS"] = "ACCURACY"
    title_hint: str | None = Field(None, max_length=120)
    # "At least N questions of this type" (spec: per-type minimums). Only allowed types,
    # and the minimums together cannot exceed `count`. Zeroes are dropped.
    min_per_type: dict[QuestionType, int] = Field(default_factory=dict)

    @field_validator("question_types")
    @classmethod
    def _unique_types(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _check_minimums(self) -> "GenerationOptions":
        cleaned: dict[str, int] = {}
        for qtype, n in self.min_per_type.items():
            if n < 0:
                raise ValueError("A minimum cannot be negative.")
            if n == 0:
                continue
            if qtype not in self.question_types:
                raise ValueError(
                    "A minimum was set for a question type that is not allowed."
                )
            cleaned[qtype] = n
        if sum(cleaned.values()) > self.count:
            raise ValueError(
                "The per-type minimums add up to more than the number of questions."
            )
        self.min_per_type = cleaned  # type: ignore[assignment]
        return self


# --- what the model returns (flat; no defaults) --------------------------------------


class RawQuestion(BaseModel):
    type: QuestionType
    prompt: str
    options: list[str]
    correct_indices: list[int]
    tf_answer: bool | None
    accepted_answers: list[str]
    num_target: float | None
    num_min: float | None
    num_max: float | None
    num_full_tol: float | None
    num_partial_tol: float | None
    unit: str | None
    source_excerpt: str
    confidence: Confidence


class RawDraft(BaseModel):
    title: str
    description: str
    questions: list[RawQuestion]


# Optional keys a lenient parse fills in when the model omitted them.
RAW_QUESTION_DEFAULTS: dict[str, Any] = {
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
    "source_excerpt": "",
    "confidence": "medium",
}


# --- HTTP shapes ---------------------------------------------------------------------


class UsageOut(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0


class DraftGame(BaseModel):
    title: str
    description: str
    max_players: int


class DraftMeta(BaseModel):
    source_excerpt: str
    confidence: Confidence
    warnings: list[str]


class DraftQuestion(BaseModel):
    question: dict[str, Any]
    meta: DraftMeta


class DraftResponse(BaseModel):
    source_id: str
    provider: str
    model: str
    requested: int
    produced: int
    notes: list[str]
    usage: UsageOut
    game: DraftGame
    questions: list[DraftQuestion]


class RegenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(
        ..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    course_id: int
    options: GenerationOptions
    question_index: int = Field(..., ge=0)
    current_question: dict[str, Any]
    feedback: str | None = Field(None, max_length=500)
    existing_prompts: list[str] = Field(default_factory=list, max_length=40)

    @field_validator("existing_prompts")
    @classmethod
    def _trim_prompts(cls, v: list[str]) -> list[str]:
        return [p[:300] for p in v if isinstance(p, str)]


class RegenerateResponse(BaseModel):
    provider: str
    model: str
    notes: list[str]
    usage: UsageOut
    question: dict[str, Any]
    meta: DraftMeta


class Limits(BaseModel):
    max_input_chars: int
    min_input_chars: int
    max_upload_bytes: int
    max_pdf_pages: int
    max_questions: int
    requests_per_hour: int


class ConfigResponse(BaseModel):
    enabled: bool
    provider: str
    model: str
    limits: Limits
