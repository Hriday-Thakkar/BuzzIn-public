"""
Deterministic mock provider (spec D1): no network, no cost. It derives schema-valid
questions from the source text, always with a verbatim `source_excerpt`.

Test markers inside the SOURCE text (stripped before generating):
    [[MOCK:MALFORMED]]   first round returns structurally invalid questions
    [[MOCK:BAD_EXCERPT]] every second question gets an excerpt that is not in the source
    [[MOCK:SLOW]]       sleeps past any sensible timeout
    [[MOCK:ERROR]]      raises a provider failure
"""

from __future__ import annotations

import asyncio
import math
import re
from typing import Any

from .pipeline import normalize_text
from .provider import AIProviderError, ProviderRequest, ProviderResult
from .schemas import RAW_QUESTION_DEFAULTS

MARKER = re.compile(r"\[\[MOCK:([A-Z_]+)\]\]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
_TERM = re.compile(r"[A-Za-z][A-Za-z\-]{5,}")
_NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?![\w])")
_STOPWORDS = {
    "because",
    "between",
    "through",
    "during",
    "before",
    "after",
    "should",
    "would",
    "could",
    "which",
    "their",
    "there",
    "these",
    "those",
    "about",
    "within",
    "without",
    "another",
    "however",
    "although",
    "something",
    "everything",
    "against",
    "around",
}
BAD_EXCERPT_TEXT = "This sentence does not appear anywhere in the supplied source text."


def _sentences(text: str) -> list[str]:
    flat = normalize_text(text)
    out = []
    for piece in _SENTENCE_SPLIT.split(flat):
        piece = piece.strip()
        if 25 <= len(piece) <= 300:
            out.append(piece)
    return out


def _terms(sentence: str) -> list[str]:
    seen: dict[str, str] = {}
    for m in _TERM.finditer(sentence):
        w = m.group(0).strip("-")
        if w.casefold() not in _STOPWORDS and len(w) >= 6:
            seen.setdefault(w.casefold(), w)
    return sorted(seen.values(), key=lambda w: (-len(w), sentence.index(w)))


def _blank(sentence: str, term: str) -> str:
    return sentence.replace(term, "_____", 1)


def _nice_ceiling(value: float) -> int:
    if value <= 0:
        return 10
    magnitude = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 5, 10):
        if step * magnitude >= value:
            return int(step * magnitude)
    return int(10 * magnitude)  # pragma: no cover


def _base(qtype: str, prompt: str, excerpt: str) -> dict[str, Any]:
    return {
        **RAW_QUESTION_DEFAULTS,
        "type": qtype,
        "prompt": prompt,
        "source_excerpt": excerpt,
        "confidence": "high",
    }


# Wordings per variant: later variants are only reached when earlier ones are used up
# (for example when one question is regenerated and its siblings are excluded).
_TF = (
    "True or false: ",
    "Is this statement true or false? ",
    "Decide: true or false? ",
)
_TF_COMPLETE = (
    "Do you agree with this statement? ",
    "Does this match your experience? ",
    "Would you say this is fair? ",
)
_MC = (
    "Which term completes this statement?",
    "Choose the word that fills the gap:",
    "Pick the missing term:",
)
_FIB = ("Fill in the blank:", "Complete the sentence:", "Supply the missing word:")
_MS = (
    "Select all the terms that appear in this statement:",
    "Which of these terms are used in this statement?",
    "Tick every term that this statement mentions:",
)
_NUM = (
    "Estimate the number that fills the blank:",
    "Roughly, what number belongs in the blank:",
    "Take your best guess at the missing number:",
)
VARIANTS = 3


