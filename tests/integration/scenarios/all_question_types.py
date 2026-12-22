"""
Core coverage scenarios: every question type × grading combination, with
players that answer correctly, incorrectly, and not at all.

Adding a new question type:
  1. Add a QuestionSpec for it here.
  2. Add a corresponding case to engine/scoring.py:compute_question_score().
  3. The test_game_flow parametrize picks it up automatically.
"""
from __future__ import annotations

from ..engine.scoring import (
    CANVAS_IMAGE_PLACEHOLDER,
    GameScenario,
    PlayerScript,
    QuestionSpec,
)

# ---------------------------------------------------------------------------
# Reusable question specs — multiple_choice and true_false
# ---------------------------------------------------------------------------

# Multiple-choice ACCURACY — correct answer is index 1 (Mercury, 1000 pts)
MC_ACCURACY = QuestionSpec(
    type="multiple_choice",
    grading_type="ACCURACY",
    prompt="Which planet is closest to the Sun?",
    config={"options": ["Venus", "Mercury", "Mars", "Earth"]},
    answer_data={"answer_points": [0, 1000, 0, 0]},
    points_value=1000,
)

# Multiple-choice COMPLETENESS — any answer earns full points
MC_COMPLETENESS = QuestionSpec(
    type="multiple_choice",
    grading_type="COMPLETENESS",
    prompt="Which of these is your favourite colour?",
    config={"options": ["Red", "Blue", "Green"]},
    answer_data={"answer_points": [1000, 1000, 1000]},
    points_value=1000,
)

# True/False ACCURACY — correct answer is True (1000 pts)
TF_ACCURACY_TRUE = QuestionSpec(
    type="true_false",
    grading_type="ACCURACY",
    prompt="Water boils at 100 °C at sea level.",
    config={},
    answer_data={"answer_points": {"true": 1000, "false": 0}},
    points_value=1000,
)

# True/False ACCURACY — correct answer is False (1000 pts)
TF_ACCURACY_FALSE = QuestionSpec(
    type="true_false",
    grading_type="ACCURACY",
    prompt="The Great Wall of China is visible from space with the naked eye.",
    config={},
    answer_data={"answer_points": {"true": 0, "false": 1000}},
    points_value=1000,
)

# True/False COMPLETENESS — any answer earns full points
TF_COMPLETENESS = QuestionSpec(
    type="true_false",
    grading_type="COMPLETENESS",
    prompt="Would you visit Mars if given the chance?",
    config={},
    answer_data={"answer_points": {"true": 1000, "false": 1000}},
    points_value=1000,
)

# MC ACCURACY with many options — tests 10-option questions
MC_MANY_OPTIONS = QuestionSpec(
    type="multiple_choice",
    grading_type="ACCURACY",
    prompt="Which country has the largest land area?",
    config={"options": [
        "Canada", "Russia", "China", "USA",
        "Brazil", "Australia", "India", "Argentina",
        "Kazakhstan", "Algeria",
    ]},
    # Russia (index 1) is correct
    answer_data={"answer_points": [0, 1000, 0, 0, 0, 0, 0, 0, 0, 0]},
    points_value=1000,
)

# ---------------------------------------------------------------------------
# Reusable question specs — fill_in_the_blank
# ---------------------------------------------------------------------------

# FITB ACCURACY, editDistance=0: only exact (case-insensitive, whitespace-normalised)
# matches are accepted.
FITB_ACCURACY_EXACT = QuestionSpec(
    type="fill_in_the_blank",
    grading_type="ACCURACY",
    prompt="What chess piece can only move diagonally?",
    config={"maxLength": 30},
    answer_data={"acceptedAnswers": ["bishop"], "answerPoints": [1000], "editDistance": 0},
    points_value=1000,
)

# FITB ACCURACY, editDistance=1: one-character typos are forgiven.
# "Nill" (edit distance 1 from "nile") should earn full points.
FITB_ACCURACY_FUZZY = QuestionSpec(
    type="fill_in_the_blank",
    grading_type="ACCURACY",
    prompt="What is the name of the longest river in Africa?",
    config={"maxLength": 30},
    answer_data={"acceptedAnswers": ["Nile", "the Nile"], "answerPoints": [1000, 1000], "editDistance": 1},
    points_value=1000,
)

