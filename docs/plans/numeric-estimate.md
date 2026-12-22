# Numeric Estimate Question Type (T7, the party type)

Status: revised after three Goldfish rounds (see "Revision log"). Author: Hriday. T7 asks for two
new question types, one canvas-based and one for a different setting. Amiah builds the **canvas /
classroom** type, `image_labeling` (`docs/plans/image-labeling.md`, merged). This document is the
**non-canvas / party** type, `numeric_estimate`. It builds on the T8 image registry
(`backend/app/schemas/image_refs.py`) and on the re-validation of the merged row inside
`game_service.update_question`, both already on `main`, and it follows the module pattern of
`backend/app/schemas/image_labeling.py`.

## Problem

Buzzer has four question types and every one of them is a *pick* or a *type-the-exact-text*
question: right or wrong, with no notion of "close". A party game wants the opposite: a
question like "How many floors does the Burj Khalifa have?" where everyone gets an answer in
and the fun is how near the room gets. A classroom can use the same shape for estimation ("what is
the atomic mass of chlorine?", "estimate the correlation of this scatter plot").

`numeric_estimate` is a question whose answer is **one number**. The player submits a guess;
the score depends on how close it is to the target: full points inside a tight band, a
fraction of the points inside a wider band, nothing beyond. It is the single-guess-with-
distance-credit shape of [Guess the Correlation](https://www.guessthecorrelation.com/), the
example the T7 brief gives for exactly this.

Non-goals (decided, with reasons in "Alternatives"): relative (percentage) tolerance, a
slider input, linear score decay, unit conversion, multiple numbers per question, and **ranking or
showing the single nearest guess** (two players in the same band score the same; the host sees the
room's spread in the histogram, not a winner per question).

## Technical Plan

### Summary of decisions

| # | Decision | Choice |
|---|---|---|
| D1 | Type name | `numeric_estimate` (snake_case, like the existing types) |
| D2 | Where the rules live | One new pure module, `backend/app/schemas/numeric_estimate.py`, following `schemas/image_labeling.py`: validation, scoring, reveal, bin index and bin labels. Pure (no DB, no Redis, no service imports) so `game_service`, the gateway and `report_service` all call the same code, and so it unit-tests without Docker. |
| D3 | Storage | Existing JSON columns `Question.config` / `Question.answer_data` and `SessionScore.answer_data`. **No migration** (`questions.type` is `String(50)`, unconstrained). |
| D4 | Scoring | Tiered by absolute distance: inside `full_tolerance` = `points_value`; else inside `partial_tolerance` = `points_value * partial_fraction` rounded **half-up to 0.01 in Decimal**; else 0. `is_correct` is true only for the full tier. |
| D5 | `COMPLETENESS` | Any valid number earns full `points_value`, through the generic COMPLETENESS path near the top of `calculate_score` (after its `if not answer_data` guard). The reveal is `{"type": "completeness"}`, as for every other type except `image_labeling`. |
| D6 | Exact arithmetic | Every numeric comparison and computation in validation, scoring, binning and labels uses `Decimal(str(x))` inside a local decimal context of precision 60, never raw floats. This is exact for any inputs whose combined digit spread fits in 60 digits, which the `is_number` bound and the range-width rule guarantee for every value an author or player can enter. |
| D7 | Host chart | A 10-bin histogram over `[min, max]`. The bin index **and the bin edge labels** are computed once, on the server, by the shared module. The server sends the labels with the question and the target's bin and band bins with the reveal; no frontend recomputes either. |
| D12 | Number display | **No frontend formats a number for display.** The server sends display strings, all produced by one function, `display_number` (see "Display strings"), for the range, the target, the tolerances and each player's answer. |
| D8 | Answer shape | `answer_data = {"value": <number>}`, validated in the gateway before scoring and **normalised to exactly `{"value": v}`** before it is stored. |
| D9 | Editing | Host editor only. The Admin editor is deleted in T4 MR4; admins author through the Host editor (ADMIN bypasses the course check). |
| D10 | Updates | Covered by the re-validation in `game_service.update_question` (merged); this type adds no update-specific code, and its rules are written so they need no normalisation on save (see `unit`). |
| D11 | Results wording | The player's results for this type replace the generic "Correct!/Incorrect" header with a tier line computed from the score, without changing the generic "points > 0 means Correct!" rule other types use (details under Frontends). |

### Data model

`Question.type = "numeric_estimate"`.

**`config`** (broadcast to every player in `new_question`, so it holds nothing secret). Only these
keys are allowed; **any other key is a 422** (the `image_labeling` opt-in, see "Registry"), so a
secret mistakenly put in `config` can never reach players.

| Key | Required | Rule |
|---|---|---|
| `min` | yes | number per `is_number`, and `min < max` |
| `max` | yes | number per `is_number` |
| (range width) | | `max - min >= 1e-6` **and** `(max - min) * 1e9 >= max(abs(min), abs(max))`, both in Decimal. This keeps bin labels short and distinct (see "Labels"): it rejects degenerate ranges such as `[0, 1e-300]` and `[1e12 - 1, 1e12]`, while `[1000000, 1000010]`, `[2020.5, 2025.5]` and `[0.000001, 0.000002]` are all valid. |
| `unit` | no | string, at most 20 characters, **equal to its own `strip()`** (no leading or trailing whitespace), and containing no character whose Unicode category is `Cc` or `Cf` (rejects C0 and C1 controls and format characters such as U+202E). Absent, `null` and `""` all mean "no unit". |
| `prompt_image_id`, `prompt_image_alt` | no | T8's rules (see "Registry changes") |

`unit` is validated, never normalised: `update_question` stores `body.config` exactly as sent,
so a server-side strip would apply on create but not on update. The Host editor trims `unit`
before it sends it.

**`answer_data` under `ACCURACY`** (never sent to players):

| Key | Required | Rule |
|---|---|---|
| `target` | yes | number per `is_number`, `min <= target <= max` |
| `full_tolerance` | yes | number per `is_number`, `0 <= full_tolerance <= max - min` |
| `partial_tolerance` | only together with `partial_fraction` | number per `is_number`, `full_tolerance < partial_tolerance <= max - min` |
| `partial_fraction` | only together with `partial_tolerance` | number per `is_number`, `0 < partial_fraction < 1` |

Tolerances must satisfy both their row and `is_number`, so none exceeds `1e12` even though
`max - min` can reach `2e12`. Naming is snake_case, like `answer_points`. (`fill_in_the_blank` uses
camelCase; this type follows the majority, and the schemas context file says to copy exactly the
spelling of the type you build.) Supplying only one of the two `partial_*` keys is a 422. For
`ACCURACY`, `answer_data` must be a dict, and **any key outside these four is a 422** (a typo such
as `full_tolerence` must not silently mean "no tolerance").

A partial band whose rounded value is `0` (for example `points_value = 1`,
`partial_fraction = 0.001`) is **allowed**: it scores 0 and the player sees "Not quite". This is
documented, not prevented, because the validator does not see `points_value` together with the
answer key in every path.

**`answer_data` under `COMPLETENESS`**: not validated and not used; `{}` is what the editor
sends. The `config` rules above **do** apply under both grading modes.

**Player's answer** (`submit_answer`'s `answer_data`): `{"value": <number>}`. The gateway stores
exactly this, and nothing else from the client, in `SessionScore.answer_data`.

**Labels and range text in the question payload.** For this type `_question_payload` adds
`"binEdges": [11 strings]` (the labels of the 11 edges of the 10 bins, from `bin_edge_labels`),
`"minText"` and `"maxText"` (`display_number(min)`, `display_number(max)`), the same way it
already adds `editDistance` for `fill_in_the_blank`. All three are derived from `config` only and
are not secret. `get_host_question_summary` adds the same three fields to each
`numeric_estimate` summary item, and the report calls the same helpers.

**The player's own answer as text.** For this type the personal `question_results` adds
`"yourAnswerText"`: `display_number` of the stored `value`, or `null` when the player has no
score row (the same place the gateway already adds `yourAnswer` for `image_labeling`, from the
`q_answers` it has loaded). It comes from the stored row, so it survives a page reload, unlike
the client-held `lastAnswerData`. `get_player_question_summary` adds `"playerAnswerText"` to each
`numeric_estimate` item likewise.

**Answer reveal** (`answerReveal` in `question_results`, the summaries and the report):
- `ACCURACY`:
  `{"type": "numeric_estimate", "target": t, "fullTolerance": f, "partialTolerance": p_or_null,
  "partialFraction": pf_or_null, "targetText": s_or_null, "fullToleranceText": s_or_null,
  "partialToleranceText": s_or_null, "targetBin": int_or_null, "fullBins": [lo, hi] or null,
  "partialBins": [lo, hi] or null}` (bin fields defined under "Bin index"; the `*Text` fields are
  `display_number` of the matching number). Frontends display only the `*Text` fields; the raw
  numbers are there for tests and the report.
- `COMPLETENESS`: `{"type": "completeness"}` (there is no target to mark).
- **`answer_reveal` never raises.** On a malformed stored row it returns the `ACCURACY` shape with
  `null` in every field it cannot compute (a missing or non-number target gives `target: null`
  and all three bin fields `null`). This matters: an exception inside `gateway._answer_reveal` is
  caught and logged by the advance handler, which would leave the host stuck in the question
  phase, and the report would return a 500.

### Number rules, and the helpers they come from

`is_number(x) -> bool` **never raises**. It returns true only if all of these hold, checked in
this order:
1. `isinstance(x, (int, float))` and `not isinstance(x, bool)`;
2. if `x` is a float, `math.isfinite(x)`;
3. `abs(x) <= 1e12` (a comparison, **not** a conversion: `math.isfinite(10**400)` raises
   `OverflowError`, while `abs(10**400) <= 1e12` is simply false).

Booleans, NaN and Infinity are rejected because Python's `bool` passes an `int` check and `json`
accepts `NaN` by default (schemas gotcha 3).

`dec(x) -> Decimal` is `Decimal(str(x))`, used only on values that passed `is_number`. Every
helper in the module does its Decimal work inside `decimal.localcontext()` with `prec = 60`, so a
`1e12` mixed with a value carrying 17 significant digits stays exact (the default 28 digits
would round).

**Rounding to `s` significant digits** (`_round_sig(d, s) -> str`), used by both display helpers:
quantize `d` to `s` significant digits with `ROUND_HALF_UP` (Decimal's half-up rounds **half
away from zero**: `1912.5 -> 1913`, `-1912.5 -> -1913`), print in plain decimal notation (never
an exponent), then, **only if the text contains a decimal point**, remove trailing zeros and a
then-trailing point; nothing is removed from a number without a point. `0` and `-0` print as `0`.

### Display strings (`display_number(x) -> str | None`)

`None` if `x` is not `is_number`; otherwise `_round_sig(dec(x), 15)`. Fifteen significant digits
show every value an author or player realistically types exactly (`0.3` stays `0.3`, `1000` stays
`1000`, `1e-7` becomes `0.0000001`) and remove float noise (`0.30000000000000004` becomes `0.3`).
It is the only formatter for the range, target, tolerances and answers, on every screen and in the
report.

### Validation (`validate_numeric_estimate(config, answer_data, grading_type)`)

Called from `QuestionCreate.validate_structure` for `type == "numeric_estimate"`, **before** the
T8 `validate_image_config(...)` call (the ordering `image_labeling` uses), so a missing `min` is
reported as such and not as an image-key error. Raises `ValueError` naming the field, which
Pydantic turns into the standard 422 `VALIDATION_ERROR` (message at `detail[i].msg`, prefixed
`"Value error, "`). Order: first the foreign-key check on `config`
(`set(config) - CONFIG_KEYS_BY_TYPE["numeric_estimate"]`, as `image_labeling.py` does), then the
`config` table, then (for `ACCURACY`) the `answer_data` table, each rule in table order; the first
failure raises. **All order and range comparisons use `dec(...)`**: for example `min=0.4`,
`max=0.7`, `full_tolerance=0.3` is **valid**, although `0.7 - 0.4` is `0.29999999999999993` in
floats.

Because `update_question` builds a merged `QuestionCreate` from the stored row plus the patch,
these same rules apply to every `PUT`, including a `PUT` that changes `type` to or from
`numeric_estimate`.

### Scoring

`score_estimate(value, answer_data, points_value) -> tuple[float, bool]` in the same module;
`game_service.calculate_score` gets one branch that calls it, placed after the existing
`if not answer_data` guard and `COMPLETENESS` early return (so D5 needs no code), next to the
other ACCURACY branches.

1. If `value` is not `is_number`, or `target` or `full_tolerance` is missing or not `is_number`:
   return `(0.0, False)`.
2. The partial band is **in effect only if both** `partial_tolerance` and `partial_fraction` are
   present and both are `is_number`. Otherwise (one missing, or either not a number) the
   question is scored as if it had **no partial band**; this is never an error and never zeroes
   the full tier. (Defensive: the validator forbids these states, but scripts and seeds can call
   `calculate_score` directly and a stored row could pre-date a rule.)
3. `distance = abs(dec(value) - dec(target))`.
4. `distance <= dec(full_tolerance)` -> `(float(points_value), True)`.
5. Else if the partial band is in effect and `distance <= dec(partial_tolerance)` ->
   `(float((dec(points_value) * dec(partial_fraction)).quantize(Decimal("0.01"),
   rounding=ROUND_HALF_UP)), False)`.
6. Else `(0.0, False)`.

Boundaries are inclusive. Rounding is half-up in Decimal, so `1 * 0.125` gives `0.13` and
`0.5 * 0.35` gives `0.18` (Python's float `round` would give `0.12` and `0.17`).

**Storage precision.** `session_scores.points_awarded` is a MySQL `FLOAT` (single precision,
migration 003): a scored `2.1` is read back as about `2.0999999`. Scoring is exact; storage is
not, exactly as for every other type. Clients already format points for display. Tests choose
partial values that single precision stores exactly (see Tests), so no existing exact assertion
has to change.

### Bin index, band bins and labels

`BIN_COUNT = 10`. All three helpers **never raise**.

The arithmetic lives in one private helper, `_bin_of(v, lo, hi) -> int`, whose three arguments
are already `Decimal` and whose caller guarantees `lo < hi`; `v` may lie anywhere, including
outside `[lo, hi]` and beyond `±1e12`:
1. if `v <= lo` return 0; if `v >= hi` return 9 (clamping **before** dividing keeps the quotient
   below 10, so a tiny range cannot overflow the context);
2. otherwise `int(((v - lo) * 10) // (hi - lo))`, which is in `0..9`.

`bin_index(config, value) -> int | None` returns `None` if `value`, `min` or `max` is not
`is_number`, or if `not dec(min) < dec(max)`; otherwise `_bin_of(dec(value), dec(min), dec(max))`.

A value exactly on an interior bin edge lands in the **upper** bin (`0.3` on `[0, 3]` is bin 1;
the float formula `0.3/3*10` gives `0.9999999999999999` and bin 0). The distribution key is
`str(bin_index(...))`; a `None` index adds no key.

**Band bins** (`band_bins(config, target, tolerance) -> [lo, hi] | None`): `None` if `target`,
`tolerance`, `min` or `max` is not `is_number` or the range is invalid. Otherwise with
`low = dec(target) - dec(tolerance)` and `high = dec(target) + dec(tolerance)`:
`lo = _bin_of(low, dec(min), dec(max))`, `hi = _bin_of(high, dec(min), dec(max))`, and **if `high`
lies exactly on an interior bin edge and `high > low`, then `hi = hi - 1`**. "Exactly on an
interior edge" is tested without division: `high > min`, `high < max`, and
`((high - min) * 10) % (max - min) == 0`. It calls `_bin_of`, **not** `bin_index`: the band edges
are Decimals that can fall outside `[min, max]` or past `±1e12`, and `bin_index`'s `is_number`
gate would reject them.

**The shading rule this implements**, stated once: *a bin is in a band if a part of it of positive
width lies inside the band.* So on `[0, 100]` with target 50, tolerance 10 shades bins 4 and 5
(bin 6, `[60, 70)`, touches the band only at the single point 60), while tolerance 10.001 also
shades bin 6 (a width of 0.001 of it is inside). The one exception is a band of zero width
(`tolerance = 0`): it has no positive-width part, and it is defined as the target's own bin.

`targetBin = bin_index(target)`, `fullBins = band_bins(target, full_tolerance)`, and
`partialBins = band_bins(target, partial_tolerance)` when the band is in effect, else `null`.
**Full wins:** `partialBins` always contains `fullBins` (the partial band is wider), and the chart
draws a bin in `fullBins` with the full-credit style even though it is also in `partialBins`;
only bins in `partialBins` and not in `fullBins` get the partial style.

**Labels** (`bin_edge_labels(config) -> list[str] | None`): `None` if the range is invalid
(including the range-width rule); otherwise the 11 edges
`E[i] = dec(min) + i * (dec(max) - dec(min)) / 10` for `i = 0..10`, each printed with
`_round_sig(E[i], s)` using **one** digit count `s` for all eleven, chosen as:
1. start at `s = max(4, D)`, where `D` is the number of digits before the decimal point of the
   largest `abs(E[i])` (0 if it is below 1), so integer digits are never rounded away
   (`123456` stays `123456`, not `123500`);
2. while the 11 strings are not all distinct and `s < 15`, increase `s` by one.

Examples (all checked by running the rule): `[1900, 2025]` gives `1900, 1913, 1925, …, 2025`;
`[1000000, 1000010]` gives `1000000, 1000001, …, 1000010`; `[2020.5, 2025.5]` gives
`2020.5, 2021, 2021.5, …, 2025.5`; `[0, 1234560]` gives `0, 123456, 246912, …`; `[-1, 1]` gives
`-1, -0.8, …, 0, …, 1`. With the range-width rule, no label exceeds 13 characters and the 15-digit
cap is never reached in practice. Because only this one function produces labels, the host
screens and the report always agree.

**Edited after play.** A host may edit `min`/`max`/`target` of a question that already has stored
answers (the not-live guard only blocks edits while a session is live). Stored answers outside
the new range clamp into bin 0 or 9 in summaries and the report, and the reveal shown is the
**current** definition, not the one that scored the answers. Stored `points_awarded` never
changes. This is accepted, and is the same class of drift every other type has when its answer
key is edited after play.

The distribution key is built in **three** places, all of which call `bin_index`:
1. `game_service.record_answer` (live, into Redis via `state.increment_answer_dist`);
2. `game_service.get_host_question_summary` (rebuilt from stored answers);
3. `report_service._extract_answer_keys(q, answer_data)` (returns a list; add a branch returning
   `[str(bin)]` or `[]`).

`get_player_question_summary` builds no distribution.

### Gateway (`backend/app/websocket/gateway.py`)

- `_question_payload`: add `binEdges`, `minText` and `maxText` for this type (above). It still
  never forwards `answer_data`.
- Personal `question_results`: add `yourAnswerText` for this type (above), next to the existing
  `image_labeling` `yourAnswer` branch.
- `_answer_reveal` (one of the four reveal copies): add a branch returning the ACCURACY reveal
  from `numeric_estimate.answer_reveal`. It sits after the existing `COMPLETENESS` early return.
- `on_submit_answer`: add a shape check after the question is loaded, next to the `multi_select`
  and `image_labeling` checks, for **both** grading modes (so "any valid number" in D5 means
  valid), skipped for every other type. In order:
  1. `answer_data` must be a `dict` (the handler's `data.get("answer_data") or {}` lets a
     non-empty list or string through, and `.get` on it would raise);
  2. `question.config`'s `min`/`max` must be `is_number` and `dec(min) < dec(max)` (a legacy row
     or a type change can leave them malformed): otherwise `_emit_error(sid, "This question is
     misconfigured")`;
  3. `value = answer_data.get("value")` must be `is_number` and satisfy `min <= value <= max`
     (Decimal comparison): otherwise `_emit_error(sid, "numeric_estimate answer must include a
     finite numeric 'value' within the allowed range")`;
  4. replace `answer_data` with `{"value": value}`, so nothing else the client sent is stored;
  5. replace the client's `answer_time_ms` with the server's elapsed time,
     `_question_elapsed_ms(current_q_state)`, exactly as the `image_labeling` path does (the
     client's value is otherwise stored unvalidated);
  6. **claim first**, exactly as the `image_labeling` path does: call
     `state.mark_answered(...)`, which returns `True` only for the call that added the player to
     the answered set; if it returns `False`, emit `answer_received` with `alreadyAnswered: true`
     and stop; otherwise call `record_answer`, and if that raises, `state.unmark_answered(...)`
     before re-raising. This closes the race in which two concurrent `submit_answer` events both
     pass the earlier `has_answered` check and score twice. `record_answer` itself calls
     `mark_answered` again; that is harmless, because the set add is idempotent. (The
     `image_labeling` path also clears a draft; this type has no drafts.) One inherited weakness
     remains, shared with `image_labeling`: if `record_answer` fails **after** it has added to the
     Redis score, the unmark allows a retry that adds again. It is not introduced here and is
     out of scope.

  On any failure in steps 1 to 3 it returns without marking the player answered. A socket `error`
  replaces the player's game view until the socket reconnects (player `GameLayout` clears it on
  `connect`), so the **client check is the only path a real player should hit**; the server check
  exists for hostile or buggy clients. The client and server must therefore agree exactly on the
  edges, which are tested (see Tests): `min`, `max`, `0`, `-0`, the decimal-comma cases and
  leading-dot decimals.

### Reveal copies and summaries

The correct-answer reveal exists in **four** copies, and all four gain a `numeric_estimate`
branch that calls `numeric_estimate.answer_reveal(config, answer_data, grading_type)`:
`gateway._answer_reveal`, `game_service.get_player_question_summary`,
`game_service.get_host_question_summary`, `report_service._answer_reveal`.
`get_host_question_summary` also adds `binEdges`, `minText` and `maxText` to this type's items,
and `get_player_question_summary` adds `playerAnswerText`.

### Session report (`report_service.py`)

Add `_render_numeric_histogram(q, dist, reveal, answered)` as a new `elif` in the inline chart
`if/elif` chain: a header line "Range {minText} to {maxText} {unit}", then, for `ACCURACY` with a
non-`null` target, "Answer: {targetText} {unit} (full credit within {fullToleranceText}; partial
within {partialToleranceText})" with the partial clause omitted when there is no band, then a
table of the 10 bins (label range from `bin_edge_labels`, count, bar) with the target's bin and the
band bins marked (full wins, as on the host) when the bin fields are not `null`. Rules, because
this is HTML served to hosts:
- every text value (`unit`, labels) passes through `_esc()`;
- bar widths are integer percentages, never interpolated floats;
- if `bin_edge_labels` returns `None` (a legacy row), render no chart (`""`), the chain's existing
  fallback;
- add `"numeric_estimate": ("Numeric Estimate", "badge-mc")` to the `type_badge` mapping.

The prompt is already sanitised at its single choke point, `game_service._sanitize_prompt`; this
type adds no new prompt-writing path.

### Export / import

No format change. A question exports as `type`, `grading_type`, `prompt`, `config`,
`answer_data` and imports through `QuestionCreate`, which validates it with the rules above.
`GAME_BUNDLE_VERSION` is 2 (T8 MR A); version-1 files still import. A `numeric_estimate` question
with a prompt image uses the v2 bundle like any other type.

### Registry changes (T8's `schemas/image_refs.py`, on `main`)

- `IMAGE_CONFIG_KEYS["prompt_image_id"].allowed_types` is an **explicit `frozenset`** of the four
  original types (it excludes `image_labeling`); add `numeric_estimate` to it. Without this a
  prompt image on this type is a 422.
- `CONFIG_KEYS_BY_TYPE["numeric_estimate"] = {"min", "max", "unit", "prompt_image_id",
  "prompt_image_alt"}`. Unlike the four original types, this type **opts in** to rejecting keys
  outside this set (like `image_labeling`); there is no stored legacy data to protect, and it
  stops a secret from being put in the public `config`. Editors also use the entry to drop stale
  keys on a type change.

### Frontends

**Player** (`frontend/player/src/`; these files are in Amiah's context area, so she is told which
touchpoints this adds):
- `pages/game/QuestionPage.tsx`: a new branch before the "Unsupported question type" fallback,
  copying the layout every branch repeats (the "Question N of M" label, `TimerBar` with
  `key={questionId}`, the submitted line, the locked message). **The prompt is host-screen only,
  as for every other type**; the player sees the number field, the unit and the range hint
  "Between {minText} and {maxText} {unit}" (server strings, never the raw numbers). Text typed
  but not submitted when the question locks is lost; the field is disabled and the existing
  locked message shows.
- **Per-question state.** The page does not always remount on a new question (player game context
  file, "Same-path navigation"), so `submitted`, `startTimeRef` and the new typed text all carry
  over. Add **one** `useEffect` keyed on `questionId` that resets all three. This also fixes the
  existing hazard for every type, and is called out to Amiah in review. Any new hook goes
  **above** the page's early returns.
- **The input.** If `config.min < 0` use a plain text field with **no** `inputMode` (the iOS
  decimal keypad has no minus key, and a "-1 to 1" correlation question must be answerable on an
  iPhone); otherwise `inputMode="decimal"`. The text is parsed by a pure function
  `parseNumeric(text) -> number | null | "ambiguous"` in `frontend/player/src/lib/numeric.ts`:

  | Input | Result |
  |---|---|
  | `5`, `-5`, `0`, `-0` (becomes `0`), `1.5`, `-1.5`, `1,5`, `-1,5`, `.5`, `-.5`, `,5` | the number |
  | `1.000` | `1` (a dot is always a decimal point) |
  | `1234,567` | `1234.567` (four or more digits before a comma cannot be a thousands group, so the comma is a decimal comma) |
  | `1,000`, `12,500`, `0,500` (comma followed by exactly three digits, one to three digits before it) | `"ambiguous"`: inline message "Use a dot for decimals, for example 1.5" |
  | `5.`, `+5`, `1e3`, `1 000`, `1,000,000`, `5-`, Unicode minus, empty, `-`, `.` | `null`: inline "Enter a number" |
  | a digit string so long that `Number` gives `Infinity` (for example 400 nines) | `null` |

  Grammar for the number case: after trimming outer spaces, `^-?(\d+([.,]\d+)?|[.,]\d+)$`; then
  the ambiguity rule `^-?\d{1,3},\d{3}$`; then the comma becomes a dot and the text is parsed with
  `Number`; a non-finite result is `null`, and `-0` becomes `0`. Submit is disabled until the text
  parses to a number with `min <= n <= max`; out of range shows the inline range message and
  nothing is sent.
- **Checking the parser.** There is no JS test runner in this repo, and adding one is out of
  scope. Instead a committed script, `frontend/player/scripts/check-numeric-parser.ts`, imports
  `parseNumeric` and asserts every row of the table above, exiting non-zero on a mismatch. It is
  **run by hand**, not by CI: CI's frontend job uses `node:20`, which cannot run TypeScript files.
  Run it with `node frontend/player/scripts/check-numeric-parser.ts` on Node 23.6 or newer, or add
  `--experimental-strip-types` on Node 22.6 to 23.5. `numeric.ts` must therefore use only erasable
  TypeScript syntax (no enums or parameter properties). The script lives outside `src/`, so CI's
  `tsc --noEmit` does not compile it, and the pipeline is not changed (T2 forbids altering it to
  make checks pass, and adding a job is out of scope).
- `types/game.ts`: widen the `type` union and the `config` type (`min`, `max`, `unit`); add
  `binEdges`, `minText`, `maxText` to the question payload; add the reveal (with the bin and
  `*Text` fields) to `PlayerAnswerReveal`; add `yourAnswerText` to the personal results payload;
  add the answer (`{ value: number }`) to `QuestionSummaryItem.playerAnswer` and
  `playerAnswerText` to `QuestionSummaryItem`.
- **Results and recap.** The existing `describeAnswer`, `describePlayerAnswer` and
  `describeCorrectAnswer` receive only `options`, so this type is **not** routed through them
  and their signatures do not change. A new helper `describeNumeric(text, unit)` in
  `lib/numeric.ts` joins a server string and the unit ("{text} {unit}", or just "{text}"); it
  never formats a number. `ResultsPage` shows "You said {describeNumeric(yourAnswerText, unit)}"
  from the personal results, so it survives a reload, and omits that line when
  `yourAnswerText` is `null` (no answer); the recap uses the summary item's `playerAnswerText`.
  - Under `ACCURACY` the generic "Correct!/Incorrect" header is **replaced** by the tier line:
    with `pointsValue > 0`, "Spot on!" if `yourPoints >= pointsValue`, "Close" if
    `yourPoints > 0`, else "Not quite"; with `pointsValue == 0`, "Recorded". `pointsValue` is
    `currentQuestion.pointsValue` on the results page and `item.maxPoints` in the recap. Because
    stored points are single precision, compare `yourPoints >= pointsValue - 0.005`.
  - Under `ACCURACY` the page and the recap **always** show "Answer:
    {describeNumeric(reveal.targetText, unit)}", including for full and partial credit (the
    recap's generic `showCorrectAnswer = !isCorrect` does not apply to this type); the line is
    omitted if `targetText` is `null` (a malformed stored row).
  - Under `COMPLETENESS` the page keeps its existing "Answer recorded!" wording.

**Host** (`frontend/host/src/`):
- `components/NumericHistogram.tsx` (new, shared): props `binEdges`, `distribution`, optional
  `reveal`. Draws the 10 bins labelled with the server's `binEdges` and each bin's count;
  highlights `reveal.targetBin`; shades the bins in `reveal.fullBins` with the full-credit style
  and the bins in `reveal.partialBins` but not in `fullBins` with the partial style (full wins),
  when they are not `null`; and prints the answer and tolerances as text from the server strings
  ("Answer: {targetText}. Full credit: within {fullToleranceText}; partial: within
  {partialToleranceText}", the partial clause omitted when there is no band) so the shading is
  never the only carrier. Each bar carries its count as
  text; the component has an `aria-label` summarising the distribution (T9). It computes neither
  bins nor labels. Used by `ResultsPage.tsx` and `GameOverPage.tsx`, which already duplicate
  bar-chart code; this type must not add a third copy. `frontend/host/src/components/CLAUDE.md`
  is updated for the new component.
- Where the data comes from: `ResultsPage` uses `currentQuestion.binEdges` and
  `currentQuestion.config` from the game context (the host `question_results` payload carries
  neither); `GameOverPage` uses the summary item's `binEdges` and `config`. A host refresh while on
  the results screen loses the chart: the host's `sync_state` restores the question (its
  `currentQuestion` is the full `_host_question_payload`), but `question_results` is not re-sent
  (existing limitation, same as every type).
- `pages/game/QuestionPage.tsx`: the type-badge label map gets "Numeric Estimate"; the live view
  shows "{minText} to {maxText} {unit}" and the existing answered-count status.
- `pages/game/GameOverPage.tsx`: its own type-label map (near the top of the question card) also
  gets "Numeric Estimate".
- `pages/game/ResultsPage.tsx`, `pages/game/GameOverPage.tsx`, `types/game.ts` (and
  `GameLayout.tsx` only if its state types need the widened union): use `NumericHistogram` and the
  widened types.
- `pages/QuestionEditorPage.tsx` (the Host editor): a "Numeric estimate" option in the type
  select; a form section with Minimum, Maximum, Unit and, under `ACCURACY`, Target, Full-credit
  tolerance and an optional pair Partial-credit tolerance / Fraction of points; the type's label
  in the question list's label map and a one-line summary in the question list row (the per-type
  maps near the type select and the list). `questionToForm` and `formToPayload` map the flat form
  to `config` / `answer_data` exactly as specified above, trimming `unit`. Form state holds
  strings. The editor's number grammar is the author's, not the phone player's: **a dot only**
  (a comma is an inline error), leading-dot allowed, and **exponent notation accepted**
  (`^-?(\d+(\.\d+)?|\.\d+)([eE][-+]?\d+)?$`), so a value like `1e-7` that `questionToForm` shows
  via `String(n)` can be saved unchanged. The `unit` length is counted in code points
  (`[...unit].length`), as the server's `len()` does; JavaScript's `.length` counts UTF-16 units and
  would reject an emoji unit the server accepts.