def _build(
    qtype: str, i: int, k: int, sentences: list[str], complete: bool, v: int = 0
) -> dict | None:
    s = sentences[i]
    terms = _terms(s)
    if terms:
        terms = terms[v % len(terms) :] + terms[: v % len(terms)]
    others = [t for j, o in enumerate(sentences) if j != i for t in _terms(o)]

    if qtype == "true_false":
        if not terms:
            return None
        is_true = (i + k) % 2 == 0
        statement = s
        if not is_true:
            swap = next(
                (t for t in others if t.casefold() != terms[0].casefold()), None
            )
            if swap is None:
                return None
            statement = s.replace(terms[0], swap, 1)
        lead = (_TF_COMPLETE if complete else _TF)[v % VARIANTS]
        q = _base(qtype, lead + statement, s)
        q["tf_answer"] = is_true
        return q

    if qtype in ("multiple_choice", "fill_in_the_blank"):
        if not terms:
            return None
        term = terms[0]
        blanked = _blank(s, term)
        if qtype == "fill_in_the_blank":
            q = _base(qtype, f"{_FIB[v % VARIANTS]} {blanked}", s)
            q["accepted_answers"] = [term]
            return q
        distractors: list[str] = []
        for t in others:
            if t.casefold() != term.casefold() and t.casefold() not in {
                d.casefold() for d in distractors
            }:
                distractors.append(t)
            if len(distractors) == 3:
                break
        if len(distractors) < 2:
            return None
        options = [term, *distractors]
        q = _base(qtype, f"{_MC[v % VARIANTS]} {blanked}", s)
        q["options"] = options
        q["correct_indices"] = [0]
        return q

    if qtype == "multi_select":
        if len(terms) < 2:
            return None
        correct = terms[: min(3, len(terms))]
        here = {t.casefold() for t in _terms(s)}
        distractors = []
        for t in others:
            if t.casefold() not in here and t.casefold() not in {
                d.casefold() for d in distractors
            }:
                distractors.append(t)
            if len(distractors) == 2:
                break
        if not distractors:
            return None
        q = _base(qtype, f"{_MS[v % VARIANTS]} {s}", s)
        q["options"] = [*correct, *distractors]
        q["correct_indices"] = list(range(len(correct)))
        return q

    if qtype == "numeric_estimate":
        matches = list(_NUMBER.finditer(s))
        if not matches:
            return None
        m = matches[v % len(matches)]
        text = m.group(1).replace(",", "")
        try:
            target = float(text)
        except ValueError:
            return None
        hi = _nice_ceiling(target * 2 if target > 0 else 10)
        if not 0 <= target <= hi:
            return None
        after = re.match(r"\s+([A-Za-z]+)", s[m.end() :])
        q = _base(
            qtype,
            f"{_NUM[v % VARIANTS]} {s[: m.start()]}_____{s[m.end() :]}",
            s,
        )
        q["num_target"] = target
        q["num_min"] = 0
        q["num_max"] = hi
        q["num_full_tol"] = hi * 0.02
        q["num_partial_tol"] = hi * 0.1
        q["unit"] = after.group(1)[:20] if after else None
        return q
    return None


class MockProvider:
    name = "mock"
    model = "mock"

    async def generate_questions(self, request: ProviderRequest) -> ProviderResult:
        markers = set(MARKER.findall(request.source_text))
        source = MARKER.sub(" ", request.source_text)

        if "ERROR" in markers:
            raise AIProviderError("upstream", 500, "MockProviderError")
        if "SLOW" in markers:
            await asyncio.sleep(3600)

        sentences = _sentences(source)
        title = request.options.title_hint or (
            "Quiz: " + " ".join(sentences[0].split()[:5]).rstrip(".,;:")
            if sentences
            else "Quiz"
        )
        description = "Generated by the demo (mock) AI from the supplied text."

        if "MALFORMED" in markers and request.round_index == 0:
            bad = [
                {
                    **RAW_QUESTION_DEFAULTS,
                    "type": "multiple_choice",
                    "prompt": "",
                    "options": [],
                    "correct_indices": [7],
                    "source_excerpt": "",
                }
                for _ in range(request.count)
            ]
            return ProviderResult(
                items=[*bad, "not a question"], title=title, description=description
            )

        types = request.options.question_types
        complete = request.options.grading_mode == "COMPLETENESS"
        taken = {" ".join(p.casefold().split()) for p in request.existing_prompts}
        items: list[dict] = []
        for qtype, need in request.minimums.items():  # the required mix comes first
            got = 0
            for v in range(VARIANTS):
                for i in range(len(sentences)):
                    if got >= need or len(items) >= request.count:
                        break
                    q = _build(qtype, i, 0, sentences, complete, v)
                    if q is None:
                        continue
                    key = " ".join(q["prompt"].casefold().split())
                    if key in taken:
                        continue
                    taken.add(key)
                    items.append(q)
                    got += 1
        for v in range(VARIANTS):
            for k in range(len(types)):
                for i in range(len(sentences)):
                    if len(items) >= request.count:
                        break
                    qtype = types[(i + k) % len(types)]
                    if (
                        k == 0
                        and "numeric_estimate" in types
                        and _NUMBER.search(sentences[i])
                    ):
                        qtype = "numeric_estimate"  # numbers are rare: use them
                    q = _build(qtype, i, k, sentences, complete, v)
                    if q is None:
                        continue
                    key = " ".join(q["prompt"].casefold().split())
                    if key in taken:
                        continue
                    taken.add(key)
                    items.append(q)
        if "BAD_EXCERPT" in markers:
            for n, q in enumerate(items):
                if n % 2 == 1:
                    q["source_excerpt"] = BAD_EXCERPT_TEXT
        return ProviderResult(items=items, title=title, description=description)
