"""
Rules for the numeric_estimate question type (T7, the party type;
docs/plans/numeric-estimate.md).

    config      = {min, max, unit?}  (+ T8 prompt-image keys)       # public
    answer_data = {target, full_tolerance,                          # private
                   partial_tolerance?, partial_fraction?}           # ACCURACY only
    player's answer = {"value": number}

A player guesses one number and is scored by its distance from `target`: full
points inside `full_tolerance`, a fraction of them inside `partial_tolerance`,
nothing beyond.

Pure: no DB, no Redis, no service imports. `game_service`, the gateway and
`report_service` all call these functions, so validation, scoring, the answer
reveal, the host histogram's bins and every displayed number are decided in one
place. Every helper that handles stored or client data **never raises**: it
returns None / a null field instead, because an exception while building results
would leave the host stuck in the question phase.

All arithmetic is Decimal(str(x)) at precision 60, never binary floats.
"""

from __future__ import annotations

import math
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, localcontext

from .image_refs import CONFIG_KEYS_BY_TYPE

TYPE = "numeric_estimate"
BIN_COUNT = 10
UNIT_MAX_LEN = 20
NUMBER_LIMIT = 1e12
PRECISION = 60
# Range-width rule: keeps the bin labels short and distinct (see bin_edge_labels).
MIN_RANGE_WIDTH = Decimal("1e-6")
RANGE_RATIO = Decimal("1e9")
DISPLAY_DIGITS = 15
LABEL_MIN_DIGITS = 4
ANSWER_KEYS = frozenset(
    {"target", "full_tolerance", "partial_tolerance", "partial_fraction"}
)

MSG_ANSWER = "numeric_estimate answer must include a finite numeric 'value' within the allowed range"
MSG_MISCONFIGURED = "This question is misconfigured"


# --- numbers ---------------------------------------------------------------


def is_number(x: object) -> bool:
    """
    True for a real, finite number no larger than 1e12 in magnitude. Never raises:
    the size check is a comparison, because math.isfinite(10**400) raises
    OverflowError while abs(10**400) <= 1e12 is simply false.
    """
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return False
    if isinstance(x, float) and not math.isfinite(x):
        return False
    return abs(x) <= NUMBER_LIMIT


def dec(x: object) -> Decimal:
    """Decimal(str(x)): exact for what a person typed and for what JSON parsing yields."""
    return Decimal(str(x))


def _bounds(config: object) -> tuple[Decimal, Decimal] | None:
    """(min, max) as Decimals, or None unless both are numbers with min < max."""
    if not isinstance(config, dict):
        return None
    lo, hi = config.get("min"), config.get("max")
    if not (is_number(lo) and is_number(hi)):
        return None
    lo_d, hi_d = dec(lo), dec(hi)
    return (lo_d, hi_d) if lo_d < hi_d else None


def _width_ok(lo: Decimal, hi: Decimal) -> bool:
    with localcontext() as ctx:
        ctx.prec = PRECISION
        width = hi - lo
        return width >= MIN_RANGE_WIDTH and width * RANGE_RATIO >= max(abs(lo), abs(hi))


