"""
The sample games under sample_games/ (T6), checked without Docker.

- Every question in every file passes the real QuestionCreate validation, so a file can't
  quietly drift out of the schema.
- For the member-authored games (files named `hriday_*`), the T6 coverage rules hold, and
  every ACCURACY answer key is *right*, in two senses. Consistent: scoring the question's correct answer with the real
  `calculate_score` earns full points, a deliberately wrong one earns less, a numeric guess in
  the partial band earns half, and a COMPLETENESS question pays any answer. A typo in an index
  would import fine and then mark the right answer wrong; this catches that. And true: the
  facts table below states what the right answer to each question actually is, so a key that is
  internally consistent but points at the wrong option still fails.

Run from the repo root with `PYTHONPATH=backend python -m pytest tests/unit -q`.
"""
from __future__ import annotations

import json
import pathlib
from types import SimpleNamespace

import pytest

from app.schemas.admin import QuestionCreate
from app.services.game_service import calculate_score

SAMPLES = pathlib.Path(__file__).resolve().parents[2] / "sample_games"
ALL_FILES = sorted(SAMPLES.glob("*.json"))
HRIDAY_FILES = sorted(SAMPLES.glob("hriday_*.json"))
AMIAH_FILES = sorted(SAMPLES.glob("amiah_*.json"))
# Both members' games get the same coverage, answer-key and facts checks.
MEMBER_FILES = HRIDAY_FILES + AMIAH_FILES
CLASSIC = {"multiple_choice", "true_false", "fill_in_the_blank", "multi_select"}
# A stand-in for the image id a v2 bundle's local key (img1) is remapped to on import.
STAND_IN_IMAGE_ID = "11111111-1111-4111-8111-111111111111"


# What the right answer to each ACCURACY question actually is, keyed by a phrase in the prompt.
# Without this the key test would only prove the key and the scorer agree with each other.
FACTS = {
    "Which command creates a local copy": {"correct": ["git clone"]},
    "records a snapshot of the staged files": {"true": True},
    "good commit practices": {"correct": [
        "Make each commit one logical change",
        "Write a short, descriptive message in the imperative mood",
    ]},
    "subject line": {"target": 50},
    "full SHA-1 commit hash": {"target": 40},
    "Which Git command lists changed": {"accepted": ["git status", "status"]},
    "Label the four places": {"mapping": {
        "spotwdir": "Working directory", "spotstage": "Staging area",
        "spotlocal": "Local repository", "spotremote": "Remote repository",
    }},
    "Red Planet": {"correct": ["Mars"]},
    "banana is a berry": {"true": True},
    "capital city of Australia": {"accepted": ["Canberra"]},
    "Which of these animals are mammals": {"correct": ["Dolphin", "Bat"]},
    "keys does a standard modern piano": {"target": 88},
    "first iPhone released": {"target": 2007},
    "bones are in the adult human body": {"target": 206},
    "members of the United Nations": {"target": 193},
    # amiah_cells_classroom
    "powerhouse of the cell": {"correct": ["Mitochondria"]},
    "Plant cells have a cell wall": {"true": True},
    "genetic instructions": {"accepted": ["DNA", "deoxyribonucleic acid"]},
    "found in plant cells but not in animal cells": {"correct": ["Cell wall", "Chloroplast"]},
    "chromosomes are in a typical human body cell": {"target": 46},
    "Label the parts of this animal cell": {"mapping": {
        "spotnucleus": "Nucleus", "spotmembrane": "Cell membrane",
        "spotmito": "Mitochondrion", "spotribo": "Ribosome",
    }},
    "red blood cells have a nucleus": {"true": False},
    "make glucose from light energy": {"correct": ["Photosynthesis"]},
    # amiah_food_frenzy_party
    "a tomato is a fruit": {"true": True},
    "main ingredient of marzipan": {"correct": ["Almond"]},
    "gives many curries their colour": {"accepted": ["turmeric"]},
    "Which of these are pasta shapes": {"correct": ["Penne", "Farfalle"]},
    "first Michelin Guide": {"target": 1900},
    "Label the toppings on this pizza": {"mapping": {
        "spotpepper": "Pepperoni", "spotmush": "Mushroom",
        "spotolive": "Black olive", "spotbasil": "Basil",
    }},
    "McDonald brothers open their first restaurant": {"target": 1940},
    "the kipferl": {"correct": ["Austria"]},
}


