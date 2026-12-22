# backend/app/routers/

## Purpose

FastAPI HTTP route handlers. Every endpoint the REST API exposes lives here, grouped by
audience: anonymous/any-authenticated (`auth.py`), platform admin only (`admin.py`), and
authenticated non-guest users acting as a host or reconnecting player (`game.py`). Real-time
gameplay (join/answer/advance) is **not** here — that's Socket.io, in `../websocket/gateway.py`.
All six routers mount under the `/api` prefix in `../main.py`.

## Contents

- **`auth.py`** (`/api/auth`) — login (local username/password, plus a dev-only `netid` shortcut
  gated by `settings.is_development`), the OAuth2/Shibboleth callback (`GET /oauth2-callback`,
  trusts `X-Auth-Request-User`/`X-Auth-Request-Email` headers set by an upstream proxy — not
  itself protected by this app), `POST /exchange-temp` (swaps a 15-min temp token for a real
  access+refresh pair), `POST /guest` (creates a guest account, but only if the target room is
  still `LOBBY`/`IN_PROGRESS` in Redis), `POST /refresh` / `POST /logout` (refresh-cookie based;
  there is no server-side token revocation — logout just clears the cookie). Login/exchange/guest
  are rate-limited via `slowapi` (`../common/rate_limit.py`).
- **`admin.py`** (`/api/admin`, 722 lines, still the largest router) — every route depends on
  `require_admin`. Full CRUD for
  courses, roster (both raw Canvas CSV upload and a pre-mapped-rows path for the frontend's
  column-mapping wizard), games, questions (including reorder and JSON export/import), local user
  accounts, course access grants, guest↔real-account merging, and a cross-host view of all sessions
  (list/export-CSV/HTML-report). **Since T4's MR2 it is a thin HTTP layer**: its game, question,
  roster-list/patch and import/export handlers all delegate to the shared `game_service` functions
  that `game.py` also calls, so the only difference between the two routers for those operations is
  the auth gate. The manual `SessionScore`-before-parent deletes (needed because
  `game_sessions.game_id`/`session_scores.user_id` are `NOT NULL`, so SQLAlchemy's default SET-NULL
  cascade would fail) now live in `game_service.delete_game`/`delete_user` rather than here.
- **`game.py`** (`/api/game`, 681 lines — nearly doubled by T4) — host-capability and room-lifecycle
  endpoints, gated by `require_user` (blocks GUEST, allows any USER/ADMIN), with course/game-level
  scoping done per-handler by `game_service.assert_host_can_use_course`/`assert_host_can_use_game`.
  Three groups:
  - **Discovery and rooms (pre-T4):** `my-courses`, `my-games`, `my-active-sessions`,
    `POST /rooms`, `GET /rooms/{code}` and the one fully public endpoint,
    `GET /rooms/{code}/ping` (lets an unauthenticated guest check a room is joinable before
    signing up).
  - **Host-scoped management (T4 MR2/MR3):** game CRUD (`POST /games`,
    `GET/PUT/DELETE /games/{id}`), question CRUD (`GET/POST /games/{id}/questions`,
    `PUT/DELETE .../questions/{qid}`, `POST .../questions/reorder`), JSON
    `GET /games/{id}/export` and `POST /games/import?course_id=` (multipart, course from the
    query string), roster (`GET /courses/{id}/roster`, `POST /courses/{id}/roster/import`,
    `PATCH /courses/{id}/roster/{entry_id}`), and `GET /courses/{id}/games` (one course's games —
    the Host app's course-first pages list from here, because `my-games` has no `course_id` in its
    response to filter on).
  - **Own-session actions:** `GET /my-sessions` (all statuses, unlike `my-active-sessions`),
    `GET /sessions/{id}/report` (standalone HTML), plus the **host-facing mirrors** of admin's
    guest-merge and CSV-export endpoints and `DELETE /sessions/{id}`, all scoped to the calling
    host's own sessions (`session.host_user_id != user.id` checked ad hoc in each handler, not as a
    shared dependency — see Gotchas).
- **Course image library (T8), in `game.py`:** `GET/POST /courses/{id}/images` (list, upload as
  multipart `file`) and `PUT/DELETE /courses/{id}/images/{image_id}` (replace keeping the id;
  delete). Each runs `require_user` + `assert_host_can_use_course`, then calls
  `image_service`; an image from another course is a 404, not a 403. `import_game` in **both**
  routers is now just the access check plus `game_service.import_game_bundle`.
- **`images.py`** (`/api/images/{image_id}`, **no auth**, T8) — serves image bytes to `<img>`
  tags, which can't send the Bearer token; the unguessable UUIDv4 is the capability. Never uses
  `get_db`: it reads `image_service`'s caches and answers `If-None-Match` with a 304 (exact, weak
  `W/`, lists and `*`). Headers: `ETag`, `Cache-Control: no-cache`, `nosniff`. A non-UUID id is a
  404 with no DB work.
