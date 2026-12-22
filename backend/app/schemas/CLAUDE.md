# backend/app/schemas/

## Purpose

Pydantic v2 models that define the **shape of every HTTP request and response body**. FastAPI
validates incoming JSON against them before a handler runs (a failure becomes a 422, see
`../common/CLAUDE.md`), and serialises ORM objects through the `*Response` models on the way out.

This is also the **only place question structure is enforced**. The database stores `config` /
`answer_data` as free-form JSON (see `../models/CLAUDE.md`), so `QuestionCreate`'s validator is
all that stands between a malformed question and the scorer.

Not here:
- **Socket.io payloads.** These are plain dicts built in `../websocket/gateway.py`; nothing
  validates them with Pydantic.
- **The game import/export file format.** It is checked by hand in the routers' `import_game`
  handlers (see "Import / export bundle" below).

## Contents

Task labels used below (T4, T6, T7, T8) refer to `instructions.md` at the repo root:
- T4: the host/admin restructure;
- T6: the sample game files;
- T7: the new question types;
- T8: image support.

Every **request** model except `GuestJoinRequest` sets `extra="forbid"`, so an unknown field
gives a 422 instead of being silently dropped. `GuestJoinRequest` ignores extra fields.

Only the response models built straight from ORM rows set `from_attributes=True`: `CourseResponse`,
`RosterEntryResponse`, `GameResponse`, `QuestionResponse`, `UserResponse` (and
`UserWithAccessResponse`), `MyCourseItem`, `MyGameItem` and `QuestionPublic`. The others are
built from dicts or keyword arguments, and `AdminSessionItem` sets it to `False` explicitly.

- **`admin.py`**: despite the name, these are used by **both** routers: everything
  `../routers/admin.py` accepts or returns, **and** the host-facing game, question and roster
  endpoints that T4 added to `../routers/game.py` (`/api/game/games`, `/api/game/courses/{id}/roster`).
  `../services/game_service.py` also imports `GameCreate`, `QuestionCreate` and `QuestionUpdate`,
  and `RosterUploadResult` is built by `../services/roster_service.py`.
  - **Courses:** `CourseCreate` (name ≤ 255, semester ≤ 50), `CourseUpdate` (all fields
    optional), `CourseResponse`.
  - **Roster:**
    - `RosterEntryResponse`;
    - `RosterUploadResult` (counts of rows imported, updated and deactivated, plus `errors`);
    - `RosterEntryPatch` (toggle `is_active` or fix a row);
    - `RosterRowIn` and `RosterImportPayload` (the pre-mapped rows sent by the admin UI's CSV
      column-mapping wizard; at least 1 row).
  - **Games:**
    - `GameCreate`: **`course_id` is required**; `max_players` is 1–500, default 150;
    - `GameUpdate`: **has no `course_id` field**, by design, because a game's course can't
      change after creation;
    - `GameResponse`.
  - **Questions:**
    - `QuestionCreate`, which has the structural validator (see below);
    - `QuestionUpdate`, which has **no structural validator of its own**. Since T8,
      `game_service.update_question` validates the merged result through `QuestionCreate` (see
      "Updates" below);
    - `QuestionResponse`, which **includes `answer_data`**, the answer key, so it is admin-only;
    - `QuestionReorder` (`order`: question IDs in their new order).
  - **Users:**
    - `UserCreate`: username is 3–50 characters of `[a-zA-Z0-9_-]` and is lowercased; password
      is 8–72 characters;
    - `UserUpdate`: `role` may only be set to `USER` or `ADMIN`, never `GUEST`;
    - `UserResponse`;
    - `UserWithAccessResponse`: adds `course_access` as a list of plain dicts. There is no
      `game_access` any more.
  - **Access and sessions:**
    - `CourseAccessGrant` (`course_id` plus `role`, `HOST` or `PLAYER`);
    - `AdminSessionItem` (one row of the admin's all-sessions table, built by hand rather than
      from an ORM object).