# FITB COMPLETENESS: any non-empty answer earns full points; no correct answer.
FITB_COMPLETENESS = QuestionSpec(
    type="fill_in_the_blank",
    grading_type="COMPLETENESS",
    prompt="Name your favourite season.",
    config={"maxLength": 30},
    answer_data={},
    points_value=1000,
)

# ---------------------------------------------------------------------------
# Player answer helpers
# ---------------------------------------------------------------------------

def _correct(q: QuestionSpec) -> dict:
    """Return the first correct answer for a question."""
    if q.type == "multiple_choice":
        pts = q.answer_data["answer_points"]
        idx = next(i for i, p in enumerate(pts) if p == q.points_value)
        return {"selectedIndex": idx}
    if q.type == "true_false":
        pts = q.answer_data["answer_points"]
        correct_val = pts.get("true", 0) >= q.points_value
        return {"selectedValue": correct_val}
    if q.type == "fill_in_the_blank":
        return {"text": q.answer_data["acceptedAnswers"][0]}
    raise NotImplementedError(f"No _correct helper for type {q.type!r}")


def _wrong(q: QuestionSpec) -> dict:
    """Return a wrong answer for a question."""
    if q.type == "multiple_choice":
        pts = q.answer_data["answer_points"]
        idx = next(i for i, p in enumerate(pts) if p < q.points_value)
        return {"selectedIndex": idx}
    if q.type == "true_false":
        pts = q.answer_data["answer_points"]
        correct_val = pts.get("true", 0) >= q.points_value
        return {"selectedValue": not correct_val}
    if q.type == "fill_in_the_blank":
        # "xxxxxxxx" has high edit distance from any realistic answer
        return {"text": "xxxxxxxx"}
    raise NotImplementedError(f"No _wrong helper for type {q.type!r}")


def _any(q: QuestionSpec) -> dict:
    """Return any valid answer (used for COMPLETENESS questions)."""
    if q.type == "multiple_choice":
        return {"selectedIndex": 0}
    if q.type == "true_false":
        return {"selectedValue": True}
    if q.type == "fill_in_the_blank":
        return {"text": "anything"}
    raise NotImplementedError(f"No _any helper for type {q.type!r}")


# ---------------------------------------------------------------------------
# Scenarios — multiple_choice / true_false (existing)
# ---------------------------------------------------------------------------

ALL_TYPES = GameScenario(
    name="all_types_and_grading",
    description=(
        "One question of every type×grading combination. "
        "Four players: all-correct, all-wrong, all-skip, mixed."
    ),
    questions=[
        MC_ACCURACY,
        MC_COMPLETENESS,
        TF_ACCURACY_TRUE,
        TF_ACCURACY_FALSE,
        TF_COMPLETENESS,
        MC_MANY_OPTIONS,
    ],
    player_scripts=[
        # Player 0 — answers every question correctly / with any valid answer
        PlayerScript(responses=[
            _correct(MC_ACCURACY),
            _any(MC_COMPLETENESS),
            _correct(TF_ACCURACY_TRUE),
            _correct(TF_ACCURACY_FALSE),
            _any(TF_COMPLETENESS),
            _correct(MC_MANY_OPTIONS),
        ]),
        # Player 1 — answers every question wrong (COMPLETENESS still earns pts)
        PlayerScript(responses=[
            _wrong(MC_ACCURACY),
            _any(MC_COMPLETENESS),    # wrong answer still earns on COMPLETENESS
            _wrong(TF_ACCURACY_TRUE),
            _wrong(TF_ACCURACY_FALSE),
            _any(TF_COMPLETENESS),
            _wrong(MC_MANY_OPTIONS),
        ]),
        # Player 2 — skips every question
        PlayerScript(responses=[None, None, None, None, None, None]),
        # Player 3 — mixed: some correct, some wrong, some skipped
        PlayerScript(responses=[
            _correct(MC_ACCURACY),      # correct
            None,                        # skip COMPLETENESS
            _wrong(TF_ACCURACY_TRUE),   # wrong
            None,                        # skip ACCURACY
            _any(TF_COMPLETENESS),      # answered
            _correct(MC_MANY_OPTIONS),  # correct
        ]),
    ],
)