def _round_sig(d: Decimal, digits: int) -> str:
    """
    Round to `digits` significant digits, half away from zero, and print in plain
    decimal notation (never an exponent). Trailing zeros are removed only when the
    text has a decimal point, so 100000 keeps its zeros. 0 and -0 print as "0".
    """
    with localcontext() as ctx:
        ctx.prec = PRECISION
        if d == 0:
            return "0"
        exponent = d.adjusted() - (digits - 1)
        q = d.quantize(Decimal(1).scaleb(exponent), rounding=ROUND_HALF_UP)
        text = format(q, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def display_number(x: object) -> str | None:
    """The one formatter for the range, target, tolerances and answers (15 digits)."""
    if not is_number(x):
        return None
    return _round_sig(dec(x), DISPLAY_DIGITS)


# --- validation ------------------------------------------------------------


def validate_numeric_estimate(
    config: dict, answer_data: dict, grading_type: str
) -> None:
    """Raise ValueError (a 422 through QuestionCreate) on the first problem."""
    foreign = sorted(set(config) - CONFIG_KEYS_BY_TYPE[TYPE])
    if foreign:
        raise ValueError(f"numeric_estimate config doesn't allow {foreign}")

    for key in ("min", "max"):
        if not is_number(config.get(key)):
            raise ValueError(
                f"numeric_estimate config needs a numeric '{key}' (at most 1e12 in size)"
            )
    lo, hi = dec(config["min"]), dec(config["max"])
    if not lo < hi:
        raise ValueError("'min' must be less than 'max'")
    if not _width_ok(lo, hi):
        raise ValueError(
            "the range between 'min' and 'max' is too narrow for its position: it "
            "must be at least 0.000001 wide and at least one billionth of the "
            "larger of |min| and |max|"
        )

    unit = config.get("unit")
    if unit is not None:
        if not isinstance(unit, str):
            raise ValueError("'unit' must be a string")
        if len(unit) > UNIT_MAX_LEN:
            raise ValueError(f"'unit' must be at most {UNIT_MAX_LEN} characters")
        if unit != unit.strip():
            raise ValueError("'unit' must not have leading or trailing whitespace")
        if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in unit):
            raise ValueError("'unit' must not contain control or format characters")

    if grading_type != "ACCURACY":
        return  # COMPLETENESS never reads the answer key

    if not isinstance(answer_data, dict):
        raise ValueError("ACCURACY numeric_estimate needs an answer_data object")
    unknown = sorted(set(answer_data) - ANSWER_KEYS)
    if unknown:
        raise ValueError(f"numeric_estimate answer_data doesn't allow {unknown}")

    width = hi - lo
    target = answer_data.get("target")
    if not is_number(target) or not lo <= dec(target) <= hi:
        raise ValueError("'target' must be a number between 'min' and 'max'")
    full = answer_data.get("full_tolerance")
    if not is_number(full) or not 0 <= dec(full) <= width:
        raise ValueError(
            "'full_tolerance' must be a number from 0 up to the width of the range"
        )

    has_tolerance = "partial_tolerance" in answer_data
    has_fraction = "partial_fraction" in answer_data
    if has_tolerance != has_fraction:
        raise ValueError(
            "'partial_tolerance' and 'partial_fraction' must be given together"
        )
    if has_tolerance:
        partial = answer_data["partial_tolerance"]
        if not is_number(partial) or not dec(full) < dec(partial) <= width:
            raise ValueError(
                "'partial_tolerance' must be a number larger than 'full_tolerance' "
                "and at most the width of the range"
            )
        fraction = answer_data["partial_fraction"]
        if not is_number(fraction) or not 0 < dec(fraction) < 1:
            raise ValueError("'partial_fraction' must be a number between 0 and 1")


# --- the player's answer ---------------------------------------------------


def check_answer(config: object, answer_data: object) -> tuple[dict | None, str | None]:
    """
    Gateway check for a submitted answer: (normalised answer, None) or
    (None, error message). The normalised answer is exactly {"value": v}, so
    nothing else the client sent is stored. Never raises.
    """
    bounds = _bounds(config)
    if bounds is None:
        return None, MSG_MISCONFIGURED
    if not isinstance(answer_data, dict):
        return None, MSG_ANSWER
    value = answer_data.get("value")
    if not is_number(value) or not bounds[0] <= dec(value) <= bounds[1]:
        return None, MSG_ANSWER
    return {"value": value}, None


# --- scoring ---------------------------------------------------------------


def _partial_band(answer_data: dict) -> tuple[object, object] | None:
    """(partial_tolerance, partial_fraction) only if both are present numbers."""
    tolerance = answer_data.get("partial_tolerance")
    fraction = answer_data.get("partial_fraction")
    if is_number(tolerance) and is_number(fraction):
        return tolerance, fraction
    return None


def score_estimate(
    value: object, answer_data: object, points_value: float
) -> tuple[float, bool]:
    """
    (points, is_correct). Full points inside full_tolerance (is_correct), else
    points * partial_fraction rounded half-up to 0.01 inside partial_tolerance, else
    0. Boundaries are inclusive. A broken answer key scores 0; a half-present
    partial pair means "no partial band" and never zeroes the full tier.
    """
    if not isinstance(answer_data, dict) or not is_number(value):
        return 0.0, False
    target, full = answer_data.get("target"), answer_data.get("full_tolerance")
    if not (is_number(target) and is_number(full)):
        return 0.0, False
    with localcontext() as ctx:
        ctx.prec = PRECISION
        distance = abs(dec(value) - dec(target))
        if distance <= dec(full):
            return float(points_value), True
        band = _partial_band(answer_data)
        if band is not None and distance <= dec(band[0]):
            partial = (dec(points_value) * dec(band[1])).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            return float(partial), False
    return 0.0, False


# --- bins ------------------------------------------------------------------