- **`auth.py`**: used by `../routers/auth.py`.
  - `LoginRequest` needs `username` + `password`, **or** `netid`. The `netid` path is a
    development shortcut, and it is the *router* (not the schema) that rejects it outside
    development.
  - Token responses: all three also carry `token_type`, which is always `"bearer"`.
    - `TokenResponse` and `RefreshResponse` return `access_token`.
    - `TempTokenResponse` returns `temp_token`, from the OAuth callback, plus `needs_onboarding`
      (default `false`).
  - `GuestJoinRequest`: `display_name` ≤ 50, a valid `email`, and a `room_code` of exactly 6
    characters.
- **`game.py`**: used by `../routers/game.py` (the host-facing API).
  - Rooms:
    - `RoomCreateRequest` (`game_id` and `course_id`, both positive);
    - `RoomCreateResponse` (`room_code`, `session_id`);
    - `ActiveSessionItem`;
    - `RoomInfoResponse`, returned by `GET /api/game/rooms/{room_code}`. The public
      `/rooms/{room_code}/ping` returns only `{"status": ...}`.
  - `MyCourseItem` and `MyGameItem`: the host's course and game lists.
  - `ScoreResult` (`points_awarded`, `is_correct`): **not an HTTP schema**. It is the return type
    of `game_service.calculate_score`.
  - `QuestionPublic`: a "client-safe" question without `answer_data` or `grading_type`. **Nothing
    imports it.**
  - `ImageResponse` (T8): an image library entry (metadata only, plus `url` =
    `/api/images/{id}` and `reference_count` = distinct questions in the course using it). Built
    from a dict by `image_service`.
- **`image_refs.py`** (T8): the **one registry of `config` keys that hold image ids**, read by the
  shape rules here and by `../services/image_service.py` (delete scan, export, references).
  `UUID_RE` (lowercase UUIDv4 only), `ImageKeySpec` (`kind`, `allowed_types`,
  `locks_dimensions`, `alt_key`), `IMAGE_CONFIG_KEYS` (`prompt_image_id` with alt
  `prompt_image_alt`; `option_image_ids` for the two choice types; `canvas_image_id`
  with alt `canvas_image_alt`, `locks_dimensions`, for `image_labeling`), the derived
  `IMAGE_COMPANION_KEYS`, `CONFIG_KEYS_BY_TYPE`, and `validate_image_config`, the pure shape
  check `QuestionCreate` calls. It must never import services or the DB. **A new question type
  must be added to `CONFIG_KEYS_BY_TYPE` and to the `allowed_types` of each image key it may
  use**; a type missing from `prompt_image_id.allowed_types` gets a 422 for any prompt image.
- **`image_labeling.py`** (T7, canvas): the pure rules for the `image_labeling` type
  (`docs/plans/image-labeling.md`): `validate_image_labeling` (called by `QuestionCreate`
  before the generic image rules), `spot_spacing_error` (the aspect-corrected 0.04 gap, run by
  the service layer, which knows the image's size), and the helpers every reveal and
  distribution site shares: `answer_reveal` and `distribution_keys`, which skip spot and label
  ids no longer in the current config.
- **`numeric_estimate.py`** (T7, party type; `docs/plans/numeric-estimate.md`): the pure rules for
  `numeric_estimate`, one number per answer scored by distance from a hidden target. It holds
  validation (`validate_numeric_estimate`, called by `QuestionCreate` before the generic image
  rules), scoring (`score_estimate`), the host histogram's bins (`bin_index`, `band_bins`,
  `bin_edge_labels`), the one number formatter (`display_number`), the reveal (`answer_reveal`) and
  the gateway's answer check (`check_answer`). Every helper that handles stored or client data
  **never raises**, and all arithmetic is `Decimal(str(x))` at precision 60, never floats. See its
  docstring and the plan for the exact rules.

## Question validation rules (`QuestionCreate.validate_structure`)

**Field checks**, applied first:
- `type` must match `multiple_choice|true_false|fill_in_the_blank|multi_select|image_labeling|numeric_estimate`;
- `grading_type` must be `ACCURACY` or `COMPLETENESS`;
- `prompt` is 1–2000 characters;
- `time_limit_seconds` is 2–300 (default 30);
- `points_value` is 0–100000 (default 1.0);
- `order_index` is ≥ 0, or omitted to append the question at the end.

**Per-type rules**, from the model validator:

| `type` | Always required | Also required under `ACCURACY` |
|---|---|---|
| `multiple_choice` | `config.options`: a list with ≥ 2 items | `answer_data.answer_points`: a list the same length as `options`, all numbers ≥ 0 |
| `true_false` | nothing | `answer_data.answer_points`: a dict with exactly the keys `"true"` and `"false"` |
| `fill_in_the_blank` | nothing | `answer_data.acceptedAnswers`: a non-empty list of non-blank strings<br>`answerPoints`: a list the same length, all numbers ≥ 0<br>optional `editDistance`: an int ≥ 0 (default 0) |
| `image_labeling` | `config` exactly `canvas_image_id` (required), `canvas_image_alt`, `spots` (2–6 `{id, x, y}`, x/y finite non-bool in [0, 1]), `labels` (`n_spots`–8 `{id, text}`, text ≤ 40, unique case-insensitively); ids `^[a-z0-9]{6,12}$`, spot and label ids disjoint; **`answer_data.correct`** maps every spot to a distinct label (required under COMPLETENESS too); `time_limit_seconds` ≥ 20; any other config key is rejected for this type only | — (the always-required rules already include the answer key) |
| `numeric_estimate` | `config` only `min`, `max` (numbers, `min < max`, at most 1e12, range at least 0.000001 wide and a billionth of the larger end), optional `unit` (≤ 20 characters, already trimmed, no control or format characters), plus the prompt-image keys; any other `config` key is a 422 (the config is public) | `answer_data` only `target` (in range), `full_tolerance` (0 up to the range width), and optionally together `partial_tolerance` (> full, ≤ range width) and `partial_fraction` (0 < f < 1); any other key is a 422 |
| `multi_select` | `config.options`: a list with ≥ 2 items | `answer_data.answer_points`: a list the same length as `options`, all numbers (**negatives allowed**, as penalties for wrong picks) |

Under `COMPLETENESS`, only the "always required" column applies. Any non-empty answer then
scores full points (see `../models/CLAUDE.md`).

The `config` keys in use are `options`, fill_in_the_blank's optional `maxLength` (never checked
or read by the backend; only the player UI uses it), and T8's image keys.

**Rules for every type since T8** (`validate_image_config` in `image_refs.py`, then the option
check):
- image ids are `null` or a lowercase UUID; a key is allowed only on its `allowed_types`;
- any key whose name, lowercased without `_`/`-`, contains `imageid` or `imagealt` and isn't
  registered gives 422 (catches `promptImageId`, `prompt_imageid`, …);
- `option_image_ids` has the same length as `options`;
- an alt key is required (non-blank, ≤ 255) when its image key is non-null, and must be
  **absent** otherwise (`null` and `""` are 422 too);
- every `multiple_choice`/`multi_select` option must be a string that is non-blank after
  `strip()`.

Whether an id is an image **in this game's course** needs the DB, so it is checked in the service
(`image_service.assert_images_usable`, 422 `INVALID_IMAGE_REFERENCE`).

**Player answer shapes.** These are not validated here. Players submit over Socket.io, and the
scorer reads these keys:

| `type` | Player submits |
|---|---|
| `multiple_choice` | `{"selectedIndex": int}` |
| `true_false` | `{"selectedValue": bool}` |
| `fill_in_the_blank` | `{"text": str}` |
| `multi_select` | `{"selectedIndices": [int, ...]}` |

See `../models/CLAUDE.md` for how each is scored.

## Walkthrough: creating a question

`POST /api/admin/games/{game_id}/questions` with a JSON body:

The same flow runs from the host route `POST /api/game/games/{game_id}/questions`; only the auth
step differs.

1. **Auth:**
   - admin route: `require_admin` (see `../common/CLAUDE.md`);
   - host route: `require_user`, then `assert_host_can_use_game` inside the handler, so the caller
     must be HOST of the game's course, or an admin.
2. **Field validation:** FastAPI parses the body into `QuestionCreate`. Unknown fields, a bad
   `type`, a prompt that's too long and so on are rejected with 422 `VALIDATION_ERROR`.
3. **Structural validation:** `validate_structure` applies the per-type rules above. A failure
   raises `ValueError`, which also becomes a 422. The body's `detail` is a **list**, and the
   message is at `detail[i].msg`, prefixed with `"Value error, "`.
