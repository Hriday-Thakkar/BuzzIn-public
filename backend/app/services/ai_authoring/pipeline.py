"""
The grounding and quality pipeline (spec D7). Mostly pure functions:

    RawQuestion --build_question--> import-format dict --QuestionCreate--> valid?
                --check_excerpt--> grounded? --is_duplicate--> kept

and `run_generation`, the loop that calls a provider (at most MAX_PROVIDER_CALLS times),
asks only for what is still missing, never pads with invalid questions, and sums token
usage over every call.

Validation is the SAME validator the import path uses (`QuestionCreate`); nothing here
re-implements its rules, only builds inputs that satisfy them.
"""

from __future__ import annotations

import math
import random
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import structlog
from pydantic import ValidationError
from rapidfuzz import fuzz

from ...schemas.admin import QuestionCreate
from .prompt import build_prompts
from .provider import AIProviderError, Provider, ProviderRequest, run_with_timeout
from .schemas import RAW_QUESTION_DEFAULTS, GenerationOptions, RawQuestion

logger = structlog.get_logger()

MAX_PROVIDER_CALLS = 3
MIN_EXCERPT_CHARS = 12
MAX_EXCERPT_CHARS = 400
DUPLICATE_RATIO = 92
POINTS = {"ACCURACY": 1000, "COMPLETENESS": 250}
TIME_LIMITS = {
    "multiple_choice": 20,
    "true_false": 15,
    "fill_in_the_blank": 30,
    "multi_select": 30,
    "numeric_estimate": 20,
}
NOT_GROUNDED = "not grounded in supplied text"
TYPE_LABELS = {
    "multiple_choice": "multiple choice",
    "true_false": "true/false",
    "fill_in_the_blank": "fill in the blank",
    "multi_select": "multi-select",
    "numeric_estimate": "numeric estimate",
}

_HTML_TAG = re.compile(r"</?[A-Za-z][^<>]{0,100}>")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}


class Dropped(Exception):
    """A raw question that cannot become a valid question; `reason` is a short code."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# --- text helpers ---------------------------------------------------------------------


_FOLD = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u00ad": None,
    }
)


def normalize_text(text: str) -> str:
    """NFKC, typographic quotes/dashes folded, whitespace collapsed: the form excerpts
    are compared in. Still case-sensitive."""
    return " ".join(unicodedata.normalize("NFKC", text).translate(_FOLD).split())


def clean_line(text: str) -> str:
    """One-line display text: no HTML-looking tags, no control characters."""
    text = _HTML_TAG.sub("", text)
    text = _CONTROL.sub(" ", text)
    return " ".join(text.split())


def normalize_prompt(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


_NEGATIONS = {"not", "no", "never", "cannot", "nor", "neither"}


def _negation_count(normalized: str) -> int:
    return sum(1 for w in normalized.split() if w in _NEGATIONS)


def is_duplicate(prompt: str, seen_normalized: list[str]) -> bool:
    """Equal, or nearly equal, after normalisation. A statement and its negation
    ("the sky is blue" / "the sky is not blue") are different questions."""
    norm = normalize_prompt(prompt)
    return any(
        norm == other
        or (
            fuzz.ratio(norm, other) >= DUPLICATE_RATIO
            and _negation_count(norm) == _negation_count(other)
        )
        for other in seen_normalized
    )


# --- grounding ------------------------------------------------------------------------


def check_excerpt(excerpt: str, normalized_source: str) -> str | None:
    """The normalised excerpt if it is a verbatim substring of the (normalised) source
    and has a sensible length; otherwise None. Case-sensitive on purpose."""
    norm = normalize_text(excerpt or "")
    if not (MIN_EXCERPT_CHARS <= len(norm) <= MAX_EXCERPT_CHARS):
        return None
    return norm if norm in normalized_source else None


def _number_variants(value: float) -> list[str]:
    if float(value).is_integer():
        return [str(int(value))]
    return [repr(float(value)), f"{value:g}"]


def _number_in_text(value: float, text: str) -> bool:
    stripped = text.replace(",", "")
    return any(
        re.search(rf"(?<![\d.]){re.escape(v)}(?![\d])", stripped)
        for v in _number_variants(value)
    )


# --- raw -> import format -------------------------------------------------------------


def parse_raw(item: Any) -> RawQuestion:
    """Lenient parse of one item the model emitted. Raises Dropped("unparsable")."""
    if not isinstance(item, dict):
        raise Dropped("unparsable")
    merged = {**RAW_QUESTION_DEFAULTS, **item}
    if merged.get("confidence") not in _CONFIDENCE_ORDER:
        merged["confidence"] = "medium"  # never drops a question (spec D7)
    try:
        return RawQuestion.model_validate(merged)
    except ValidationError:
        raise Dropped("unparsable") from None


def _num(value: float | None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _tidy(f: float) -> int | float:
    f = round(f, 6)
    return int(f) if f.is_integer() else f


def _clean_options(raw: list[str], *, lo: int, hi: int) -> list[str]:
    opts = [clean_line(o) for o in raw if isinstance(o, str)]
    if any(not o or len(o) > 200 for o in opts):
        raise Dropped("bad_options")
    if len({o.casefold() for o in opts}) != len(opts) or not lo <= len(opts) <= hi:
        raise Dropped("bad_options")
    return opts


def _shuffled(
    options: list[str], correct: list[int], seed: str
) -> tuple[list[str], list[int]]:
    """Deterministic shuffle (seeded by the prompt) so the right answer is not always
    first; returns the new options and the new positions of the correct ones."""
    order = list(range(len(options)))
    random.Random(seed).shuffle(order)
    return [options[i] for i in order], sorted(order.index(i) for i in correct)


def _indices(raw: list[int], n_options: int) -> list[int]:
    idx = [i for i in raw if isinstance(i, int) and not isinstance(i, bool)]
    if len(idx) != len(raw) or len(set(idx)) != len(idx):
        raise Dropped("bad_answer")
    if any(not 0 <= i < n_options for i in idx):
        raise Dropped("bad_answer")
    return sorted(idx)


def multi_select_points(n_options: int, correct: list[int], points: int) -> list[int]:
    """Integer split so the correct options sum to exactly `points` (a float split such
    as 333.33 x 3 would never reach points_value, so no answer would be 'correct');
    every wrong option costs the same as one correct option's base share."""
    base, extra = divmod(points, len(correct))
    out = [-base] * n_options
    for rank, i in enumerate(correct):
        out[i] = base + (1 if rank < extra else 0)
    return out


