"""
Unit tests for the numeric_estimate question type (T7, the party type;
docs/plans/numeric-estimate.md), with no Docker.

Part 1 tests the pure module `schemas/numeric_estimate.py`: numbers, validation,
scoring, bins, labels, display strings, the reveal.
Part 2 tests the gateway's submit path with fakes (the running server cannot be
made to fail from an integration test): rejection claims nothing, the answer is
normalised and timed by the server, scoring is claim-first, and a failed score
undoes the claim.

Run from the repo root with `PYTHONPATH=backend python -m pytest tests/unit -q`.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas import numeric_estimate as ne
from app.schemas.admin import QuestionCreate
from app.services import state_service
from app.websocket import gateway

CONFIG = {"min": 0, "max": 100}
ANSWER = {
    "target": 50,
    "full_tolerance": 5,
    "partial_tolerance": 20,
    "partial_fraction": 0.5,
}


def validate(config=None, answer=None, grading="ACCURACY"):
    ne.validate_numeric_estimate(
        CONFIG if config is None else config,
        ANSWER if answer is None else answer,
        grading,
    )


# ---------------------------------------------------------------------------
# is_number
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("x", [0, -0.0, 5, 1.5, -3, 1e12, -1e12, 0.1 + 0.2])
def test_is_number_accepts(x):
    assert ne.is_number(x)


@pytest.mark.parametrize(
    "x",
    [
        True,
        False,
        None,
        "5",
        [],
        {},
        float("nan"),
        float("inf"),
        float("-inf"),
        1e12 + 1,
        10**400,
        -(10**400),
    ],
)
def test_is_number_rejects_and_never_raises(x):
    # math.isfinite(10**400) raises OverflowError; is_number must just say no.
    assert ne.is_number(x) is False


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_validation_accepts_minimal_accuracy_and_completeness():
    validate(CONFIG, {"target": 5, "full_tolerance": 0})
    validate(CONFIG, {}, grading="COMPLETENESS")
    validate(CONFIG, ANSWER)


def test_validation_is_decimal_not_float():
    # In floats 0.7 - 0.4 is 0.29999999999999993, so a tolerance of 0.3 would be
    # "larger than the range". In Decimal it is exactly the range.
    validate({"min": 0.4, "max": 0.7}, {"target": 0.5, "full_tolerance": 0.3})


@pytest.mark.parametrize(
    "unit", [None, "", "floors", "°C", "m²", "🙂" * 20, "a b"]
)  # a 20-code-point emoji unit is fine: the server counts code points
def test_unit_accepted(unit):
    cfg = dict(CONFIG)
    if unit is not None:
        cfg["unit"] = unit
    validate(cfg)


@pytest.mark.parametrize(
    "unit",
    [
        5,
        ["x"],
        "x" * 21,
        "🙂" * 21,
        " floors",
        "floors ",
        "a\nb",
        "\x85",
        "a‮b",
    ],
)
def test_unit_rejected(unit):
    with pytest.raises(ValueError):
        validate({**CONFIG, "unit": unit})


CONFIG_REJECTS = {
    "missing min": {"max": 10},
    "missing max": {"min": 0},
    "min == max": {"min": 5, "max": 5},
    "min > max": {"min": 9, "max": 1},
    "bool min": {"min": True, "max": 10},
    "string max": {"min": 0, "max": "10"},
    "nan": {"min": float("nan"), "max": 10},
    "infinity": {"min": 0, "max": float("inf")},
    "huge int min": {"min": 10**400, "max": 10**401},
    "over 1e12": {"min": 0, "max": 2e12},
    "foreign target key": {"min": 0, "max": 1, "target": 0.5},
    "foreign key": {"min": 0, "max": 1, "options": ["a"]},
    "range too narrow (absolute)": {"min": 0, "max": 1e-300},
    "range too narrow (relative)": {"min": 1e12 - 1, "max": 1e12},
}


@pytest.mark.parametrize("config", CONFIG_REJECTS.values(), ids=CONFIG_REJECTS)
def test_config_rejects(config):
    with pytest.raises(ValueError):
        validate(config)


@pytest.mark.parametrize(
    "config",
    [
        {"min": 1000000, "max": 1000010},
        {"min": 2020.5, "max": 2025.5},
        {"min": 0.000001, "max": 0.000002},
    ],
)
def test_narrow_but_legitimate_ranges_are_accepted(config):
    validate(config, {"target": config["min"], "full_tolerance": 0})


def test_config_rules_apply_under_completeness_too():
    with pytest.raises(ValueError):
        validate({"min": 5, "max": 5}, {}, grading="COMPLETENESS")


ANSWER_REJECTS = {
    "missing target": {"full_tolerance": 1},
    "missing full_tolerance": {"target": 5},
    "bool target": {"target": True, "full_tolerance": 1},
    "target below min": {"target": -1, "full_tolerance": 1},
    "target above max": {"target": 101, "full_tolerance": 1},
    "negative tolerance": {"target": 5, "full_tolerance": -1},
    "tolerance wider than range": {"target": 5, "full_tolerance": 101},
    "huge int tolerance": {"target": 5, "full_tolerance": 10**400},
    "partial <= full": {
        "target": 5,
        "full_tolerance": 5,
        "partial_tolerance": 5,
        "partial_fraction": 0.5,
    },
    "partial wider than range": {
        "target": 5,
        "full_tolerance": 5,
        "partial_tolerance": 101,
        "partial_fraction": 0.5,
    },
    "fraction 0": {
        "target": 5,
        "full_tolerance": 1,
        "partial_tolerance": 5,
        "partial_fraction": 0,
    },
    "fraction 1": {
        "target": 5,
        "full_tolerance": 1,
        "partial_tolerance": 5,
        "partial_fraction": 1,
    },
    "fraction 2": {
        "target": 5,
        "full_tolerance": 1,
        "partial_tolerance": 5,
        "partial_fraction": 2,
    },
    "tolerance without fraction": {
        "target": 5,
        "full_tolerance": 1,
        "partial_tolerance": 5,
    },
    "fraction without tolerance": {
        "target": 5,
        "full_tolerance": 1,
        "partial_fraction": 0.5,
    },
    "typo key": {"target": 5, "full_tolerence": 1},
}


@pytest.mark.parametrize("answer", ANSWER_REJECTS.values(), ids=ANSWER_REJECTS)
def test_answer_data_rejects(answer):
    with pytest.raises(ValueError):
        validate(CONFIG, answer)


def test_answer_data_must_be_a_dict_under_accuracy():
    with pytest.raises(ValueError):
        ne.validate_numeric_estimate(CONFIG, ["target"], "ACCURACY")  # type: ignore[arg-type]


def test_question_create_runs_these_rules():
    good = QuestionCreate(
        type="numeric_estimate",
        grading_type="ACCURACY",
        prompt="How many floors?",
        config={"min": 0, "max": 1000, "unit": "floors"},
        answer_data=ANSWER | {"target": 163},
    )
    assert good.type == "numeric_estimate"
    with pytest.raises(ValidationError):
        QuestionCreate(
            type="numeric_estimate",
            grading_type="ACCURACY",
            prompt="x",
            config={"min": 0, "max": 1, "target": 0.5},  # a secret in the public config
            answer_data={"target": 0.5, "full_tolerance": 0},
        )


def test_prompt_image_keys_are_allowed_on_this_type():
    cfg = {
        **CONFIG,
        "prompt_image_id": "11111111-1111-4111-8111-111111111111",
        "prompt_image_alt": "A tall tower",
    }
    QuestionCreate(
        type="numeric_estimate",
        grading_type="COMPLETENESS",
        prompt="x",
        config=cfg,
        answer_data={},
    )


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def score(value, answer=None, points=1000):
    return ne.score_estimate(value, ANSWER if answer is None else answer, points)


def test_scoring_tiers_and_inclusive_edges():
    assert score(50) == (1000.0, True)
    assert score(55) == (1000.0, True)  # exactly on the full edge
    assert score(45) == (1000.0, True)
    assert score(55.01) == (500.0, False)  # just outside it
    assert score(70) == (500.0, False)  # exactly on the partial edge
    assert score(30) == (500.0, False)
    assert score(70.01) == (0.0, False)  # just outside it
    assert score(0) == (0.0, False)
    assert score(100) == (0.0, False)


def test_zero_is_a_legitimate_value_and_negative_targets_work():
    assert score(0, {"target": 0, "full_tolerance": 0}) == (1000.0, True)
    neg = {"target": -50, "full_tolerance": 5}
    assert score(-52, neg) == (1000.0, True)
    assert score(-44, neg) == (0.0, False)


def test_float_trap_scores_full():
    # In floats abs(0.4 - 0.1) is 0.30000000000000004 > 0.3: a raw-float rule would
    # wrongly refuse full credit. Decimal(str(x)) judges what the author typed.
    answer = {"target": 0.1, "full_tolerance": 0.3}
    assert score(0.4, answer) == (1000.0, True)
    assert score(0.4000001, answer) == (0.0, False)


def test_partial_points_round_half_up_in_decimal():
    # Python's float round() gives 0.12 and 0.17 for these; half-up gives 0.13, 0.18.
    base = {"target": 50, "full_tolerance": 0, "partial_tolerance": 10}
    assert score(55, base | {"partial_fraction": 0.125}, points=1) == (0.13, False)
    assert score(55, base | {"partial_fraction": 0.35}, points=0.5) == (0.18, False)


def test_a_partial_band_can_round_to_zero_points():
    base = {"target": 50, "full_tolerance": 0, "partial_tolerance": 10}
    assert score(55, base | {"partial_fraction": 0.001}, points=1) == (0.0, False)


@pytest.mark.parametrize(
    "answer",
    [
        {"target": 50, "full_tolerance": 5, "partial_tolerance": 20},
        {"target": 50, "full_tolerance": 5, "partial_fraction": 0.5},
        {
            "target": 50,
            "full_tolerance": 5,
            "partial_tolerance": "x",
            "partial_fraction": 0.5,
        },
        {
            "target": 50,
            "full_tolerance": 5,
            "partial_tolerance": 20,
            "partial_fraction": True,
        },
    ],
)
def test_a_half_present_pair_means_no_partial_band(answer):
    assert score(52, answer) == (1000.0, True)  # the full tier still works
    assert score(60, answer) == (0.0, False)  # and there is no partial credit


@pytest.mark.parametrize(
    "value, answer",
    [
        (True, ANSWER),
        (None, ANSWER),
        ("50", ANSWER),
        (float("nan"), ANSWER),
        (10**400, ANSWER),
        (50, {"target": True, "full_tolerance": 5}),
        (50, {"target": "50", "full_tolerance": 5}),
        (50, {"target": 50}),
        (50, {}),
        (50, None),
        (50, ["target"]),
    ],
)
def test_a_broken_value_or_key_scores_zero_and_never_raises(value, answer):
    assert ne.score_estimate(value, answer, 1000) == (0.0, False)


# ---------------------------------------------------------------------------
# Bins, bands, labels, display
# ---------------------------------------------------------------------------


def test_bin_index_edges_and_clamping():
    assert ne.bin_index({"min": 0, "max": 3}, 0) == 0
    assert ne.bin_index({"min": 0, "max": 3}, 3) == 9
    assert ne.bin_index({"min": 0, "max": 3}, 0.3) == 1  # float formula says bin 0
    assert ne.bin_index({"min": -1, "max": 1}, 0) == 5
    assert ne.bin_index(CONFIG, 55) == 5
    assert ne.bin_index(CONFIG, -50) == 0 and ne.bin_index(CONFIG, 500) == 9


@pytest.mark.parametrize(
    "config, value",
    [
        ({"min": 0, "max": 0}, 1),
        ({"min": 5, "max": 5}, 5),
        ({"min": 9, "max": 1}, 5),
        ({"min": 0}, 5),
        ({}, 5),
        (None, 5),
        (CONFIG, True),
        (CONFIG, None),
        (CONFIG, "5"),
        (CONFIG, float("nan")),
    ],
)
def test_bin_index_returns_none_and_never_raises(config, value):
    assert ne.bin_index(config, value) is None


def test_bin_index_survives_a_tiny_range():
    # (v - lo) * 10 // (hi - lo) would overflow a 28-digit context unclamped.
    assert ne.bin_index({"min": 0, "max": 1e-15}, 1e12) == 9


def test_band_bins():
    assert ne.band_bins(CONFIG, 50, 10) == [4, 5]  # upper edge 60 is an interior edge
    assert ne.band_bins(CONFIG, 50, 10.001) == [3, 6]  # now bin 6 has width inside
    assert ne.band_bins(CONFIG, 50, 0) == [5, 5]  # zero width: the target's own bin
    assert ne.band_bins(CONFIG, 90, 10) == [8, 9]  # upper edge is max, not interior
    assert ne.band_bins(CONFIG, 50, 1000) == [0, 9]
    assert ne.band_bins({"min": -1e12, "max": 1e12}, 0, 1e12) == [0, 9]
    assert ne.band_bins(CONFIG, True, 10) is None
    assert ne.band_bins({"min": 5, "max": 5}, 5, 1) is None


def test_the_partial_band_contains_the_full_band():
    reveal = ne.answer_reveal(CONFIG, ANSWER, "ACCURACY")
    full, partial = reveal["fullBins"], reveal["partialBins"]
    assert partial[0] <= full[0] <= full[1] <= partial[1]
    assert reveal["targetBin"] == 5


def test_bin_edge_labels_worked_examples():
    assert ne.bin_edge_labels({"min": 1900, "max": 2025}) == [
        "1900", "1913", "1925", "1938", "1950", "1963", "1975", "1988", "2000", "2013", "2025",
    ]  # fmt: skip
    assert ne.bin_edge_labels({"min": 1000000, "max": 1000010}) == [
        str(1000000 + i) for i in range(11)
    ]
    assert ne.bin_edge_labels({"min": 2020.5, "max": 2025.5}) == [
        "2020.5", "2021", "2021.5", "2022", "2022.5", "2023",
        "2023.5", "2024", "2024.5", "2025", "2025.5",
    ]  # fmt: skip
    assert ne.bin_edge_labels({"min": 0, "max": 1234560})[:3] == [
        "0",
        "123456",
        "246912",
    ]
    assert ne.bin_edge_labels({"min": -1, "max": 1}) == [
        "-1", "-0.8", "-0.6", "-0.4", "-0.2", "0", "0.2", "0.4", "0.6", "0.8", "1",
    ]  # fmt: skip


@pytest.mark.parametrize(
    "config",
    [
        {"min": 1000000, "max": 1000010},
        {"min": 2020.5, "max": 2025.5},
        {"min": 0, "max": 1234560},
        {"min": 1e12 - 1000, "max": 1e12},
        {"min": 0.000001, "max": 0.000002},
    ],
)
def test_labels_are_always_eleven_distinct_short_strings(config):
    labels = ne.bin_edge_labels(config)
    assert len(labels) == 11 and len(set(labels)) == 11
    assert all(len(label) <= 13 for label in labels)


@pytest.mark.parametrize(
    "config",
    [
        {"min": 0, "max": 1e-300},
        {"min": 1e12 - 1, "max": 1e12},
        {"min": 5, "max": 5},
        {},
        None,
    ],
)
def test_labels_are_none_for_an_invalid_range(config):
    assert ne.bin_edge_labels(config) is None


def test_display_number_and_rounding():
    assert ne.display_number(0.30000000000000004) == "0.3"
    assert ne.display_number(1e-7) == "0.0000001"
    assert ne.display_number(1000) == "1000"
    assert ne.display_number(100000) == "100000"
    assert ne.display_number(-0.0) == "0"
    assert ne.display_number(163) == "163"
    assert ne.display_number(True) is None and ne.display_number("5") is None
    # Half away from zero.
    from decimal import Decimal

    assert ne._round_sig(Decimal("1912.5"), 4) == "1913"
    assert ne._round_sig(Decimal("-1912.5"), 4) == "-1913"


def test_question_extras_and_answer_text():
    extras = ne.question_extras({"min": 0, "max": 100, "unit": "m"})
    assert extras["minText"] == "0" and extras["maxText"] == "100"
    assert len(extras["binEdges"]) == 11
    bad = ne.question_extras({"min": "x"})
    assert bad == {"binEdges": None, "minText": None, "maxText": None}
    assert ne.question_extras(None)["binEdges"] is None
    assert ne.answer_text({"value": 0.30000000000000004}) == "0.3"
    assert ne.answer_text({"value": True}) is None
    assert ne.answer_text(None) is None


def test_distribution_keys():
    assert ne.distribution_keys(CONFIG, {"value": 55}) == ["5"]
    assert ne.distribution_keys(CONFIG, {"value": 100}) == ["9"]
    assert ne.distribution_keys(CONFIG, {"value": "x"}) == []
    assert ne.distribution_keys(CONFIG, None) == []
    assert ne.distribution_keys({"min": 5, "max": 5}, {"value": 5}) == []


# ---------------------------------------------------------------------------
# The reveal
# ---------------------------------------------------------------------------


def test_accuracy_reveal_shape():
    reveal = ne.answer_reveal(CONFIG, ANSWER, "ACCURACY")
    assert reveal == {
        "type": "numeric_estimate",
        "target": 50,
        "fullTolerance": 5,
        "partialTolerance": 20,
        "partialFraction": 0.5,
        "targetText": "50",
        "fullToleranceText": "5",
        "partialToleranceText": "20",
        "targetBin": 5,
        "fullBins": [4, 5],
        "partialBins": [3, 6],
    }


def test_completeness_reveal_is_the_generic_one():
    assert ne.answer_reveal(CONFIG, {}, "COMPLETENESS") == {"type": "completeness"}


@pytest.mark.parametrize(
    "config, answer",
    [
        (CONFIG, {}),
        (CONFIG, None),
        (CONFIG, {"target": True, "full_tolerance": "x"}),
        (CONFIG, {"target": 50}),
        ({}, ANSWER),
        (None, ANSWER),
        ({"min": 5, "max": 5}, ANSWER),
        (CONFIG, "not a dict"),
    ],
)
def test_a_malformed_row_gives_null_fields_and_never_raises(config, answer):
    reveal = ne.answer_reveal(config, answer, "ACCURACY")
    assert reveal["type"] == "numeric_estimate"
    assert set(reveal) == {
        "type", "target", "fullTolerance", "partialTolerance", "partialFraction",
        "targetText", "fullToleranceText", "partialToleranceText",
        "targetBin", "fullBins", "partialBins",
    }  # fmt: skip


def test_a_missing_target_nulls_the_target_and_all_bins():
    reveal = ne.answer_reveal(CONFIG, {"full_tolerance": 5}, "ACCURACY")
    assert reveal["target"] is None and reveal["targetText"] is None
    assert reveal["targetBin"] is None and reveal["fullBins"] is None


# ---------------------------------------------------------------------------
# check_answer
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [0, -0.0, 0.0, 100, 100.0, 50, 33.3])
def test_check_answer_accepts_in_range_values_including_both_edges(value):
    answer, error = ne.check_answer(CONFIG, {"value": value})
    assert error is None and answer == {"value": value}


def test_check_answer_normalises_to_exactly_value():
    answer, _ = ne.check_answer(CONFIG, {"value": 5, "target": 50, "x": [1] * 1000})
    assert answer == {"value": 5}


@pytest.mark.parametrize(
    "payload",
    [
        {"value": True},
        {"value": "5"},
        {"value": None},
        {},
        {"value": -0.001},
        {"value": 100.001},
        {"value": float("nan")},
        {"value": float("inf")},
        {"value": 10**400},
        [1, 2],
        "5",
        None,
    ],
)
def test_check_answer_rejects(payload):
    answer, error = ne.check_answer(CONFIG, payload)
    assert answer is None and error == ne.MSG_ANSWER


@pytest.mark.parametrize(
    "config", [{}, {"min": 5, "max": 5}, {"min": "a", "max": 9}, None]
)
def test_check_answer_reports_a_misconfigured_question(config):
    answer, error = ne.check_answer(config, {"value": 5})
    assert answer is None and error == ne.MSG_MISCONFIGURED


# ---------------------------------------------------------------------------
# Gateway submit path (fakes)
# ---------------------------------------------------------------------------

QUESTION = SimpleNamespace(
    id=7,
    type="numeric_estimate",
    grading_type="ACCURACY",
    config=CONFIG,
    answer_data=ANSWER,
    points_value=1000,
    time_limit_seconds=60,
)


@pytest.fixture()
def submit(monkeypatch):
    """Fakes for everything on_submit_answer touches; returns a call log."""
    log = {
        "claimed": [], "unclaimed": [], "scored": [], "errors": [], "emitted": [],
        "claim_result": True, "score_error": None,
    }  # fmt: skip
    sid = "sock1"
    monkeypatch.setitem(
        gateway._sid_ctx,
        sid,
        {
            "user_id": "u1",
            "role": "PLAYER",
            "room_code": "ROOM01",
            "session_id": "sess",
        },
    )

    async def get_redis():
        return object()

    async def get_room_state(redis, code):
        return {"question_phase": "QUESTION", "question_locked": False}

    async def get_current_question(redis, session_id):
        return {
            "question_id": 7,
            "started_at": "2026-01-01T00:00:00+00:00",
            "time_limit_seconds": 60,
        }

    async def has_answered(*args):
        return False

    async def mark_answered(redis, session_id, qid, user_id):
        log["claimed"].append(user_id)
        return log["claim_result"]

    async def unmark_answered(redis, session_id, qid, user_id):
        log["unclaimed"].append(user_id)

    async def record_answer(db, redis, session_id, user_id, question, answer, ms):
        if log["score_error"]:
            raise log["score_error"]
        log["scored"].append((answer, ms))
        return SimpleNamespace(points_awarded=1000.0, is_correct=True)

    async def get_player(*args):
        return {"score": 1000}

    async def get_answered_count(*args):
        return 1

    async def get_player_count(*args):
        return 2

    async def all_players_answered(*args):
        return False

    async def refresh_room_ttl(*args):
        return None

    async def emit(event, data=None, to=None, **kwargs):
        log["emitted"].append((event, data))

    async def emit_error(sid, message):
        log["errors"].append(message)

    class Db:
        async def get(self, model, key):
            if model is gateway.GameSession:
                return SimpleNamespace(status="IN_PROGRESS")
            return QUESTION

        async def commit(self):
            return None

    @asynccontextmanager
    async def fake_db():
        yield Db()

    monkeypatch.setattr(gateway, "get_redis", get_redis)
    monkeypatch.setattr(gateway, "_db", fake_db)
    monkeypatch.setattr(gateway, "_emit_error", emit_error)
    monkeypatch.setattr(gateway.sio, "emit", emit)
    for name, fn in {
        "get_room_state": get_room_state, "get_current_question": get_current_question,
        "has_answered": has_answered, "mark_answered": mark_answered,
        "unmark_answered": unmark_answered, "get_player": get_player,
        "get_answered_count": get_answered_count, "get_player_count": get_player_count,
        "all_players_answered": all_players_answered, "refresh_room_ttl": refresh_room_ttl,
    }.items():  # fmt: skip
        monkeypatch.setattr(state_service, name, fn)
    monkeypatch.setattr(gateway.game_service, "record_answer", record_answer)

    async def run(answer_data, answer_time_ms=5):
        await gateway.on_submit_answer(
            sid,
            {
                "question_id": 7,
                "answer_data": answer_data,
                "answer_time_ms": answer_time_ms,
            },
        )

    log["run"] = run
    return log


async def test_a_valid_answer_is_claimed_first_normalised_and_timed_by_the_server(
    submit,
):
    await submit["run"](
        {"value": 52, "target": 50, "junk": "x" * 100}, answer_time_ms=5
    )
    assert submit["claimed"] == ["u1"] and submit["errors"] == []
    ((answer, ms),) = submit["scored"]
    assert answer == {"value": 52}  # nothing else the client sent is stored
    assert ms != 5 and ms >= 0  # the server's clock, clamped to the time limit
    assert ms == 60 * 1000  # started long ago, so clamped to the 60 s limit
    assert [e for e, _ in submit["emitted"]][0] == "answer_received"


@pytest.mark.parametrize(
    "payload",
    [
        {"value": True},
        {"value": 101},
        {"value": float("nan")},
        {"value": 10**400},
        {},
        ["x"],
        "x",
    ],
)
async def test_a_rejected_answer_claims_nothing_scores_nothing_and_errors(
    submit, payload
):
    await submit["run"](payload)
    assert submit["claimed"] == [] and submit["scored"] == []
    assert submit["errors"] == [ne.MSG_ANSWER]
    assert submit["emitted"] == []  # the player is not told "answer_received"


async def test_a_misconfigured_question_is_refused(submit, monkeypatch):
    monkeypatch.setattr(QUESTION, "config", {"min": "a"})
    await submit["run"]({"value": 5})
    assert submit["errors"] == [ne.MSG_MISCONFIGURED]
    assert submit["claimed"] == [] and submit["scored"] == []
    monkeypatch.setattr(QUESTION, "config", CONFIG)


async def test_losing_the_claim_scores_nothing_and_says_already_answered(submit):
    submit["claim_result"] = False
    await submit["run"]({"value": 50})
    assert submit["claimed"] == ["u1"] and submit["scored"] == []
    assert submit["unclaimed"] == []  # the winner's claim must not be undone
    assert submit["emitted"] == [
        ("answer_received", {"questionId": 7, "alreadyAnswered": True})
    ]


async def test_a_failed_score_undoes_the_claim_and_reraises(submit):
    submit["score_error"] = RuntimeError("database went away")
    with pytest.raises(RuntimeError, match="database went away"):
        await submit["run"]({"value": 50})
    assert submit["claimed"] == ["u1"] and submit["unclaimed"] == ["u1"]
    assert submit["emitted"] == []  # nobody was told the answer was recorded