- **Save and type-change rules.** The editor follows T8's rules for every editor: **save from the
  stored config** (spread the stored `config`, then set `min`, `max`, `unit`), and **on a type
  change drop the keys outside `CONFIG_KEYS_BY_TYPE[new_type]`**. No helper for this exists on
  `main` today (the Host editor has no image or type-key code yet; T8's editor MR will add it). So:
  - if T8's editor MR has merged when MR 2 is written, use its helper and its frontend copy of the
    key map;
  - otherwise MR 2 adds the minimum itself: `frontend/host/src/lib/configKeys.ts` with a
    `CONFIG_KEYS_BY_TYPE` mirror of the server map (all six types) and a
    `dropForeignConfigKeys(config, newType)` function, used by the editor on a type change; the
    T8 editor MR then reuses this file instead of writing its own.

  Either way the editor never rebuilds `config` from scratch. Client-side checks mirror the server
  rules for fast feedback; the server remains the authority.
- The Admin editor is **not** changed (D9).

## Alternatives

1. **Ordering ("put these in sequence")** as the party type. More distinctive, but roughly
   twice the UI (drag and touch handling on phones) and a more involved partial-credit rule,
   on a two-day schedule. Rejected for scope, not merit.
2. **Relative (percentage) tolerance.** Needed for "population of a city"-style questions
   spanning orders of magnitude. Rejected for v1: it doubles the authoring form and the
   boundary tests. A `tolerance_mode` key can be added later without breaking stored questions.
3. **Linear decay** (`points * (1 - distance / scale)`). Smoother, but authors cannot tell a
   player what "close" means, it produces awkward fractional points and a harder reveal.
4. **A slider** instead of a number field. Cannot express precision (a thumb on a phone cannot hit
   0.05 on a 0 to 1 range). Rejected.
5. **Reuse `fill_in_the_blank` with numeric strings.** No distance credit; string matching is the
   wrong tool for numbers. Rejected: it is the very gap this type fills.
6. **Epsilon comparison** (`abs(a - b) <= tol + 1e-9`). Hides boundary bugs instead of removing
   them and picks an arbitrary epsilon. `Decimal(str(x))` is exact for the inputs.
7. **Chart by closeness tier** (three bars) instead of a histogram. Simpler, but a histogram shows
   the room's spread, which is the point of a party estimate. Rejected.
8. **Put scoring only in `game_service`.** The reveal, bins and labels are also needed by the
   gateway and the report; a shared pure module avoids more copies of type-specific logic and
   unit-tests without Docker.
9. **Let each frontend compute bins, bands and labels.** Two implementations (Python and
   JavaScript) of the same formula disagree on edges and ties (the first label draft did: `1912.5`
   printed as `1912` in Python and `1913` in TypeScript). The server sends all three instead.
10. **Refuse range/target edits once a question has stored answers.** Would remove the drift
    described under "Edited after play", but no other type does it and it would block fixing a
    typo in a played game. Rejected; the drift is documented instead.
11. **Normalise `unit` on save.** Would need the same code on create, update and import, because
    `update_question` stores `body.config` as sent. Validating "already trimmed" needs no
    normalisation anywhere. Rejected.

## Detailed Implementation

### Files expected to change

Backend:
- `backend/app/schemas/numeric_estimate.py` (new): `TYPE`, `BIN_COUNT`, `is_number`, `dec`,
  `validate_numeric_estimate`, `score_estimate`, `_bin_of` and `_round_sig` (private),
  `bin_index`, `band_bins`, `bin_edge_labels`, `display_number`, `answer_reveal`.
- `backend/app/schemas/admin.py`: add the type to the `type` pattern of **both** `QuestionCreate`
  and `QuestionUpdate`; one branch in `QuestionCreate.validate_structure`.
- `backend/app/schemas/image_refs.py`: the two registry changes above.
- `backend/app/services/game_service.py`: `calculate_score` branch; `record_answer`
  distribution branch; reveal branch in both summary functions; distribution branch and
  `binEdges` in `get_host_question_summary`.
- `backend/app/websocket/gateway.py`: `binEdges`, `minText`, `maxText` in `_question_payload`;
  `_answer_reveal` branch; `yourAnswerText` in the personal `question_results`; the shape check,
  server answer time and claim-first path in `on_submit_answer`.
- `backend/app/services/report_service.py`: `_answer_reveal` and `_extract_answer_keys`
  branches; `_render_numeric_histogram`; the badge entry.
- `scripts/simulate_players.py`: a branch that submits a random in-range value.
- Context docs updated in the same change: `schemas/CLAUDE.md`, `services/CLAUDE.md`,
  `websocket/CLAUDE.md`, `models/CLAUDE.md` (the type list and the `SessionScore.answer_data`
  shape), and every frontend context file touched (host pages and components, player pages/game
  and lib).

Tests (T5):
- `tests/unit/test_numeric_estimate.py` (new, pure, no Docker).
- `tests/integration/test_numeric_estimate.py` (new).
- `tests/integration/engine/scoring.py` and `scenarios/all_question_types.py`: an **independent**
  mirror of the scoring (it must not import `numeric_estimate`) and one scenario per grading
  mode, per that file's own header ("Adding a question type"). `scoring.py`'s `_build_reveal` also
  gets a `numeric_estimate` branch (today it returns `{}` for an unknown type, so the reveal-type
  assertion in `test_game_flow.py` would fail). That branch reproduces only the reveal's `type`
  and raw `target`/tolerance fields; it does **not** reimplement bins, labels or display strings,
  which are asserted in `tests/integration/test_numeric_estimate.py` against fixed expected
  values. The scenarios use `points_value = 1000` and `partial_fraction` of `0.5` or `0.25`, whose
  products (`500`, `250`) single precision stores exactly, so `tests/integration/test_game_flow.py`
  keeps its exact assertions and is **not** modified.

Frontend:
- Player: `pages/game/QuestionPage.tsx`, `pages/game/ResultsPage.tsx`,
  `pages/game/GameOverPage.tsx`, `types/game.ts`, `lib/numeric.ts` (new),
  `scripts/check-numeric-parser.ts` (new).
- Host: `components/NumericHistogram.tsx` (new), `pages/game/QuestionPage.tsx`,
  `pages/game/ResultsPage.tsx`, `pages/game/GameOverPage.tsx` (including its type-label map),
  `types/game.ts`, `pages/QuestionEditorPage.tsx`, `lib/configKeys.ts` (new, only if T8's editor MR
  has not merged first; see "Save and type-change rules"), and `pages/game/GameLayout.tsx` only if
  its types need it.

### Order of work and MRs

The T8 registry and `update_question` re-validation (T8 MR A) and the `image_labeling` switch
sites (T7 MR 1) are **already on `main`**, so this work branches from `main` and edits the shared
sites (`calculate_score`, `record_answer`, the four reveal copies, both summaries, the report, the
test engine) on top of the merged code.

- **MR 1, backend:** everything under "Backend" and its tests. Mergeable alone for the API, but
  once it is on `main` a host can create or import the type while the host and player apps still
  show "Unsupported question type" and no chart.
- **MR 2, host** and **MR 3, player.** **No sample game or demo uses the type until both have
  landed.**
- Then **T6:** sample games, which need every new type importable.

### Tests (what they must prove)

Unit (`tests/unit/test_numeric_estimate.py`):
- `is_number`: accepts `0`, `-0.0`, `1e12`, `-1e12`, a normal float; rejects `True`, `False`,
  `NaN`, `Infinity`, `-Infinity`, a string, `None`, `1e12 + 1`, and **`10**400` without raising**.
- Validation accepts a minimal valid ACCURACY and COMPLETENESS question, accepts
  `min=0.4, max=0.7, full_tolerance=0.3`, and rejects: a foreign key in `config` (including a
  `target` key); missing `min`/`max`; `min >= max`; booleans where a number is expected; `NaN` and
  `Infinity`; **`10**400` as `min`, as `target` and as a tolerance**; target outside range;
  negative or oversize tolerance; `partial_tolerance <= full_tolerance`; `partial_fraction` of 0,
  1 or outside; only one `partial_*` key; an unknown `answer_data` key (`full_tolerence`); `unit`
  over 20 code points, not a string, with leading or trailing whitespace, or containing a control
  or format character (`\n`, `\x85`, `‮`), while a 20-code-point unit with an emoji is
  accepted; the range-width rule (`[0, 1e-300]` and `[1e12 - 1, 1e12]` rejected;
  `[1000000, 1000010]`, `[2020.5, 2025.5]`, `[0.000001, 0.000002]` accepted).
- Scoring: exactly on the full edge, just outside it, exactly on the partial edge, just outside
  it, far away, `0` as a legitimate value, negative targets; **the float-trap case `target = 0.1`,
  `value = 0.4`, `full_tolerance = 0.3` scores full points** (in floats `abs(0.4 - 0.1)` is
  `0.30000000000000004 > 0.3`); half-up rounding (`1 * 0.125 -> 0.13`, `0.5 * 0.35 -> 0.18`); a
  half-present or non-number partial pair scoring as **no partial band** (full tier still works);
  a broken full key (a boolean target) scoring `(0.0, False)` without raising.
- `bin_index`: `value == min` is bin 0, `value == max` is bin 9, `0.3` on `[0, 3]` is bin 1,
  midpoints, out-of-range clamping, `None` for a non-number, and **`None` without raising** for
  `max <= min` (`(0, 0)`, `(5, 5)`) and no exception for a tiny range (`[0, 1e-15]` with a value
  of `1e12`).
- `band_bins`: `[0, 100]`, target 50, tolerance 10 gives `[4, 5]` (not `[4, 6]`); tolerance 10.001
  gives `[3, 6]`; tolerance 0 gives the target's bin; target 90 with tolerance 10 gives `[8, 9]`
  (the upper edge is `max`, not an interior edge); bands clamped at both ends, including edges past
  `±1e12`; `partialBins` contains `fullBins`.
- `bin_edge_labels`: the five worked examples under "Labels" exactly, all 11 labels distinct in
  each, `None` for an invalid range (including a range-width violation).
- `display_number` and `_round_sig`: `0.30000000000000004 -> "0.3"`, `1e-7 -> "0.0000001"`,
  `1000 -> "1000"`, `-0.0 -> "0"`, `-1912.5` at 4 digits `-> "-1913"` (half away from zero),
  `None` for a non-number.
- `answer_reveal`: a malformed stored row (missing target, non-number tolerance) returns `null`
  fields and does not raise.

Integration (`tests/integration/test_numeric_estimate.py`):
- API, host and admin: create valid (201 and the response shape); a table of invalid bodies (422,
  message at `detail[i].msg`); an update that breaks the structure is 422; a `PUT` changing `type`
  to `numeric_estimate` without a valid `config` is 422; a `PUT` with a padded `unit` is 422 (the
  update path validates exactly like create); a host of a different course is 403; a game with a
  live session is 409 on edit and delete.
- **Secrecy** (the player's own `sync_state.currentQuestion` is the compact Redis record and
  carries no config; the player gets the question from `new_question`): the `new_question` a
  player receives, including the one re-emitted after `join_room` on reconnect, contains `min`,
  `max`, `unit` and `binEdges`; neither it, nor the player's `sync_state`, nor the host's
  `sync_state.currentQuestion` contains `target`, `full_tolerance`, `partial_tolerance` or
  `partial_fraction` anywhere in the serialised payload; a question created with a `target` key in
  `config` is rejected (422).
- Export then import round trip is equal **for a `numeric_estimate` question**; a bundle with an
  invalid `numeric_estimate` question is 422 and creates nothing; a version-1 file without the
  type still imports.
- Gameplay through real sockets: players answer exact, inside the partial band, outside, and on
  the edges; `answer_received` carries the right `pointsAwarded` and `isCorrect`;
  `question_results` carries the reveal (with the bin fields) and the bin-keyed distribution;
  `game_over` per-question summaries (with `binEdges`) and the final leaderboard match the
  engine's independent mirror.
- Shape rejections over the socket: a boolean `value`, a string, `null`, a missing key,
  `answer_data` that is a list or a string, a value below `min`, above `max`, `NaN` and
  `Infinity` each produce an `error` event, no score and no answered mark; a later valid
  submission is then accepted. (`10**400` is **not** in this list: see "Corrections found during
  implementation", item 1.) `value: 0` and `value: -0.0` are accepted. A submission carrying extra keys is stored
  as exactly `{"value": v}`. A question whose stored `config` has no `min` produces the
  "misconfigured" error and no score.
- **Double submit:** one player sends **five** `submit_answer` events concurrently (gathered, not
  awaited one by one); the test asserts exactly one `SessionScore` row, one score increment, one
  normal `answer_received` and four with `alreadyAnswered: true`. A single test cannot prove the
  absence of a race, so this is evidence, not proof; the guarantee comes from `SADD` being atomic.
  The unmark-on-exception branch cannot be exercised against the live stack, but it **is**
  covered, by a unit test in `tests/unit/test_numeric_estimate.py` that replaces Redis, the DB and
  `record_answer` with fakes (the approach `tests/unit/test_image_labeling_finalize.py` already
  uses): a failed score undoes the claim and re-raises; losing the claim scores nothing and does
  not undo the winner's claim; a refused answer claims nothing.
- The personal `question_results` carries `yourAnswerText` equal to `display_number` of the
  submitted value, and `null` for a player who did not answer; the stored `answer_time_ms` is the
  server's elapsed time, not the client's (a submission claiming `answer_time_ms: -5` is stored
  with a non-negative server value).
- The session report returns 200 for a game containing the type, renders the bin table with the
  target's bin and band bins marked, and a `unit` of `<b>x</b>` appears escaped. (A `<b>` unit
  passes validation: it is ordinary text that the report escapes and React renders as text.)
- `COMPLETENESS`: any in-range number earns full points; the reveal is `completeness`.
- Editing a played question (range or target) keeps stored `points_awarded` and still renders the
  report (no 500), with out-of-range stored values clamped.

Frontend: `tsc --noEmit` for host and player (CI-gated); the parser check script passes when run
by hand on Node 23.6+ (not CI-gated, see "Checking the parser"). Behavior in a browser is **not**
verifiable by the tools used to build this and is checked by hand.

### T6 requirement this creates

Each team member's games must include at least one question of each new type. This type goes
into this author's party game (as the headline) and into the classroom game (a small number
of estimation questions). The canvas type belongs to the other member; the games need both types
importable.