def _numeric(raw: RawQuestion, grading: str) -> tuple[dict, dict]:
    lo, hi, target = _num(raw.num_min), _num(raw.num_max), _num(raw.num_target)
    if lo is None or hi is None or not lo < hi:
        raise Dropped("bad_numeric")
    unit = clean_line(raw.unit or "")
    config: dict[str, Any] = {"min": _tidy(lo), "max": _tidy(hi)}
    if unit and len(unit) <= 20:
        config["unit"] = unit
    if grading == "COMPLETENESS":
        return config, {}
    if target is None or not lo <= target <= hi:
        raise Dropped("bad_numeric")
    width = hi - lo
    full = _num(raw.num_full_tol)
    if full is None or full < 0:
        full = width * 0.02
    full = min(full, width)
    partial = _num(raw.num_partial_tol)
    if partial is None or partial <= full:
        partial = full * 5 if full > 0 else width * 0.1
    partial = min(partial, width)
    answer: dict[str, Any] = {"target": _tidy(target), "full_tolerance": _tidy(full)}
    if full < partial:
        answer.update(partial_tolerance=_tidy(partial), partial_fraction=0.5)
    return config, answer


def _leaks(answer: str, prompt: str) -> bool:
    """True when a fill-in-the-blank answer already appears as whole words in its own prompt."""
    if len(answer) < 2:
        return False
    pattern = r"(?<!\w)" + re.escape(answer) + r"(?!\w)"
    return re.search(pattern, prompt, flags=re.IGNORECASE) is not None


_FORMULA_CHARS = set("\\{}^_=<>")


def _is_formula(answer: str) -> bool:
    """A typed answer a player cannot reasonably enter on a phone: LaTeX-style markup,
    maths symbols (category Sm, e.g. the summation sign) or Greek letters."""
    for ch in answer:
        if ch in _FORMULA_CHARS or unicodedata.category(ch) == "Sm":
            return True
        if "\u0370" <= ch <= "\u03ff":
            return True
    return False


def _has_markup(prompt: str) -> bool:
    return "\\" in prompt or "{" in prompt or "}" in prompt