def _load(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _as_question(q: dict) -> SimpleNamespace:
    return SimpleNamespace(
        type=q["type"],
        grading_type=q["grading_type"],
        answer_data=q["answer_data"],
        points_value=q["points_value"],
        config=q["config"],
    )


def _correct(q: dict) -> dict:
    a, kind = q["answer_data"], q["type"]
    if kind == "multiple_choice":
        points = a["answer_points"]
        return {"selectedIndex": points.index(max(points))}
    if kind == "true_false":
        return {"selectedValue": a["answer_points"]["true"] > a["answer_points"]["false"]}
    if kind == "fill_in_the_blank":
        return {"text": a["acceptedAnswers"][0]}
    if kind == "multi_select":
        return {"selectedIndices": [i for i, p in enumerate(a["answer_points"]) if p > 0]}
    if kind == "numeric_estimate":
        return {"value": a["target"]}
    return {"placements": dict(a["correct"])}  # image_labeling


def _wrong(q: dict) -> dict:
    a, kind, config = q["answer_data"], q["type"], q["config"]
    if kind == "multiple_choice":
        points = a["answer_points"]
        return {"selectedIndex": points.index(min(points))}
    if kind == "true_false":
        return {"selectedValue": not (a["answer_points"]["true"] > a["answer_points"]["false"])}
    if kind == "fill_in_the_blank":
        return {"text": "zzzzzzzzzzzzzz"}
    if kind == "multi_select":
        return {"selectedIndices": [i for i, p in enumerate(a["answer_points"]) if p < 0]}
    if kind == "numeric_estimate":
        far = config["min"] if abs(config["min"] - a["target"]) > abs(config["max"] - a["target"]) else config["max"]
        return {"value": far}
    first, second = list(a["correct"].items())[:2]  # image_labeling: swap two labels
    return {"placements": {first[0]: second[1], second[0]: first[1]}}


def _any_answer(q: dict) -> dict:
    return {
        "multiple_choice": {"selectedIndex": 0},
        "true_false": {"selectedValue": True},
        "fill_in_the_blank": {"text": "anything"},
        "multi_select": {"selectedIndices": [0]},
        "numeric_estimate": {"value": 0},
    }[q["type"]]


def _question_ids():
    return [
        pytest.param(path, n, id=f"{path.stem}-Q{n}")
        for path in MEMBER_FILES
        for n in range(1, len(_load(path)["questions"]) + 1)
    ]


@pytest.mark.parametrize("path", ALL_FILES, ids=lambda p: p.stem)
def test_every_question_in_every_sample_file_is_valid(path):
    data = _load(path)
    assert data["format"] == "buzzer/game" and data["version"] in (1, 2)
    assert data["questions"], "an empty game is not a game"
    for n, q in enumerate(data["questions"], start=1):
        q = dict(q, config=dict(q["config"]))
        if "canvas_image_id" in q["config"]:
            q["config"]["canvas_image_id"] = STAND_IN_IMAGE_ID
        try:
            QuestionCreate(**q)
        except Exception as exc:  # noqa: BLE001 - report which question, whatever the error
            pytest.fail(f"{path.name} question {n}: {exc}")


def test_there_are_two_member_games_and_they_are_distinctly_named():
    assert len(HRIDAY_FILES) == 2
    stems = {p.stem for p in HRIDAY_FILES}
    assert stems == {"hriday_git_fundamentals_classroom", "hriday_estimate_off_party"}


@pytest.mark.parametrize("path", MEMBER_FILES, ids=lambda p: p.stem)
def test_member_games_cover_every_classic_type_and_both_grading_modes(path):
    questions = _load(path)["questions"]
    assert CLASSIC <= {q["type"] for q in questions}
    assert {q["grading_type"] for q in questions} == {"ACCURACY", "COMPLETENESS"}


def test_the_member_games_together_use_both_new_question_types():
    used = {q["type"] for path in HRIDAY_FILES for q in _load(path)["questions"]}
    assert {"numeric_estimate", "image_labeling"} <= used


def test_the_game_with_an_image_is_version_2_and_carries_it():
    classroom = _load(SAMPLES / "hriday_git_fundamentals_classroom.json")
    assert classroom["version"] == 2
    key = next(q["config"]["canvas_image_id"] for q in classroom["questions"] if q["type"] == "image_labeling")
    assert key in classroom["images"] and classroom["images"][key]["data_base64"]
    party = _load(SAMPLES / "hriday_estimate_off_party.json")
    assert party["version"] == 1 and "images" not in party  # no images, so the original format


@pytest.mark.parametrize("path, n", _question_ids())
def test_every_answer_key_is_right(path, n):
    q = _load(path)["questions"][n - 1]
    question = _as_question(q)
    if q["grading_type"] == "COMPLETENESS":
        result = calculate_score(question, _any_answer(q))
        assert result.points_awarded == q["points_value"], "COMPLETENESS must pay any answer"
        return
    right = calculate_score(question, _correct(q))
    assert right.is_correct and right.points_awarded == pytest.approx(q["points_value"])
    wrong = calculate_score(question, _wrong(q))
    assert wrong.points_awarded < q["points_value"]
    if q["type"] == "numeric_estimate":
        t = q["answer_data"]
        inside_partial = t["target"] + (t["full_tolerance"] + t["partial_tolerance"]) / 2
        partial = calculate_score(question, {"value": inside_partial})
        assert partial.points_awarded == pytest.approx(q["points_value"] * t["partial_fraction"])
        assert not partial.is_correct


def _accuracy_questions():
    return [
        pytest.param(path, q, id=f"{path.stem}-{q['prompt'][:40]}")
        for path in MEMBER_FILES
        for q in _load(path)["questions"]
        if q["grading_type"] == "ACCURACY"
    ]


@pytest.mark.parametrize("path, q", _accuracy_questions())
def test_every_answer_key_matches_the_facts(path, q):
    matches = [fact for phrase, fact in FACTS.items() if phrase in q["prompt"]]
    assert len(matches) == 1, f"{q['prompt']!r} has no (or an ambiguous) entry in FACTS"
    fact, a, config = matches[0], q["answer_data"], q["config"]
    if "target" in fact:
        assert a["target"] == fact["target"]
    elif "accepted" in fact:
        assert a["acceptedAnswers"] == fact["accepted"]
    elif "true" in fact:
        assert (a["answer_points"]["true"] > a["answer_points"]["false"]) is fact["true"]
    elif "mapping" in fact:
        texts = {label["id"]: label["text"] for label in config["labels"]}
        assert {spot: texts[label] for spot, label in a["correct"].items()} == fact["mapping"]
    else:
        options = config["options"]
        points = a["answer_points"]
        winners = (
            [options[points.index(max(points))]]
            if q["type"] == "multiple_choice"
            else [o for o, p in zip(options, points) if p > 0]
        )
        assert sorted(winners) == sorted(fact["correct"])


def test_amiahs_two_games_are_distinctly_named():
    stems = {p.stem for p in AMIAH_FILES}
    assert stems == {"amiah_cells_classroom", "amiah_food_frenzy_party"}


@pytest.mark.parametrize("path", AMIAH_FILES, ids=lambda p: p.stem)
def test_each_amiah_game_uses_both_new_types_and_carries_its_image(path):
    """Stricter than T6 asks (one game per member): each of these games uses both."""
    game = _load(path)
    assert {"numeric_estimate", "image_labeling"} <= {q["type"] for q in game["questions"]}
    assert game["version"] == 2
    for q in game["questions"]:
        if q["type"] == "image_labeling":
            key = q["config"]["canvas_image_id"]
            assert key in game["images"] and game["images"][key]["data_base64"]