## Corrections found during implementation

Written after the backend was built and tested, as the process requires: the doc is updated when
implementation disagrees with it.

1. **A huge integer over the socket gets no reply.** The spec said `10**400` over the socket
   produces an `error` event. In fact the socket.io library refuses an absurdly large integer
   while decoding the packet (`engineio/json.py`: `Integer is too large`), *before*
   `on_submit_answer` runs: the server logs it, stays healthy and sends no reply, and nothing is
   scored. Over HTTP the same value is a clean 422. `is_number` still never raises, which
   protects every path that does not go through that library (HTTP validation, `calculate_score`
   called directly, the report). The integration test now asserts the real behavior (no score,
   no reply, the room still works) and the 422 over HTTP.
2. **The unmark-on-exception branch is testable.** The spec called it untested. A unit test with
   fakes covers it (see Tests).
3. **A pre-existing bug surfaced: `NaN` or `Infinity` in a request body that fails validation
   returned 500, not 422, for every question type.** The validation handler echoes the offending
   `input` into the error details, and `JSONResponse` refuses to render a non-finite float.
   This type's validation contract ("hostile numbers are a 422") needs it fixed, but it is not
   specific to this type, so it is its own fix (`fix/validation-error-nan-500`) with its own
   regression test, and this type's HTTP tests depend on it.
