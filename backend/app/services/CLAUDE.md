# backend/app/services/

## Purpose

Business logic, separated from the HTTP/WebSocket layer that calls into it. This is where scoring,
access-control rules, room lifecycle, and data export actually happen — routers and the
Socket.io gateway are both thin wrappers around these functions.

## Contents

- **`auth_service.py`** (228 lines) — password hashing (bcrypt via `passlib`), RS256 JWT
  creation/verification for three token types (`access` 2h, `refresh` 7d, `temp` 15min), and user
  lookup/creation helpers: `get_or_create_user_by_netid` (idempotent OAuth2 upsert),
  `create_guest_user` (keyed on email; reactivates an existing GUEST on rejoin, raises `ValueError`
  if the email belongs to a non-guest account), `authenticate_local` (username/password, ADMIN and
  local USER accounts only). Falls back to **ephemeral in-memory RSA keys** if
  `JWT_PRIVATE_KEY`/`JWT_PUBLIC_KEY` aren't set — fine for a single dev process, but a real problem
  for anything multi-worker (see Gotchas).
- **`bootstrap.py`** (73 lines) — `bootstrap_admin()`, run once at FastAPI startup. Creates the
  initial ADMIN user from `ADMIN_USERNAME`/`ADMIN_PASSWORD` if none exists. Retries every 5s on
  `ProgrammingError`/`OperationalError` instead of crashing, specifically because a fresh DB has
  no schema yet until migrations run.
- **`export_service.py`** (186 lines) — two CSV builders, both pure-MySQL reads (no Redis, so they
  work on old completed sessions): `build_session_csv` (raw `Player, Q1..Qn, Total`) and
  `build_canvas_csv` (Canvas gradebook import format — `SIS Login ID` matching, optional
  roster-only filtering, optional per-question columns).
