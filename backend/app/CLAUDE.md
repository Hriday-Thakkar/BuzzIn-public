# backend/app/

## Purpose

The whole Buzzer backend as one Python package. It serves the **REST API** (`/api/*`, FastAPI)
and the **realtime server** (`/socket.io/*`, python-socketio) from a single ASGI app. MySQL holds
the durable record (accounts, courses, games, played sessions, scores); Redis holds the live
game (current phase, timer, connected players, running totals).

This file is a map. Each subdirectory has its own `CLAUDE.md` with the details. Open the child
doc for whatever you are about to change, and use this file to decide which one that is.

## Contents

**Subdirectories** (each has a `CLAUDE.md`):

- **`routers/`**: the thin HTTP layer, mounted under `/api`. `auth.py` (login, OAuth callback,
  guest join, refresh), `admin.py` (platform-admin CRUD), `game.py` (host-facing rooms, game and
  question management, roster, own-session downloads since T4; a course's image library since
  T8), `images.py` (serving `GET /api/images/{id}`, T8) and `health.py`. Routers validate, check
  auth, then call `services/`.
- **`services/`**: the business logic both routers and the gateway call. `game_service.py`
  (access rules, shared game/question CRUD, room lifecycle, `authorise_player`, scoring with
  `calculate_score`/`record_answer`, summaries), `state_service.py` (every Redis key and helper),
  `auth_service.py` (passwords, JWTs), `report_service.py` (HTML session report),
  `export_service.py` (CSV), `roster_service.py` (CSV roster import), `image_service.py` (T8: the
  upload pipeline, per-course quota, which questions reference an image, and serving caches) and
  `bootstrap.py` (first admin).
- **`websocket/`**: all realtime traffic. `gateway.py` runs the host-driven phase machine
  (lobby → question → results → … → game over), the question and host-abandon timers, and answer
  submission; `middleware.py` authenticates the socket; `events.py` names the events.