SINGLE_PLAYER = GameScenario(
    name="single_player_all_correct",
    description="One player answers every question correctly. Simplest smoke test.",
    questions=[MC_ACCURACY, TF_ACCURACY_TRUE, TF_ACCURACY_FALSE, MC_COMPLETENESS],
    player_scripts=[
        PlayerScript(responses=[
            _correct(MC_ACCURACY),
            _correct(TF_ACCURACY_TRUE),
            _correct(TF_ACCURACY_FALSE),
            _any(MC_COMPLETENESS),
        ]),
    ],
)


# ---------------------------------------------------------------------------
# Scenario — fill_in_the_blank (all variations)
# ---------------------------------------------------------------------------

FITB_TYPES = GameScenario(
    name="fill_in_the_blank_variations",
    description=(
        "Three FITB questions (exact-match ACCURACY, fuzzy ACCURACY, COMPLETENESS). "
        "Four players exercise: exact match, case-insensitive match, whitespace "
        "normalisation, within-edit-distance match, wrong answer, and skip."
    ),
    questions=[FITB_ACCURACY_EXACT, FITB_ACCURACY_FUZZY, FITB_COMPLETENESS],
    player_scripts=[
        # Player 0 — exact correct answers on every question
        #   Q1: "bishop"  → exact match → 1000 pts
        #   Q2: "Nile"    → exact match → 1000 pts
        #   Q3: "summer"  → COMPLETENESS → 1000 pts
        PlayerScript(responses=[
            {"text": "bishop"},
            {"text": "Nile"},
            {"text": "summer"},
        ]),

        # Player 1 — case-insensitive and within-edit-distance variations
        #   Q1: "BISHOP"  → case-normalised to "bishop" → exact match → 1000 pts
        #   Q2: "Nill"    → normalised "nill"; levenshtein("nill","nile")=1 ≤ 1 → 1000 pts
        #   Q3: "WINTER"  → COMPLETENESS, any text → 1000 pts
        PlayerScript(responses=[
            {"text": "BISHOP"},
            {"text": "Nill"},
            {"text": "WINTER"},
        ]),

        # Player 2 — whitespace-normalised correct, wrong on fuzzy, correct on completeness
        #   Q1: "  bishop  " → stripped to "bishop" → exact match → 1000 pts
        #   Q2: "Amazon"     → "amazon"; levenshtein("amazon","nile")=5 > 1 → 0 pts
        #   Q3: "pizza"      → COMPLETENESS → 1000 pts
        PlayerScript(responses=[
            {"text": "  bishop  "},
            {"text": "Amazon"},
            {"text": "pizza"},
        ]),

        # Player 3 — wrong answer on exact, skip on fuzzy, skip on completeness
        #   Q1: "rook"  → "rook"; levenshtein("rook","bishop")=5 > 0 → 0 pts
        #   Q2: None    → skip → 0 pts
        #   Q3: None    → skip → 0 pts (even COMPLETENESS scores 0 for no answer)
        PlayerScript(responses=[
            {"text": "rook"},
            None,
            None,
        ]),
    ],
)


# ---------------------------------------------------------------------------
# image_labeling (T7, canvas): 3 spots, 4 labels (1 distractor), 900 pts so
# partial credit is exact (300 per spot)
# ---------------------------------------------------------------------------

_LABELING_CONFIG = {
    "canvas_image_id": CANVAS_IMAGE_PLACEHOLDER,
    "canvas_image_alt": "Diagram of the human heart",
    "spots": [
        {"id": "spotaorta", "x": 0.30, "y": 0.20},
        {"id": "spotatrium", "x": 0.70, "y": 0.35},
        {"id": "spotvalve", "x": 0.50, "y": 0.75},
    ],
    "labels": [
        {"id": "lblaorta", "text": "Aorta"},
        {"id": "lblatrium", "text": "Right atrium"},
        {"id": "lblvalve", "text": "Mitral valve"},
        {"id": "lblvein", "text": "Pulmonary vein"},
    ],
}
_LABELING_CORRECT = {
    "spotaorta": "lblaorta",
    "spotatrium": "lblatrium",
    "spotvalve": "lblvalve",
}

LABELING_ACCURACY = QuestionSpec(
    type="image_labeling",
    grading_type="ACCURACY",
    prompt="Label the parts of the heart.",
    config=_LABELING_CONFIG,
    answer_data={"correct": _LABELING_CORRECT},
    points_value=900,
    time_limit_seconds=60,
)