def build_question(raw: RawQuestion, grading: str) -> dict[str, Any]:
    """The import-format question for `raw`, or Dropped. Does not run QuestionCreate."""
    prompt = clean_line(raw.prompt)
    if not prompt:
        raise Dropped("empty_prompt")
    points = POINTS[grading]
    qtype = raw.type
    config: dict[str, Any] = {}
    answer: dict[str, Any] = {}

    if qtype == "multiple_choice":
        opts = _clean_options(raw.options, lo=2, hi=6)
        config = {"options": opts}
        if grading == "ACCURACY":
            correct = _indices(raw.correct_indices, len(opts))
            if len(correct) != 1:
                raise Dropped("bad_answer")
            opts, correct = _shuffled(opts, correct, prompt)
            config = {"options": opts}
            answer = {
                "answer_points": [
                    points if i == correct[0] else 0 for i in range(len(opts))
                ]
            }
    elif qtype == "multi_select":
        opts = _clean_options(raw.options, lo=2, hi=6)
        config = {"options": opts}
        if grading == "ACCURACY":
            correct = _indices(raw.correct_indices, len(opts))
            if not 1 <= len(correct) < len(opts):
                raise Dropped("bad_answer")
            opts, correct = _shuffled(opts, correct, prompt)
            config = {"options": opts}
            answer = {"answer_points": multi_select_points(len(opts), correct, points)}
    elif qtype == "true_false":
        if grading == "ACCURACY":
            if raw.tf_answer is None:
                raise Dropped("bad_answer")
            answer = {
                "answer_points": {
                    "true": points if raw.tf_answer else 0,
                    "false": 0 if raw.tf_answer else points,
                }
            }
    elif qtype == "fill_in_the_blank":
        if grading == "ACCURACY":
            seen: dict[str, str] = {}
            for a in raw.accepted_answers:
                a = clean_line(a) if isinstance(a, str) else ""
                if a and len(a) <= 100:
                    seen.setdefault(a.casefold(), a)
            accepted = list(seen.values())[:5]
            if not accepted:
                raise Dropped("bad_answer")
            if any(_leaks(a, prompt) for a in accepted):
                raise Dropped("answer_in_prompt")
            if any(_is_formula(a) for a in accepted) or _has_markup(prompt):
                raise Dropped("formula_answer")
            # A typo allowance only for longer, non-numeric answers ("88" must not match "89").
            tolerant = all(
                len(a) >= 5 and not any(c.isdigit() for c in a) for a in accepted
            )
            answer = {
                "acceptedAnswers": accepted,
                "answerPoints": [points] * len(accepted),
                "editDistance": 1 if tolerant else 0,
            }
    elif qtype == "numeric_estimate":
        config, answer = _numeric(raw, grading)
    else:  # pragma: no cover - the Literal rules this out
        raise Dropped("bad_type")

    return {
        "type": qtype,
        "grading_type": grading,
        "prompt": prompt,
        "config": config,
        "answer_data": answer,
        "time_limit_seconds": TIME_LIMITS[qtype]
        + (5 if grading == "COMPLETENESS" else 0),
        "points_value": points,
    }


def validate_question(question: dict[str, Any]) -> None:
    """The import path's own validator. Raises Dropped("invalid")."""
    try:
        QuestionCreate(**question)
    except (ValidationError, ValueError, TypeError):
        raise Dropped("invalid") from None


def make_meta(
    raw: RawQuestion,
    question: dict[str, Any],
    *,
    excerpt: str | None,
    setting: str,
) -> dict[str, Any]:
    """Review metadata. Raises Dropped("ungrounded") in classroom mode with no valid excerpt."""
    warnings: list[str] = []
    confidence = raw.confidence if raw.confidence in _CONFIDENCE_ORDER else "medium"
    if excerpt is None:
        if setting == "classroom":
            raise Dropped("ungrounded")
        warnings.append(NOT_GROUNDED)
        return {"source_excerpt": "", "confidence": "low", "warnings": warnings}

    cap = "high"
    if question["grading_type"] == "ACCURACY":
        if question["type"] == "fill_in_the_blank":
            folded = excerpt.casefold()
            if not any(
                a.casefold() in folded
                for a in question["answer_data"]["acceptedAnswers"]
            ):
                warnings.append(
                    "The accepted answer was not found in the source excerpt."
                )
                cap = "medium"
        elif question["type"] == "numeric_estimate":
            if not _number_in_text(question["answer_data"]["target"], excerpt):
                if setting == "classroom":
                    raise Dropped("number_not_in_source")  # an unverifiable answer
                warnings.append(
                    "The target number was not found in the source excerpt."
                )
                cap = "medium"
    if _CONFIDENCE_ORDER[confidence] > _CONFIDENCE_ORDER[cap]:
        confidence = cap
    return {"source_excerpt": excerpt, "confidence": confidence, "warnings": warnings}