- **`health.py`** (`/api/health`, no auth) — pings MySQL (`SELECT 1`) and Redis (`PING`), reports
  `activeRooms`/`activePlayers`.

- **`ai_authoring.py`** (`/api/authoring`, added by the AI quiz authoring feature,
  `docs/plans/ai-quiz-authoring.md`) — `GET /config`, `POST /generate` (multipart: `course_id`,
  `options` JSON, and exactly one of `text` / `file` / `source_id`) and `POST /regenerate` (JSON).
  Auth is `require_user` (guests 403) plus `game_service.assert_host_can_use_course` (a USER needs
  HOST on the course; ADMIN may use any course) **before** the upload is read. It never creates a
  Game: the user reviews a draft in the UI and saves through the *existing* import endpoints
  (`/api/game/games/import`, `/api/admin/games/import`). All logic lives in
  `../services/ai_authoring/`; this file only parses forms, enforces the byte cap (bounded read) and
  maps nothing else. `AI_AUTHORING_ENABLED=false` makes `generate`/`regenerate` 404.

## How it fits in

Routers are the thin HTTP layer: they do request validation (via Pydantic schemas in
`../schemas/`), an auth/role check (via `../common/dependencies.py`), then delegate real logic to
`../services/`. Nothing in this directory talks to Redis or does scoring math directly except
`game.py`'s room/session endpoints, which call straight into `game_service`/`state_service`.

## Gotchas

- **`game.py`'s guest-merge duplicates `admin.py`'s, with different behavior.** Admin's
  `merge_guest` *promotes* the guest in-place (sets `netid`+`role="USER"`) if no real account
  exists yet for the target netid; `game.py`'s `merge_guest_for_session` only re-attributes scores
  and 404s if no real account exists — a host cannot complete a merge for a student who's never
  logged in via OAuth2, only an admin can. Easy to miss if you're only reading one of the two.
- **Ownership checks are copy-pasted, not shared — there are now five copies.**
  `session.host_user_id != user.id` (with an ADMIN bypass) appears independently in `game.py`'s
  `delete_session`, `list_session_guests`, `merge_guest_for_session`, `export_session_scores` and
  (added in T4 MR2) `session_report`. The earlier version of this note predicted a fifth copy would
  appear; it did. A `game_service.assert_session_owner()` helper is still the obvious fix, and is
  **not** the same check as `assert_host_can_use_course`/`assert_host_can_use_game` — those ask
  "are you a HOST of this course?", this one asks "did *you* open this room?". Don't collapse them.
- **Two different scoping styles live side by side in `game.py`.** The management endpoints
  (games/questions/roster) scope by **course access** via the `assert_host_can_use_*` helpers, which
  ADMIN bypasses. The session endpoints scope by **session ownership** (the copy-pasted check
  above). A course HOST can therefore edit any game in their course but cannot download a report
  for a session a *co-host* ran. That asymmetry is deliberate, not an oversight.
- **Updates are validated like creates (since T8).** `QuestionUpdate` itself still has no
  structural validator, but `game_service.update_question` validates the merged question through
  `QuestionCreate` and returns the standard 422 (see `../schemas/CLAUDE.md`). Before T8 a `PUT`
  could leave a question in a structurally invalid state.
- **`Game.course_id` exists now (T4, migration 004) — `GameCreate` requires it, `GameUpdate`
  deliberately does not accept it** (immutable by omission, not a rejected-if-changed check —
  there is no field a `PUT` could send to change it). **Both** `admin.py`'s and `game.py`'s
  `import_game` take `course_id` as a **query parameter**, not a field in the imported JSON, so
  unmodified version-1 `sample_games/*.json` files stay importable. `create_room`
  (`game_service.py`) now additionally checks `game.course_id == the room's course_id`, on top of
  the existing course-HOST-access check. See `../services/CLAUDE.md` for the backfill migration and
  the retired `UserGameAccess` table.
- **Editing or deleting a game — or any of its questions — 409s while that game has a
  LOBBY/IN_PROGRESS session**, via `game_service.assert_game_not_live`. This applies to **every**
  caller including ADMIN: it is deliberately *not* part of the `assert_host_can_use_*` ADMIN-bypass
  pattern, because course access now means every co-host of a course can reach every game in it.
  Adding a *new* question is not blocked — only edit/delete/reorder of existing ones.
- Both routers' `import_game` go through `game_service.import_game_bundle`, which re-validates
  every question through the same `QuestionCreate` model_validator as manual creation — so an
  imported game gets the same structural guarantees as one built through the UI.
- **`/api/images/{id}` is public on purpose.** Don't add an auth dependency to it: `<img>`
  requests carry no Bearer token. Anyone holding an image URL can load it (accepted in
  `docs/plans/image-support.md` §14); listing and management stay course-HOST only.