- **`models/`**: the SQLAlchemy ORM tables (`User`, `Course`, `CourseRoster`,
  `UserCourseAccess`, `Game`, `Question`, `GameSession`, `SessionScore`, and since T8 `Image`, a
  course's uploaded images) and the foreign-key and delete-order rules.
- **`schemas/`**: Pydantic request and response bodies. `QuestionCreate` is the **only** place a
  question's `type`/`config`/`answer_data` structure is enforced; updates are checked by running
  the merged question through it (since T8). Helpers it calls: `image_refs.py` (where a config may
  reference images, T8), `image_labeling.py` (that type's validation, scoring and reveal, T7) and
  `numeric_estimate.py` (the same for the party type, T7).
- **`common/`**: shared HTTP plumbing: auth dependencies (`require_user`, `require_admin`), the
  `BuzzerError` family and its JSON handlers, structlog setup, the slowapi rate limiter.

**Top-level files** (no child doc covers these):

- **`main.py`**: builds the app at import time: `configure_logging()`, the limiter and slowapi
  middleware, CORS (`settings.cors_origins_list`), `register_exception_handlers`, then the five
  routers under `/api`. The Swagger UI is at `/api/docs` in development only. The `lifespan` hook
  opens Redis and runs `bootstrap_admin()`. The served object is **`asgi_app`**: FastAPI wrapped
  inside `socketio.ASGIApp`, so `/socket.io/*` goes to the gateway's `sio` and everything else to
  FastAPI. The comment explains why this isn't a Starlette `Mount`: Mount strips the path prefix
  and breaks Socket.io's path matching.
- **`config.py`**: `Settings` (pydantic-settings, read from the environment and `.env`):
  `APP_ENV`, `DATABASE_URL`, `REDIS_URL`, the JWT key pair, `CORS_ORIGINS`, `MAX_ROOMS`,
  `FRONTEND_URL`, the bootstrap admin credentials and `STRESS_TEST_KEY`. Code branches on its
  `is_development` and `is_stress_test_mode` properties.
- **`database.py`**: the async engine (asyncmy), `AsyncSessionLocal` (`expire_on_commit=False`),
  the declarative `Base`, and `get_db`, the per-request session dependency, which **commits after
  the response has been sent** and rolls back on an exception (see Gotchas).
- **`redis_client.py`**: one lazily created, process-wide `redis.asyncio` client (`get_redis`,
  `close_redis`). `state_service` functions take this client as their first argument; callers
  fetch it with `get_redis()`.
- **`migrations/`**: Alembic. `env.py` imports every model and reads the URL from the
  `DATABASE_URL` environment variable. `versions/` is a hand-numbered linear chain, `001` to `005`
  (`004_course_scoped_games` added `games.course_id` for T4; `005_images` added the `images` table
  for T8). See `models/CLAUDE.md` for how to add one.
- **`__init__.py`**: empty.

## AI quiz authoring (extra credit)

`routers/ai_authoring.py` + `services/ai_authoring/` generate a DRAFT quiz from pasted text or an
uploaded .pdf/.pptx/.docx/.md/.txt with Gemini on Vertex AI (or a free deterministic `mock` provider). New
settings live in `config.py` (`LLM_PROVIDER`, `GOOGLE_CLOUD_PROJECT`, `AI_*`); `main.py` registers
the router and logs the provider selection at startup. Drafts are never stored server-side and no
table or migration was added. See `docs/plans/ai-quiz-authoring.md`.

## How it fits in

- **Parent:** `backend/` (the Docker image, `requirements.txt` and `alembic.ini`). The process is
  `uvicorn app.main:asgi_app`, started by `docker-compose.yml`.
- **Clients:** the three React apps in `frontend/` call `/api/*` through their `src/lib/api.ts`
  with a Bearer token, and open one Socket.io connection each during a game. In the nginx stack
  everything shares one origin (`localhost:8080`).
- **Datastores:** MySQL through `database.py`, Redis through `redis_client.py`.
- **Tests:** `tests/integration/` at the repo root runs against the live Docker stack.

### Two request paths

1. **HTTP:** `common/dependencies.py` resolves the caller from the Bearer token (401/403 on the
   platform role) → FastAPI validates the body against `schemas/` (422) → the router calls a
   service, which runs the course-level check (`assert_host_can_use_course`/`_game`) → `get_db`
   commits. Errors become JSON through `common/exceptions.py`.
2. **Socket.io:** `connect` runs `websocket/middleware.authenticate_socket` (a copy of the HTTP
   check) → `join_room` runs `game_service.authorise_player` → each handler opens its own DB
   session through the gateway's `_db()` (built on `AsyncSessionLocal`, not `get_db`) and calls
   services. Errors go back as an `error` event to that socket only.

### Walkthrough: one game round

1. **Setup (HTTP).** A host creates a game in one of their courses (`POST /api/game/games`, then
   questions), then opens a room (`POST /api/game/rooms`). `game_service.create_room` inserts a
   `GameSession` (`LOBBY`) and writes `room:{code}` to Redis.
2. **Join (socket).** The host's and players' apps connect and send `join_room`. Players are
   checked by `authorise_player` and added to `session:{id}:players` in Redis.
3. **Question.** The host sends `host_advance`. The gateway marks the game `IN_PROGRESS` (MySQL
   and Redis), writes `session:{id}:question` with `started_at`, broadcasts `new_question` (the
   question **without** `answer_data`) and starts the timer task.
4. **Answer.** A player sends `submit_answer`. The gateway checks the phase, lock and "already
   answered" set, then `game_service.record_answer` scores it with `calculate_score`, inserts one
   `SessionScore` row, and updates the Redis score, answered set and answer distribution. The
   gateway commits, then the player gets `answer_received` and the host `answer_status`.
   (`image_labeling`, T7, also syncs a draft board with `update_placements`; boards never
   submitted are scored when the question moves to results. See `websocket/CLAUDE.md`.)
5. **Results.** The timer locks the question (or everyone has answered); the host advances.
   The gateway builds the answer reveal, the distribution and the leaderboard and sends a host
   `question_results` plus one personal `question_results` per player.
6. **End.** After the last question, `complete_game` marks the session `COMPLETED` and each side
   gets `game_over`. Reports and CSVs (`report_service`, `export_service`) are later built from
   the MySQL `SessionScore` rows only.

### Where state lives

| Process memory (`websocket/gateway.py`) | Redis (`services/state_service.py`) | MySQL (`models/`) |
|---|---|---|
| socket → user/role/room map, timer and abandon tasks | room state and phase, current question, players and scores, answered sets, answer distributions | users, courses, rosters, access grants, games, questions, sessions, one score row per answer |
| lost on restart, not shared between processes | `room:{code}` expires after 90 min; `image_labeling` drafts after 2 h; other `session:*` keys have no TTL (deleting a game wipes its sessions' keys) | permanent; uploaded image bytes are stored in MySQL too (`Image`) |

## Gotchas

These cut across directories. Each child doc has its own, more detailed list.

- **Migrations don't run on startup.** Run `alembic upgrade head` yourself (see the README). On a
  fresh database the backend keeps running and `bootstrap_admin` retries every few seconds until
  the schema exists, so a missing migration shows up as retry warnings in the logs, not a crash.
- **HTTP and socket handlers commit at different moments.**
  - **HTTP:** `get_db` commits *after the response has been sent*, so a client acting on the
    response can get there before the row exists. That's why `create_game` and `create_room`
    commit explicitly before returning (`services/CLAUDE.md`).
  - **Sockets:** handlers commit when their `_db()` block exits, but `game_service.start_game` and
    `complete_game` commit immediately, and `on_submit_answer` commits *before* it emits anything
    (`tests/integration/test_commit_timing.py` guards this).
  - Redis is still updated *before* the commit, so a failed commit leaves Redis and MySQL
    disagreeing (`websocket/CLAUDE.md`, gotcha 5).
- **Authentication exists twice.** `common/dependencies.py` (HTTP) and
  `websocket/middleware.py` (sockets) each decode and check the token. Change both together.
- **Platform role vs course role.** `common/` checks only `ADMIN`/`USER`/`GUEST`. Being a course
  `HOST` is checked in `services/game_service.py`. Session-scoped endpoints in `routers/game.py`
  use a third check: "did you open this room".
- **Clients see four error-body shapes:** `{error, message}` from `BuzzerError`, `{error, detail}`
  from validation (422), FastAPI's `{detail}`, and slowapi's 429. Sockets send `error {message}`
  instead (`common/CLAUDE.md`).
- **A new question type touches four backend modules, not one.** `schemas/admin.py` (validation),
  `services/game_service.py` (`calculate_score`, the answer-distribution key in `record_answer`,
  two summary functions), `websocket/gateway.py` (`_question_payload`, `_answer_reveal`, the answer
  shape check) and `services/report_service.py` (its own `_answer_reveal`). The answer reveal is
  built in **four copies** (the gateway, both `game_service` summaries and `report_service`); all
  four handle every current type, so keep them in step. `image_labeling` and `numeric_estimate`
  (both T7) show a cleaner pattern: their rules live in one module each,
  `schemas/image_labeling.py` and `schemas/numeric_estimate.py`, which the four sites call.
- **Fixed in T8: updates are validated like creates.** `QuestionUpdate` itself still has only the
  field checks, but `game_service.update_question` validates the merged question through
  `QuestionCreate`. Rows saved before the fix may still be malformed, and then every later edit
  fails until they are corrected (`schemas/CLAUDE.md`, gotcha 1).
- **Nothing in the database stops a duplicate score.** There is no unique constraint on
  (session, user, question); only the gateway's Redis "already answered" check prevents a second
  `SessionScore`, and that check races (`websocket/CLAUDE.md`, gotcha 1).
- **"Only `state_service` talks to Redis" is nearly true.** `routers/health.py` pings it and the
  gateway's connection rate limiter writes `ws_rate:{ip}` keys directly.
- **Rate limits are off in development** (both slowapi and the socket limiter), and
  `docker-compose.yml` runs the backend with `APP_ENV=development`, so no integration test can
  trigger one.
- **Several things assume a single backend process:** the gateway's timers and socket map, and
  the per-process JWT keys generated when `JWT_PRIVATE_KEY`/`JWT_PUBLIC_KEY` are unset
  (`services/CLAUDE.md`).