# --- the loop -------------------------------------------------------------------------


@dataclass
class Accepted:
    question: dict[str, Any]
    meta: dict[str, Any]


@dataclass
class Outcome:
    accepted: list[Accepted] = field(default_factory=list)
    title: str = ""
    description: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    drops: dict[str, int] = field(default_factory=dict)
    unparsable_rounds: int = 0
    stopped_early: bool = (
        False  # a later call failed after some questions were accepted
    )
    # Valid questions held back because their slot is reserved for a type still below
    # its minimum; used to fill the draft if the minimum can never be met.
    reserve: list["Accepted"] = field(default_factory=list)
    unmet: dict[str, int] = field(
        default_factory=dict
    )  # minimums still unmet at the end

    def drop(self, reason: str) -> None:
        self.drops[reason] = self.drops.get(reason, 0) + 1


SAME_FACT_RATIO = 80


def _same_fact(
    question: dict[str, Any], meta: dict[str, Any], accepted: list[Accepted]
) -> bool:
    """Same type, same source passage and heavily overlapping wording: a reworded copy of
    a question already accepted (which the plain prompt comparison misses)."""
    if not meta["source_excerpt"]:
        return False
    norm = normalize_prompt(question["prompt"])
    return any(
        a.question["type"] == question["type"]
        and a.meta["source_excerpt"] == meta["source_excerpt"]
        and fuzz.token_set_ratio(norm, normalize_prompt(a.question["prompt"]))
        >= SAME_FACT_RATIO
        for a in accepted
    )


def unmet_minimums(
    options: GenerationOptions, accepted: list[Accepted]
) -> dict[str, int]:
    """How many more questions each type still needs to reach its minimum."""
    have: dict[str, int] = {}
    for a in accepted:
        have[a.question["type"]] = have.get(a.question["type"], 0) + 1
    return {
        t: n - have.get(t, 0)
        for t, n in options.min_per_type.items()
        if n > have.get(t, 0)
    }


def _absorb(
    outcome: Outcome,
    items: list[Any],
    *,
    options: GenerationOptions,
    count: int,
    normalized_source: str,
    seen: list[str],
) -> None:
    for item in items:
        if len(outcome.accepted) >= count:
            break
        try:
            raw = parse_raw(item)
            if raw.type not in options.question_types:
                raise Dropped("wrong_type")
            question = build_question(raw, options.grading_mode)
            validate_question(question)
            excerpt = check_excerpt(raw.source_excerpt, normalized_source)
            meta = make_meta(raw, question, excerpt=excerpt, setting=options.setting)
            if is_duplicate(question["prompt"], seen):
                raise Dropped("duplicate")
            if _same_fact(question, meta, [*outcome.accepted, *outcome.reserve]):
                raise Dropped("same_excerpt")
        except Dropped as drop:
            outcome.drop(drop.reason)
            continue
        seen.append(normalize_prompt(question["prompt"]))
        entry = Accepted(question, meta)
        # Keep room for types still below their minimum: a question that would use up a
        # reserved slot waits in `reserve` (it is used as a backfill at the end).
        after = [*outcome.accepted, entry]
        if len(after) + sum(unmet_minimums(options, after).values()) > count:
            outcome.reserve.append(entry)
            continue
        outcome.accepted.append(entry)


def _release_reserve(outcome: Outcome, options: GenerationOptions, count: int) -> None:
    """Move held-back questions into the draft once a reserved slot is no longer needed."""
    for held in list(outcome.reserve):
        after = [*outcome.accepted, held]
        if len(after) + sum(unmet_minimums(options, after).values()) <= count:
            outcome.accepted.append(held)
            outcome.reserve.remove(held)