LABELING_COMPLETENESS = QuestionSpec(
    type="image_labeling",
    grading_type="COMPLETENESS",
    prompt="Label any part of the heart you know.",
    config=_LABELING_CONFIG,
    answer_data={"correct": _LABELING_CORRECT},
    points_value=900,
    time_limit_seconds=60,
)

LABELING_TYPES = GameScenario(
    name="image_labeling_partial_credit",
    description=(
        "image_labeling under ACCURACY (partial credit per spot, distractors) and "
        "COMPLETENESS (any placement earns full points)."
    ),
    questions=[LABELING_ACCURACY, LABELING_COMPLETENESS],
    player_scripts=[
        # Player 0 — full board, then one placement → 900 + 900
        PlayerScript(responses=[
            {"placements": dict(_LABELING_CORRECT)},
            {"placements": {"spotvalve": "lblvein"}},
        ]),
        # Player 1 — 2 of 3 right (the distractor on the valve) → 600 + 900
        PlayerScript(responses=[
            {"placements": {
                "spotaorta": "lblaorta",
                "spotatrium": "lblatrium",
                "spotvalve": "lblvein",
            }},
            {"placements": dict(_LABELING_CORRECT)},
        ]),
        # Player 2 — labels swapped, none right → 0; skips the second → 0
        PlayerScript(responses=[
            {"placements": {"spotaorta": "lblatrium", "spotatrium": "lblaorta"}},
            None,
        ]),
    ],
)


# ---------------------------------------------------------------------------
# numeric_estimate (T7, docs/plans/numeric-estimate.md)
#
# points_value 1000 with partial fractions 0.5 and 0.25: their products (500, 250)
# are stored exactly by the points column (a single-precision FLOAT), so
# test_game_flow's exact `==` assertions hold without being loosened.
# ---------------------------------------------------------------------------

NUMERIC_TIERS = QuestionSpec(
    type="numeric_estimate",
    grading_type="ACCURACY",
    prompt="Estimate the height of the Eiffel Tower in metres.",
    config={"min": 0, "max": 100, "unit": "m"},
    answer_data={
        "target": 50,
        "full_tolerance": 5,
        "partial_tolerance": 20,
        "partial_fraction": 0.5,
    },
    points_value=1000,
)

# The float trap: in binary floats abs(0.4 - 0.1) is 0.30000000000000004 > 0.3, so a
# raw-float rule would refuse full credit for 0.4. 0.6 is exactly on the partial edge.
NUMERIC_EDGES = QuestionSpec(
    type="numeric_estimate",
    grading_type="ACCURACY",
    prompt="Estimate the correlation shown in the scatter plot.",
    config={"min": 0, "max": 1},
    answer_data={
        "target": 0.1,
        "full_tolerance": 0.3,
        "partial_tolerance": 0.5,
        "partial_fraction": 0.25,
    },
    points_value=1000,
)

NUMERIC_COMPLETENESS = QuestionSpec(
    type="numeric_estimate",
    grading_type="COMPLETENESS",
    prompt="Guess the temperature outside right now.",
    config={"min": -40, "max": 50, "unit": "°C"},
    answer_data={},
    points_value=1000,
)

NUMERIC_TYPES = GameScenario(
    name="numeric_estimate_tiers_and_edges",
    description=(
        "numeric_estimate: full, partial and no credit; inclusive edges; the float "
        "trap (0.4 vs target 0.1 +/- 0.3); COMPLETENESS (any in-range number)."
    ),
    questions=[NUMERIC_TIERS, NUMERIC_EDGES, NUMERIC_COMPLETENESS],
    player_scripts=[
        # Player 0 — exact; the float-trap value (full credit); any number → 3000
        PlayerScript(responses=[{"value": 50}, {"value": 0.4}, {"value": -40}]),
        # Player 1 — partial band (500); exactly on the partial edge (250); 1000
        PlayerScript(responses=[{"value": 60}, {"value": 0.6}, {"value": 50}]),
        # Player 2 — outside both bands (0, 0); the COMPLETENESS answer still pays
        PlayerScript(responses=[{"value": 95}, {"value": 0.61}, {"value": 0}]),
        # Player 3 — on the full edge (1000); no answer to the second; skips the third
        PlayerScript(responses=[{"value": 55}, None, None]),
    ],
)


SCENARIOS: list[GameScenario] = [
    ALL_TYPES,
    SINGLE_PLAYER,
    FITB_TYPES,
    LABELING_TYPES,
    NUMERIC_TYPES,
]