4. **A second dependency: the commit-timing restore.** `on_submit_answer` must commit the score
   row before it notifies anyone (`fix/restore-submit-answer-commit`). Without it a test that
   submits three answers and then shows results sees a score row missing (`yourPoints` 0 for a
   player who earned 500). This type's gameplay tests depend on it.
5. **`display_number` and the bin helpers live in the pure module and are also used by two
   extra helpers not named in the plan:** `check_answer` (the gateway's answer check, which makes
   it unit-testable) and `question_extras` (the public `binEdges`/`minText`/`maxText` fields).

## Risks and open items

| Risk | Mitigation | Status |
|---|---|---|
| Merge conflicts with `image_labeling` at the shared sites | Branch from current `main`, where `image_labeling` is merged; edit each site once | Resolved by order |
| Comma decimal separators and phone keyboards | Parser grammar and decision table; ambiguous `1,000` rejected; minus-capable keyboard when `min < 0` | Specified |
| Float boundary judgments | `Decimal(str(x))` at precision 60 everywhere, inclusive edges, boundary tests | Specified |
| Hostile huge numbers or degenerate ranges crashing a handler | `is_number`, `bin_index`, `band_bins`, `bin_edge_labels` and `answer_reveal` never raise; tested | Specified |
| Client/server disagreement replaces a real player's view | One grammar, exact edge tests; the server check is only for hostile clients | Specified |
| Double submission scoring twice | Claim-first via `mark_answered`, as `image_labeling` does; concurrency test | Specified |
| A secret placed in the public `config` | Foreign `config` keys rejected for this type; secrecy tests | Specified |
| Single-precision storage of partial points | Exact scoring; display formatting; tests use exactly-storable values | Accepted |
| Player pages are the other member's area | Touchpoints listed above and told to her; the per-question reset also fixes an existing hazard for every type, flagged in review | Open: confirm in review |
| Admin editor cannot author the type until MR4 deletes it | Admins author through the Host editor. A numeric question opened and saved in the Admin editor before MR4 merges is rejected by update re-validation (422), not silently corrupted. Prefer landing MR4 first. | Accepted |
| Editor helper for type changes is introduced by T8 editor work | Use it when it exists; do not write a second copy | Open |
| A colluding player (several accounts) learns the tier of a probe from `answer_received` before results | Already true of every type with partial or per-option points; a number is binary-searchable by collusion | Accepted |
| Editing a played question's range/target changes how stored answers are re-binned and revealed | Documented under "Edited after play"; points never change | Accepted |