def _bin_of(v: Decimal, lo: Decimal, hi: Decimal) -> int:
    """
    Bin 0..9 of `v` over [lo, hi). The caller guarantees lo < hi; `v` may lie
    anywhere. Clamping before dividing keeps the quotient below 10, so a tiny range
    cannot overflow the context. A value on an interior edge lands in the upper bin.
    """
    if v <= lo:
        return 0
    if v >= hi:
        return BIN_COUNT - 1
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return int(((v - lo) * BIN_COUNT) // (hi - lo))


def bin_index(config: object, value: object) -> int | None:
    bounds = _bounds(config)
    if bounds is None or not is_number(value):
        return None
    return _bin_of(dec(value), *bounds)


def band_bins(config: object, target: object, tolerance: object) -> list[int] | None:
    """
    The bins a credit band [target - tolerance, target + tolerance] touches: a bin
    is in the band if a part of it of positive width lies inside it. So when the
    upper edge sits exactly on an interior bin edge the bin above is excluded. A
    zero-width band (tolerance 0) is the target's own bin.
    """
    bounds = _bounds(config)
    if bounds is None or not (is_number(target) and is_number(tolerance)):
        return None
    lo, hi = bounds
    with localcontext() as ctx:
        ctx.prec = PRECISION
        low, high = dec(target) - dec(tolerance), dec(target) + dec(tolerance)
        first, last = _bin_of(low, lo, hi), _bin_of(high, lo, hi)
        on_interior_edge = lo < high < hi and ((high - lo) * BIN_COUNT) % (hi - lo) == 0
        if on_interior_edge and high > low:
            last -= 1
    return [first, last]


def bin_edge_labels(config: object) -> list[str] | None:
    """
    The 11 edge labels of the 10 bins, or None for an invalid range. One digit
    count serves all eleven: at least 4, at least the integer digits of the
    largest edge (so 123456 is never shown as 123500), widened until the labels
    are all distinct. Produced only here, so every screen and the report agree.
    """
    bounds = _bounds(config)
    if bounds is None or not _width_ok(*bounds):
        return None
    lo, hi = bounds
    with localcontext() as ctx:
        ctx.prec = PRECISION
        edges = [lo + i * (hi - lo) / BIN_COUNT for i in range(BIN_COUNT + 1)]
        integer_digits = max(
            (len(str(int(abs(e)))) if abs(e) >= 1 else 0) for e in edges
        )
        digits = max(LABEL_MIN_DIGITS, integer_digits)
        labels = [_round_sig(e, digits) for e in edges]
        while digits < DISPLAY_DIGITS and len(set(labels)) < len(labels):
            digits += 1
            labels = [_round_sig(e, digits) for e in edges]
    return labels


def distribution_keys(config: object, answer_data: object) -> list[str]:
    """The histogram key of a stored answer: its bin index, or none."""
    if not isinstance(answer_data, dict):
        return []
    index = bin_index(config, answer_data.get("value"))
    return [] if index is None else [str(index)]


# --- what clients see ------------------------------------------------------


def question_extras(config: object) -> dict:
    """Derived from the public config only: the bin labels and range text."""
    config = config if isinstance(config, dict) else {}
    return {
        "binEdges": bin_edge_labels(config),
        "minText": display_number(config.get("min")),
        "maxText": display_number(config.get("max")),
    }


def answer_text(answer_data: object) -> str | None:
    """A stored answer as display text, or None (no answer, or not a number)."""
    if not isinstance(answer_data, dict):
        return None
    return display_number(answer_data.get("value"))


def answer_reveal(config: object, answer_data: object, grading_type: str) -> dict:
    """
    The correct-answer reveal sent at results time. Never raises: a malformed
    stored row yields null in every field that cannot be computed. COMPLETENESS has
    no target, so it is the generic completeness reveal.
    """
    if grading_type == "COMPLETENESS":
        return {"type": "completeness"}
    answer_data = answer_data if isinstance(answer_data, dict) else {}
    target = answer_data.get("target")
    full = answer_data.get("full_tolerance")
    target = target if is_number(target) else None
    full = full if is_number(full) else None
    band = _partial_band(answer_data)
    partial, fraction = band if band is not None else (None, None)
    return {
        "type": TYPE,
        "target": target,
        "fullTolerance": full,
        "partialTolerance": partial,
        "partialFraction": fraction,
        "targetText": display_number(target),
        "fullToleranceText": display_number(full),
        "partialToleranceText": display_number(partial),
        "targetBin": bin_index(config, target),
        "fullBins": band_bins(config, target, full),
        "partialBins": band_bins(config, target, partial),
    }