- **`game_service.py`** (1086 lines, the core module) — five things live here:
  - **Access control:** `assert_host_can_use_course`/`assert_host_can_use_game` (ADMIN bypasses
    both). **Since T4 (migration 004), `assert_host_can_use_game` no longer checks a per-game
    grant** — `UserGameAccess` was dropped; it now checks the user has course-HOST access to the
    game's own `course_id`. Plus `assert_game_not_live`, the T4 MR2 concurrency guard that raises
    `ConflictError` (409) if the game has a LOBBY/IN_PROGRESS session — **applied to every caller
    including ADMIN**, unlike the two helpers above.
  - **Shared content CRUD (T4 MR2/MR3).** **Both `../routers/admin.py` and `../routers/game.py`
    call these same functions** — the routers differ only in their auth gate, so there is one
    implementation, not an admin copy and a host copy. (`list_games_for_course` is the one
    exception: host-only, added for the Host app's course-first pages.) They split into two groups,
    and the split is load-bearing:

    | Self-checking — safe to call directly | Caller **must** check access first |
    |---|---|
    | `create_game` (course) | `export_game_bundle` |
    | `update_game`, `delete_game` (game + not-live; `delete_game` also takes the Redis client and wipes every session's Redis room state) | `import_game_bundle`, `create_game_with_questions` (import) |
    | `create_question` (game) | `list_games_for_course` |
    | `update_question`, `delete_question`, `reorder_questions` (game + not-live) | `list_roster`, `patch_roster_entry` |

    The right-hand column exists because those callers need the access check to happen at a
    different moment: both import paths must reject an unknown/forbidden `course_id` **before**
    reading the uploaded file (see the ordering note in `../schemas/CLAUDE.md`), and the list/patch
    helpers are plain queries whose routers already ran `assert_host_can_use_course`. **Calling any
    right-hand function without an access check first is a data leak** — there is nothing inside
    them that will stop you.
  - **`image_labeling` (T7).** On create, update (only when the spots or the image change) and
    import, spots must be at least 0.04 image-widths apart, aspect-corrected
    (`image_service.get_dimensions`); `config.labels` is re-shuffled with `SystemRandom` on every
    save, because `config` is broadcast to players; `export_game_bundle` refuses (409) a labeling
    question whose canvas image is gone. `calculate_score` gives `points_value × right / spots`
    (exactly `points_value` for a full board) and `record_answer` counts one `"spot:label"`
    distribution key per placement.
  - **`numeric_estimate` (T7).** `calculate_score` calls `numeric_estimate.score_estimate`: full
    points inside `full_tolerance` (`is_correct`), `points_value × partial_fraction` rounded
    half-up to 0.01 inside `partial_tolerance`, else 0, all in Decimal and inclusive at the edges;
    a half-present partial pair means "no partial band", never an error. `record_answer` counts
    one distribution key per answer, the histogram bin index (`distribution_keys`).
    `session_scores.points_awarded` is a single-precision MySQL `FLOAT`, so a stored `2.1` reads
    back as about `2.0999999`; scoring itself is exact. The host summary adds `binEdges`,
    `minText`, `maxText`, and the player summary `playerAnswerText`, for this type only.
  - **Question validation and bundles (T8).** `create_question` checks every image id in the
    config is an image in the game's course (`image_service.assert_images_usable`).
    `update_question` validates the merged question through `QuestionCreate` (eight stored
    fields plus the patch, a placeholder for an unsent stored prompt) and checks only image ids the
    update adds; see `../schemas/CLAUDE.md`. `export_game_bundle` writes **version 2** (images
    embedded under local keys), and `import_game_bundle` is the one import path for both routers
    (v1 and v2, defensive walk, nothing written until everything validates).
  - **Prompt sanitization:** `_sanitize_prompt` (bleach, allowing only `b`/`i`/`br`/`u`) is the
    single choke point every `Question.prompt` write passes through. `report_service.py` embeds
    prompts as raw HTML on exactly that assumption — see Gotchas.
  - **Session lifecycle:** room-code generation, `create_room`/`start_game`/`complete_game`/
    `abandon_game`. `create_room` **commits explicitly before returning** (like `create_game`),
    because `get_db` commits only after the response is sent and a client that reads or joins the
    room straight away would otherwise 404. `create_room` additionally requires `game.course_id == the room's course_id`
    directly (a game belonging to one course doesn't by itself prove it's the *right* course for
    this specific room). Plus player authorization at join time (`authorise_player` — GUEST/ADMIN
    always allowed; OAuth2 users need an **active** `CourseRoster` row; local accounts need explicit
    `UserCourseAccess`).
  - **Scoring:** `calculate_score` (dispatches per `question.type`, ACCURACY vs COMPLETENESS) and
    `record_answer` (scores, writes `SessionScore` to MySQL immediately, updates the Redis running
    score and answer-distribution counters). Also builds the leaderboard and both game-over summary
    shapes (`get_player_question_summary` for one player, `get_host_question_summary` aggregate).
- **`image_service.py`** (T8; `docs/plans/image-support.md`) — the course image library.
  - **Upload pipeline:** `validate_and_normalize(raw, filename)`, pure and CPU-bound: raw ≤ 10 MB,
    HEIC sniff, PNG/JPEG/WebP/GIF only, ≤ 50 MP, no animated non-GIF, EXIF orientation applied,
    one mode rule, downscale to 1600 px, re-encode with **all** metadata (GPS, ICC) stripped,
    stored ≤ 2 MB. Every failure is a 413/415 carrying a `reason`, never a 500 (a logged
    catch-all included). Callers wrap it as `normalize_upload`: under `PILLOW_SLOTS`
    (a semaphore of 2) in the threadpool, **after `await db.commit()`** so no pooled connection
    waits on Pillow.
  - **Quota:** the pure `check_course_quota` (200 MB per course) and `course_usage`.
  - **References:** `image_refs_in_config`/`image_ids_in_config` (driven by
    `../schemas/image_refs.py`), `assert_images_usable` (422), `find_references` and
    `reference_counts` (one scan of the course's question configs).
  - **Management:** `list_images`, `upload_image`, `replace_image` (same id; refused while a
    referencing game has an open session, or on an aspect change for `locks_dimensions` keys;
    re-checked after the Pillow wait), `delete_image` (refused while referenced). Replace and
    delete commit explicitly, **then** `evict`.
  - **Serving cache:** `get_image_meta` (10 s) and `get_image_bytes` (64 MB LRU keyed by
    `(id, sha256)`), each a **single-flight** lookup on its own short `AsyncSessionLocal` session,
    never `get_db`: 100 concurrent requests for one image cost one query, a cached one none.
  - **Report images:** `report_data_uri(raw)`, pure and CPU-bound like the upload pipeline: a
    GIF's first frame, the same mode rule, at most 800 px, WebP quality 80, as a `data:` URI.
- **`report_service.py`** — builds a **standalone, self-contained HTML** file
  summarizing a completed session: per-question bar charts or word clouds, a score-distribution
  histogram. **Images (T8 MR B):** it loads every image the questions reference (prompt, options,
  canvas) with its bytes in one query, **commits to release the connection**, then converts each
  once with `report_data_uri`, one `PILLOW_SLOTS` slot per image (`_embed_images`). Embedding stops
  at `REPORT_IMAGES_MAX_BYTES` (15 MB, logs `report_images_capped`); images past the cap, deleted
  or unreadable show as "[image not included]". The prompt image goes under the prompt (alt
  escaped), option thumbnails before the bar labels (`alt=""`), the canvas image under the
  `image_labeling` overlay. Explicitly aggregate-only, no player names or individual scores (module docstring).
  Has its own local `_levenshtein` implementation, separate from `game_service`'s use of
  `rapidfuzz` — see Gotchas.
- **`roster_service.py`** (285 lines) — `process_roster_csv` (parses a raw Canvas gradebook CSV,
  auto-detects and skips the "Points Possible" metadata row, extracts given name from
  `"Last, First"` format) and `process_roster_rows` (same upsert/deactivate logic for pre-mapped
  `{netid, full_name, email}` dicts, used by the frontend's column-mapping wizard). Both cap at
  1000 rows and **deactivate** (never delete) any existing active entry whose netid wasn't in the
  latest upload.
- **`state_service.py`** — the Redis state layer. **T7 adds `session:{id}:draft:{qid}`**, a hash of
  `user_id` → the player's in-progress `image_labeling` board (2 h TTL refreshed on write, deleted
  by `delete_room_state`), with `set_draft`/`get_draft`/`get_all_drafts`/`delete_draft_field`/
  `delete_drafts`; `mark_answered` now returns whether this call added the user (claim-first), and
  `unmark_answered` undoes a claim. Key namespace documented at the top
  of the file: `room:{code}` (90-min TTL, the only key with one), `session:{id}:players`,
  `session:{id}:player:{user_id}`, `session:{id}:question`, `session:{id}:answered:{qid}`,
  `session:{id}:dist:{qid}`. Every mutation is read-modify-write on a JSON blob (no Redis `INCRBY`
  on the score field, no partial hash updates on room state) — see Gotchas. Also has
  `restore_from_mysql`, a disaster-recovery rebuild-from-MySQL path.

- **`ai_authoring/`** (a package, with its own `CLAUDE.md`) — AI quiz authoring: a provider layer
  (`mock` or Gemini on Vertex AI), text extraction, the grounding/validation pipeline, the hourly
  rate limit and the Redis source cache. It reuses `schemas.admin.QuestionCreate` as its validator
  and never writes to MySQL; saving goes through `game_service.import_game_bundle`.

## How it fits in

Routers (`../routers/`) and the WebSocket gateway (`../websocket/gateway.py`) both call into this
layer rather than touching SQLAlchemy models or Redis directly for anything beyond simple
lookups. `state_service` is the only module that talks to Redis; `game_service` is the only module
that computes scores. If you're adding a new question type (T7), the one function that *must*
grow a new branch is `game_service.calculate_score` — everything else (persistence, Redis updates,
distribution tracking) already works generically off whatever that returns.

## Gotchas

- **Redis writes in `state_service.py` are non-atomic read-modify-write.** `update_player_score`
  and every room-state mutation in the gateway follow `get → mutate in Python → set` — no
  `WATCH`/transaction, no `INCRBY`. In practice this hasn't caused bugs because Socket.io handlers
  for one session tend to run sequentially, but don't assume it's safe under real concurrent
  writers if you touch this.
- **`restore_from_mysql` may be dead code.** It exists and looks complete (rebuilds scores + next
  question from MySQL), but nothing in the gateway actually calls it — reconnection instead
  re-derives everything via `authorise_player` + `add_player` from scratch. Verify before relying
  on it or extending it.
- **Ephemeral JWT keys are a real footgun**, not just a dev convenience: if `JWT_PRIVATE_KEY`/
  `JWT_PUBLIC_KEY` are unset, `auth_service.py` generates a new RSA keypair **per process**. A
  multi-worker deployment (or any process restart) silently invalidates every outstanding token
  from other workers, with no error — just failed auth. Always set real keys outside single-dev-process use.
- **Scoring's `answerReveal`-shape logic is duplicated four times**: `game_service.py` (twice —
  player summary and host summary), `../websocket/gateway.py::_answer_reveal`, and
  `report_service.py::_answer_reveal`. If you add a new question type, you must update all four or
  the reveal will be silently wrong in at least one surface. T7 brought them back in line:
  `image_labeling` uses one shared helper (`schemas/image_labeling.answer_reveal`) at every site
  and `numeric_estimate` does the same (`schemas/numeric_estimate.answer_reveal`, which never
  raises), and the report gained the `multi_select` reveal, answer keys and bar chart it was missing
  (`_extract_answer_keys` now returns a list).
- **`report_service.py` embeds `Question.prompt` as raw HTML, not escaped** — every other
  interpolated field in that file goes through `_esc()`/`html.escape`, but the prompt deliberately
  does not, so authored `<b>`/`<i>` formatting renders. **That is only safe because every write path
  for `Question.prompt` passes through `game_service._sanitize_prompt` (bleach, allowlist
  `b`/`i`/`br`/`u`, no attributes).** Audited during T4 MR2, when the report first became reachable
  by any course host rather than admins only. If you ever add a code path that writes a prompt
  without that helper — a new import format, a seed script using the ORM directly, a migration —
  you have created stored XSS in the report. Keep the choke point.
- **`report_service.py` reimplements Levenshtein distance locally** instead of reusing
  `rapidfuzz` (which `game_service.py` uses for fill-in-the-blank scoring) — a second copy of the
  same algorithm, not obviously kept in sync if the matching rules ever change.
- **`game_service.record_answer` is not idempotent by itself** — calling it twice for the same
  (session, user, question) double-inserts a `SessionScore` and double-adds to the Redis score.
  The "already answered" check lives in the *caller* (`../websocket/gateway.py`'s
  `on_submit_answer`, via `state_service.has_answered`), not in this function.
- **`image_service`'s caches are per process.** With several uvicorn workers a replace evicts
  only its own worker's cache; the others serve the old image for up to 10 s (the metadata
  lifetime). Fine for today's single process; revisit before scaling out.
- **`game_service` and `image_service` import each other** (`from . import ...`, used only at
  call time). Keep it that way: importing a *name* at module level instead (`from .image_service
  import assert_images_usable`) can fail with `ImportError` on a partially initialized module,
  depending on which of the two is imported first.
- **`create_room`'s `MAX_ROOMS` check is an O(n) scan** over every `room:*` Redis key on every room
  creation. Fine at the documented scale (50 rooms), but don't assume it's cheap if that limit
  grows.