## Definition of Done

- [ ] A `numeric_estimate` question can be created, edited and deleted by a host and by an
  admin, through the Host editor and the API, with the 422/403/409 behaviors above.
- [ ] A game containing it plays end to end: players submit through the number field, scoring
  matches the tiers, the host sees the histogram live in results and in the recap, and the
  recap shows the player's own answer and the target.
- [ ] Export, import and the session report handle it.
- [ ] Unit and integration tests above pass; the parser check script passes when run by hand;
  ruff (pinned) and `tsc` pass; existing tests still pass (`test_game_flow.py` unmodified; the
  engine gains only the new type's branches).
- [ ] Context docs updated for every directory whose code changed.
- [ ] The other member has been told which shared files and switch sites this touches, and each
  MR is reviewed and approved by her.

## Revision log

**v1** (commit `67f2e1e`): first design, from the design discussion.

**v2** (commit `0219a32`, after Goldfish round 1, a fresh-context session run against v1). 22
findings; each was checked against the code or by running it before it was applied.

| # | Finding | Disposition |
|---|---|---|
| 1 | `math.isfinite(10**400)` raises `OverflowError` | **Confirmed by running it.** `is_number` rewritten to compare, never convert; tests added |
| 2 | Float bin formula wrong on exact edges; frontend would recompute | **Confirmed** (`0.3/3*10` is `0.9999999999999999`). Decimal `bin_index`; reveal carries `targetBin`/`fullBins`/`partialBins` |
| 3 | `1,000` parsed silently as `1` | **Confirmed.** Exact grammar, ambiguity rule, decision table |
| 4 | iOS decimal keypad has no minus | Accepted; plain text input when `min < 0` |
| 5 | Validation compared raw floats (`0.7 - 0.4`) | **Confirmed.** All comparisons Decimal; case added |
| 6 | COMPLETENESS and `points_value == 0` wording | Accepted |
| 7 | `describe*` signatures cannot carry `unit` | Partly accepted: the data is available in context; numeric uses a new `describeNumeric` instead |
| 8 | Socket errors vs "may resubmit" | Accepted; the client check is the real path, edges must agree |
| 9 | Non-dict `answer_data`, malformed config, extra keys | Accepted; dict check, defensive config read, answer normalised |
| 10 | Scoring's defensive check covered only `value` | Accepted |
| 11 | Editing a played question | Accepted as documented drift |
| 12 | Host pages lack `config` | **Rejected as stated:** they read `currentQuestion.config` and the summary item's `config` |
| 13 | Player does not see the prompt | Accepted; host-screen only, like every type |
| 14 | `allowed_types` is a wildcard | **Rejected:** it is an explicit `frozenset` on `main` |
| 15 | `_extract_answer_key` signature | **Stale:** the merged helper is `_extract_answer_keys(q, answer_data)` |
| 16 to 22 | Tests, rounding, file list, MR order, non-goal, `unit`, collusion | Accepted |

**v3** (not committed on its own; Goldfish round 3 tested it as a working copy). Written after
Goldfish round 2, run against v2 with an explicit fact-check of every claim about the merged code. 18 findings plus a fact-check table. Each was checked before it was applied; the
arithmetic ones were run.

| # | Finding | Disposition |
|---|---|---|
| 1 | Scoring step 1 contradicted its own parenthetical about a half-present pair | **Confirmed** (my text). One rule: no partial band, full tier unaffected; test rewritten |
| 2 | `bin_index` raises on `max <= min` and on tiny ranges | **Confirmed by running** (`DivisionByZero`, `InvalidOperation`). Returns `None` for an invalid range; clamps before dividing; never raises |
| 3 | Python and TypeScript label rules disagree (ties, exponents, zero stripping) | **Confirmed by running** (`1912.5`: `1912` vs `1913`). Labels now come only from the server (`binEdges`), half-up, plain notation, with exact examples |
| 4 | Player `sync_state` secrecy test could not pass | **Confirmed.** Test now targets `new_question` (including the re-emit on reconnect) and the host `sync_state` |
| 5 | `points_awarded` is single-precision `FLOAT` | **Confirmed** (migration 003; `2.1` reads back as `2.0999999`). Scenarios use exactly-storable values; `test_game_flow.py` unchanged; display comparison tolerance stated |
| 6 | Float `round` vs half-up; zero-value partial band | **Confirmed by running.** Decimal `ROUND_HALF_UP`; zero-value band documented as allowed |
| 7 | `.5` rejected; editor cannot re-save `1e-7` | Accepted; leading-dot decimals allowed; editor grammar accepts exponents |
| 8 | Where `unit` is stripped | **Confirmed** (`update_question` stores `body.config` as sent). Validated as already-trimmed instead of normalised |
| 9 | Nothing stopped a secret in `config` | Accepted; this type rejects foreign `config` keys, like `image_labeling` |
| 10 | A band edge on a bin boundary over-shades a bin | Accepted; `band_bins` rule with the `[0, 100]` example and test |
| 11 | `answer_reveal` could raise and stall the host | Accepted; never raises, `null` fields on a malformed row |
| 12 | Double submit race | **Confirmed** (`mark_answered` returns whether it claimed; only `image_labeling` uses it). Claim-first for this type; concurrency test |
| 13 | Test gaps; parser check not committed | Accepted; tests added; the parser check is now a committed script runnable with Node |
| 14 | Decimal default precision is 28 digits | Accepted; local context of precision 60 |
| 15 | Tolerance cap vs range cap | Clarified: tolerances satisfy both `is_number` (at most `1e12`) and the range rule; not contradictory |
| 16 | Header, recap target, per-question reset, editor maps | Accepted; each spelled out |
| 17 | Bidi and C1 control characters in `unit` | Accepted; reject Unicode categories `Cc` and `Cf` |
| 18 | `test_game_flow.py` missing from files | Resolved by finding 5: it is deliberately unchanged |
| Fact-check | Socket error "for the rest of the game" is outdated | **Confirmed:** a reconnect clears it; wording fixed |
| Self-check | Before handover, every v3 rule was prototyped (23 Python checks, 24 parser rows, the editor grammar) | Found one new bug: `band_bins` called `bin_index` on Decimal band edges, which its `is_number` gate rejects. Fixed with the private `_bin_of` helper both use; all checks then pass |

**v4** (after Goldfish round 3, which ran every worked example and fact-checked the code; its
verdict was READY WITH MINOR EDITS, with no regressions from earlier rounds and no secrecy or XSS
findings). 16 findings; each was checked, by running it where it was arithmetic, before being
applied.

| # | Finding | Disposition |
|---|---|---|
| F1 | Engine `_build_reveal` returns `{}` for the new type, so `test_game_flow.py`'s reveal-type check fails and the "matches the mirror" claim is unproven | **Confirmed.** `_build_reveal` gets a branch for type and raw fields; bins, labels and strings are asserted in the new test file; `test_game_flow.py` still unmodified |
| F2 | Two concurrent submits do not prove claim-first | Accepted; five concurrent submits with exact counts; the unmark branch is stated as untested and why |
| F3 | Labels collide on narrow ranges at large offsets; `123456` printed as `123500`; `[0, 1e-300]` gives huge labels | **Confirmed by running** (11 identical labels for `[1000000, 1000010]`). New digit-count rule (integer digits kept, widened until distinct) plus a range-width rule; five worked examples checked by running |
| F4 | Precision 60 is not unbounded; band-edge test used division | Accepted; D6 states the bound; the edge test is a modulo, no division |
| F5 | The `0.1 + 0.2` test had no inputs | **Confirmed.** Concrete case: target 0.1, value 0.4, tolerance 0.3 scores full (fails in floats) |
| F6 | Shading rule looked discontinuous; no precedence | Accepted; one stated rule ("a positive-width part inside the band"), zero-width exception, full wins |
| F7 | No display rule for target, tolerances and answers | Accepted; server-sent strings from one `display_number`; report layout states where `unit` prints |
| F8 | Answer line lost on reload | **Confirmed** (`yourAnswer` already exists for `image_labeling`). `yourAnswerText` in personal results and `playerAnswerText` in the summary |
| F9 | The T8 editor helper does not exist on `main` | **Confirmed.** Defined fallback: `lib/configKeys.ts` with a key-map mirror and `dropForeignConfigKeys`, reused by T8's editor MR |
| F10 | Parser table missing `1234,567`, `1.000`, non-finite | **Confirmed by running.** Rows added; non-finite gives `null` |
| F11 | Parser script cannot run on CI's `node:20` | **Confirmed.** Stated as hand-run on Node 23.6+ (or 22.6+ with a flag); pipeline unchanged (T2) |
| F12 | Code points vs UTF-16 length for `unit` | **Confirmed by running.** Editor counts `[...unit].length` |
| F13 | Half-up on negatives | Stated: half away from zero, with `-1912.5` example and test |
| F14 | Client `answer_time_ms` stored unvalidated; retry can double-count Redis | First: accepted, server elapsed time as `image_labeling` does (helper verified to clamp at 0). Second: inherited, recorded as out of scope |
| F15 | Unknown `answer_data` keys | Accepted; rejected (a typo must not silently drop a tolerance) |
| F16 | Host `GameOverPage` type-label map not listed | Accepted; listed |
| Self-check | Every new v4 rule and example was prototyped before commit (14 label, range and display checks; band examples; the elapsed-time helper read in the source) | All pass |