async def run_generation(
    provider: Provider,
    *,
    options: GenerationOptions,
    count: int,
    source: str,
    existing_prompts: list[str] | None = None,
    feedback: str | None = None,
    timeout_seconds: float,
) -> Outcome:
    """Generate up to `count` verified questions. Raises AIProviderError if the first
    call fails (or a later one fails with nothing accepted yet)."""
    outcome = Outcome()
    normalized_source = normalize_text(source)
    seen = [normalize_prompt(p) for p in (existing_prompts or [])]

    while len(outcome.accepted) < count and outcome.calls < MAX_PROVIDER_CALLS:
        missing = count - len(outcome.accepted)
        round_index = outcome.calls
        prior = [a.question["prompt"] for a in [*outcome.accepted, *outcome.reserve]]
        needed = unmet_minimums(options, outcome.accepted)
        asked = options
        if needed and sum(needed.values()) >= missing:
            # Every open slot is reserved: ask for those types only.
            asked = options.model_copy(update={"question_types": list(needed)})
        system, user = build_prompts(
            options=asked,
            count=missing,
            source=source,
            existing_prompts=[*(existing_prompts or []), *prior],
            feedback=feedback,
            repair=round_index > 0,
            minimums=needed,
        )
        request = ProviderRequest(
            system=system,
            user=user,
            source_text=source,
            options=asked,
            minimums=needed,
            count=missing,
            round_index=round_index,
            existing_prompts=[*(existing_prompts or []), *prior],
            feedback=feedback,
        )
        outcome.calls += 1
        try:
            result = await run_with_timeout(
                provider.generate_questions(request), timeout_seconds
            )
        except AIProviderError:
            if outcome.accepted:
                outcome.stopped_early = True
                break
            raise
        outcome.input_tokens += result.input_tokens
        outcome.output_tokens += result.output_tokens
        if not outcome.title and result.title.strip():
            outcome.title = clean_line(result.title)[:255]
            outcome.description = clean_line(result.description)[:300]
        if result.unparsable:
            outcome.unparsable_rounds += 1
            continue
        _absorb(
            outcome,
            result.items,
            options=options,
            count=count,
            normalized_source=normalized_source,
            seen=seen,
        )
        _release_reserve(outcome, options, count)
    # A minimum that could not be met must not leave the draft short: use the held-back
    # questions, and tell the user which minimum was missed.
    for held in outcome.reserve:
        if len(outcome.accepted) >= count:
            break
        outcome.accepted.append(held)
    outcome.unmet = unmet_minimums(options, outcome.accepted)
    return outcome


def build_notes(outcome: Outcome, *, requested: int, setting: str) -> list[str]:
    """Plain-language disclosure for the review screen."""
    notes: list[str] = []
    produced = len(outcome.accepted)
    if produced < requested:
        notes.append(
            f"{produced} of {requested} requested questions could be generated and verified."
        )
    if outcome.calls > 1:
        n = outcome.calls - 1
        notes.append(
            f"The AI needed {n} repair round{'s' if n != 1 else ''} to fill the draft."
        )
    if outcome.unparsable_rounds:
        notes.append(
            f"{outcome.unparsable_rounds} AI response(s) could not be read and were skipped."
        )
    labels = {
        "invalid": "failed the game's validation rules",
        "unparsable": "were malformed",
        "ungrounded": "were dropped because their source excerpt was not found word-for-word in your text",
        "duplicate": "were duplicates",
        "answer_in_prompt": "gave away their own answer in the question text",
        "formula_answer": "needed a formula or symbol that cannot be typed as an answer",
        "number_not_in_source": "had a target number that is not in the source passage",
        "same_excerpt": "tested the same passage as another question of the same type",
        "wrong_type": "used a question type you did not allow",
    }
    other = 0
    for reason, n in outcome.drops.items():
        if reason in labels:
            notes.append(f"{n} generated question(s) {labels[reason]}.")
        else:
            other += n
    if other:
        notes.append(f"{other} generated question(s) were incomplete and were dropped.")
    ungrounded_kept = sum(
        1 for a in outcome.accepted if NOT_GROUNDED in a.meta["warnings"]
    )
    if ungrounded_kept and setting == "party":
        notes.append(
            f"{ungrounded_kept} question(s) are not grounded in your text; check them before saving."
        )
    for qtype, short in outcome.unmet.items():
        notes.append(
            f"Could not generate {short} of the requested {TYPE_LABELS.get(qtype, qtype)} "
            "question(s); the source may not support them."
        )
    if outcome.stopped_early:
        notes.append("A repair round failed, so the draft is partial.")
    return notes