4. **The handler**, the shared `game_service.create_question` in `../services/game_service.py`
   (both routers call it):
   1. returns 404 if the game doesn't exist;
   2. **cleans the prompt with `bleach`**, keeping only the tags `b`, `i`, `br` and `u` and
      stripping everything else;
   3. if `order_index` was omitted, sets it to the current maximum + 1;
   4. inserts the `Question`.
5. **Response:** the ORM row is serialised through `QuestionResponse`.

```mermaid
flowchart LR
    A[JSON body] --> B{"QuestionCreate<br/>field checks"}
    B -- fail --> V[422 VALIDATION_ERROR]
    B --> C{"validate_structure<br/>per-type rules"}
    C -- fail --> V
    C --> D["create_question<br/>bleach prompt, set order_index"]
    D --> E[(questions row)]
    E --> F[QuestionResponse JSON]
```

**Updates validate like creates (since T8).** `PUT …/games/{game_id}/questions/{question_id}` (on
either `/api/admin` or the host's `/api/game`) parses into `QuestionUpdate`, which has only the
field checks. The shared `game_service.update_question` then:
1. refuses with **409** while the game has a `LOBBY`/`IN_PROGRESS` session
   (`assert_game_not_live`);
2. merges **exactly eight stored fields** (`type`, `grading_type`, `prompt`, `config`,
   `answer_data`, `time_limit_seconds`, `points_value`, `order_index`) with the non-null patch
   fields and validates the result through `QuestionCreate`. Never the whole ORM row:
   `extra="forbid"` would reject `id`, `game_id`, …;
3. **if the request didn't send `prompt`, validates with a placeholder prompt** and keeps the
   stored one. The stored prompt has been through bleach, which can make it longer than 2000
   characters (escaped `<`) or empty, so re-checking it would 422 every later edit;
4. re-raises a `pydantic.ValidationError` as `RequestValidationError`, so the response is the
   standard 422 `{"error": "VALIDATION_ERROR", "detail": [...]}` (a bare one would be a 500);
5. checks only image ids the update **adds** (`assert_images_usable`), so an existing dangling
   reference never blocks an unrelated edit;
6. copies each non-null field onto the row, still cleaning `prompt`. `get_db` commits when the
   request ends.

**Consequence:** a question already stored in an invalid shape (possible before T8) fails every
later update, even a time-limit change, until the same request also fixes it.

## Import / export bundle

There is no Pydantic model for the file format. It lives in `game_service`:
- **Building** the export bundle: `export_game_bundle` (always **version 2** since T8);
- **parsing, validating and inserting** an upload: `import_game_bundle` (T8), shared by both
  routers' `import_game`, which keep only their own access check. It calls
  `create_game_with_questions`, which now also takes the bundle's new `Image` rows;
- **the version constant**: `GAME_BUNDLE_VERSION = 2` (the export version; import accepts 1 and
  2).

```json
{
  "format": "buzzer/game",
  "version": 1,
  "game": { "title": "...", "description": "...", "max_players": 150 },
  "questions": [
    { "type": "multiple_choice", "grading_type": "ACCURACY", "prompt": "...",
      "config": { "options": ["A", "B"] }, "answer_data": { "answer_points": [1, 0] },
      "time_limit_seconds": 30, "points_value": 1.0 }
  ]
}
```

A version-2 bundle adds a top-level `"images"` object mapping **local keys** (`"img1"`, `"img2"`,
… in first-use order) to `{filename, content_type, width, height, data_base64}`; question configs
carry those local keys instead of image ids, so course UUIDs never appear in a file.

- **Export** (`GET /api/admin/games/{id}/export`, or the host's `GET /api/game/games/{id}/export`)
  writes questions in `order_index` order but **without** an `order_index` field: the array order
  *is* the order. IDs and `course_id` are also left out. A dangling image reference (no row) is
  written as `null`, and a nulled single key drops its alt key, so the file re-imports.
- **Import** (`POST /api/admin/games/import?course_id=…`, or the host's
  `POST /api/game/games/import?course_id=…`), in order:
  1. **The course is checked before the file is even read**, in the app's usual
     `{"error", "message"}` shape:
     - admin route: an unknown `course_id` → 404;
     - host route: `assert_host_can_use_course`, so an unknown course → 404 for an admin and 403 for
       a USER, and a course the user isn't HOST of → 403.
  2. Every bundle problem is a 422 `HTTPException`, so the body is `{"detail": "..."}`: invalid
     JSON, a top-level value that isn't an object (a 500 before T8), a wrong `format`, or a
     `version` other than 1 or 2 (`version in (1, 2)`, so `true` and `1.0` still pass as 1).
     `game` and `questions` that aren't an object/list, or a question that isn't an object, are
     also 422.
  3. The course comes **from the query string**; any `course_id` in the file is ignored. That is
     what keeps the version-1 files in `sample_games/` importable.
  4. The game metadata is validated through `GameCreate` (failure: 422 `{"detail"}`).
  5. **Version 1:** any image key (or alt key) in a config → 422 "image references need a version
     2 bundle". **Version 2:** a defensive walk checks every image reference **before decoding
     anything** (each non-null value must be a key of `images`; wrong types are 422, never a 500);
     unused bundle images are skipped; then the DB connection is released, each used image goes
     through the normal upload pipeline (the bundle's `content_type`/`width`/`height` are ignored
     and recomputed), the course quota is checked for their combined size (413), and fresh ids
     replace the local keys.
  6. **Every question is re-validated through `QuestionCreate`** (failure: 422 `{"detail":
     "Question N invalid: ..."}`), so imported questions get the same structural guarantees as
     hand-made ones. An `order_index` in the file is accepted, then **overwritten** by the
     question's position in the array.
  7. Only then are the images, the game and the questions written, in one transaction, so any
     failure leaves nothing behind. Importing the same bundle twice creates two independent copies
     of its images.

## Adding a question type (T7): what changes here

1. Add the type name to the `type` regex in **both** `QuestionCreate` and `QuestionUpdate`. (The
   shared `import_game_bundle` validates questions through `QuestionCreate`, so the regex here
   covers import too.)
2. Add a `validate_structure` branch for its `config` / `answer_data` shape, and decide what is
   required under `ACCURACY` versus `COMPLETENESS`.
3. Register it in `image_refs.py`: add it to `CONFIG_KEYS_BY_TYPE`, and to the `allowed_types` of
   every image key it may use (including `prompt_image_id` if it may have a prompt image). If it
   has its own image key, add an `ImageKeySpec` there; nothing else needs to learn the key.
4. Check that a game using it survives an export → import round trip (exports are version 2).
   T6 requires that unmodified version-1 files keep importing.

**Constraints learned from the existing types.** The actual `config` and answer shapes are
decisions for the T7/T8 design docs; this list just records what the current code teaches:
- **Reject booleans (and NaN) explicitly in number checks.** `bool` passes
  `isinstance(x, (int, float))`, which is how gotchas 3 and 4 below happen.
- **Define `is_correct` explicitly for the type.** Each scoring branch decides it differently:
  multiple_choice and true_false use `points == points_value`, fill_in_the_blank uses
  `>= points_value`, and multi_select uses `>= points_value` and `points_value > 0`.
- **Keep image references out of `prompt`.** Bleach strips them (gotcha 6); use the image keys.
- **A helper that touches stored or client data must never raise.** `math.isfinite(10**400)`
  raises `OverflowError`, so `numeric_estimate.is_number` compares (`abs(x) <= 1e12`) and never
  converts; an exception while building results would leave the host stuck in the question
  phase. A new type's reveal, bin and label helpers should return `None` or a null field instead.
- **A type with a public `config` should reject keys it does not define** (opt in through
  `CONFIG_KEYS_BY_TYPE`, as `image_labeling` and `numeric_estimate` do), so a secret put in
  `config` is a 422 and never reaches players.
- **Updates are now validated like creates** (gotcha 1 is fixed), so the new type's
  `validate_structure` branch also guards every `PUT`.

Outside this folder, the following must also learn the new type:
- scoring (`game_service.calculate_score`);
- the answer-reveal and summary functions;
- the gateway's answer handling;
- all three frontends.

See `../services/CLAUDE.md` and `../websocket/CLAUDE.md`.

## AI authoring reuses `QuestionCreate`

`services/ai_authoring/pipeline.py` validates every model-generated question with
`QuestionCreate(**question)`, the same call `import_game_bundle` makes, so a generated question
that passes there also imports. Nothing in this directory changed for that feature. The Gemini
response schema (`RawQuestion`/`RawDraft`) lives with the feature in
`services/ai_authoring/schemas.py`, not here, because it is a flat model-facing shape, not an API
or storage shape.

## How it fits in

- **Parent:** `backend/app/`.
- **Used by:** `../routers/`, for every request and response (see `../routers/CLAUDE.md`).
  Outside the routers, `ScoreResult` is used by `../services/game_service.py` and
  `RosterUploadResult` by `../services/roster_service.py`.
- **Mirrors:** `../models/` (see `../models/CLAUDE.md`). The `*Response` models are read from ORM
  rows. The length limits here are *meant* to match the column sizes, but don't always (see
  Gotchas).
- **Frontend counterpart:** `frontend/host/src/types/game.ts` and
  `frontend/player/src/types/game.ts` (admin has no types directory), plus the admin question-editor
  forms, build or mirror these bodies. Changing a schema means changing them too.

## Gotchas

Each one says how it was verified: **run** means it was confirmed by running the validator, and
**read** means it was confirmed from the code.

1. **Fixed in T8: `QuestionUpdate` used to skip the structure checks.** `QuestionUpdate` itself
   still has none, but `game_service.update_question` now validates the merged question through
   `QuestionCreate` (see "Updates validate like creates"). *(run: a structure-breaking `PUT` and a
   type change without a matching answer key are now 422.)* Before the fix, a `PUT` could leave a
   question that crashed scoring (`multiple_choice` → `true_false` raised `AttributeError`) or
   over-scored (`answerPoints` shorter than `acceptedAnswers`). Rows saved before the fix may still
   be in such a shape; they now fail every update until it is corrected.
2. **Fixed in T8: option items weren't type-checked.** Every `multiple_choice`/`multi_select`
   option must now be a non-blank string *(run)*. Option images live in the parallel
   `option_image_ids` list, so `options` stays a list of strings for every consumer.
3. **JSON `true`/`false` pass the number checks.** *(run: `answer_points: [true, false]` and
   `editDistance: true` are both accepted.)* Python's `bool` is a subclass of `int`, so the
   `isinstance` checks let booleans through.
   - Scoring then reads `editDistance: true` as `int(True)` = 1, which quietly allows a
     one-letter typo.
   - `answer_points: [true, false]` awards 1 and 0 points.
4. **`true_false` point values are never checked**, only the two keys. *(run:
   `{"true": "lots", "false": null}` is accepted.)* The question saves fine but **fails when a
   player answers**: the value reaches `ScoreResult(points_awarded=...)`, which rejects
   non-numbers.
5. **Answer-key names mix two spelling styles.** *(read)*
   - snake_case `answer_points` for multiple_choice, true_false and multi_select;
   - camelCase `acceptedAnswers`, `answerPoints` and `editDistance` for fill_in_the_blank.

   Copy the exact spelling for each type.
6. **Prompts are length-checked first, then cleaned.** *(read)* The 2000-character limit
   applies to the raw text. `bleach` then strips every tag except `b`/`i`/`br`/`u` without any
   error, so an `<img>` just disappears. That is why T8 prompt images use the separate
   `prompt_image_id` key. A prompt made *only* of stripped tags (such as `<img src=x>`) passes the
   length check and is saved as an **empty prompt**, and an escaped `<` can push a stored prompt
   past 2000 characters; `update_question` therefore never re-validates a stored prompt the
   request didn't send.
7. **Schema limits don't all match the DB columns.** *(read)*
   - `RosterEntryPatch` and `RosterRowIn` allow a `netid` of up to 100 characters, but
     `course_rosters.netid` is `String(50)`. A netid of 51–100 characters passes validation and
     then fails at the database.
   - `RosterEntryPatch.email` is an `EmailStr`, but `RosterRowIn.email` is a plain `str`, so
     imported rows skip the email-format check.
8. **`QuestionPublic` is dead code.** *(read; grep finds no importer)* Don't add fields to it
   expecting players to see them. The question payload players actually receive is built in
   `../websocket/gateway.py`.
9. **`QuestionResponse` exposes the answer key.** *(read)* Any future host- or player-facing
   endpoint that returns questions must use a different response model.
