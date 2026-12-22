# Host and Admin UI Restructuring (T4)

## Problem

Buzzer's Admin app currently owns every management capability in the platform: course creation,
roster upload/editing, game creation, question authoring, and session viewing/export/report —
regardless of whether the action is something only a platform administrator should do, or
something a course's instructor (a "Host") should be able to do for their own course without
needing admin access at all.

The Host app, by contrast, is currently almost nothing: it lets an authenticated host pick an
existing course and an existing game from two dropdowns and spin up a live room
(`frontend/host/src/pages/HomePage.tsx`, `POST /game/rooms`). It has no course/roster/game/question
management UI, and no navigation shell (sidebar, multi-section layout) at all — every route is a
bare full-screen page. Concretely, `GamesPage.tsx`, `QuestionEditorPage.tsx` (788 lines, the
largest file in the frontend), and `RosterPage.tsx` (590 lines, a full CSV import wizard) exist
only in `frontend/admin/src/pages/`, gated behind `require_admin` on the backend and a
platform-admin-only route guard on the frontend.

This task gives the Host app the five capabilities it needs (session summary/score downloads,
roster management, game/question management, course-scoped games) and restructures the Admin app
to prioritize genuinely admin-only work (user accounts, course creation, granting course/game
access) while remaining fully capable of everything a host or player can do, just secondary in the
navigation — without bypassing the existing role/permission system.

## Technical Plan

### Data model: games belong to exactly one course

Today, `Game` (in `backend/app/models/game.py`) has no course association at all — only
`GameSession` (a live/completed room) carries both `game_id` and `course_id`, and only at
room-creation time. A host with access to a game and access to a course could today launch that
game under any course they have HOST access to, with no requirement that the two are actually
related.

This changes: `Game` gains a `course_id` column (FK → `courses.id`, `NOT NULL`), set once at
creation and never changed afterward. `create_room` (in `backend/app/services/game_service.py`)
changes its validation from two independent checks (host can use this course; host can use this
game) to: host has `UserCourseAccess(role="HOST")` on the room's course, **and**
`game.course_id == the room's course_id`.

**Reusing a game under a different course (e.g. a new semester) is done via export → import into
the new course** — `course_id` is immutable on a `Game` row by design; this is the intended
workflow, not a missing feature.

**Immutability is enforced by omission, not by a rejected-if-changed check.** `course_id` is
present on `GameCreate` (required) but **absent from `GameUpdate` entirely** — there is no field a
`PUT` could send to change it, so there's no accidental-change vector to guard against and no
service-layer check needed. `GameUpdate` keeps exactly the fields it has today (`title`,
`description`, `max_players`).

### Access model: course access implies game access; the old per-game grant is retired

Today, `UserGameAccess` (composite PK `user_id`+`game_id`, flag-only) is a second, independent
grant a platform admin makes per host per game, on top of `UserCourseAccess`. Once every game
belongs to exactly one course, this second grant becomes redundant with course access and is
**retired**: a host with `UserCourseAccess(role="HOST")` on a course automatically has access to
every game belonging to that course. No separate per-game grant exists going forward.

Concretely — **verified against actual source, not assumed:**
- `UserGameAccess` is a class defined in `backend/app/models/game.py` (lines 67–78), **not**
  `backend/app/models/course.py` — dropping it means editing `game.py`. `Game.user_access`, the
  relationship declared right above it in the same file (lines 37–39), is removed in the same
  edit — an orphaned relationship pointing at a dropped model won't import.
- `User.game_access` (`backend/app/models/user.py`, lines 42–44) is the other side of that same
  relationship and must be removed too, even though `user.py` isn't otherwise part of this task.
- `schemas/admin.py`'s `GameAccessGrant` request model and `UserWithAccessResponse.game_access:
  list[int]` field exist only to serve the endpoints below and are removed in the same change —
  left in place, they're dead/misleading schema for an endpoint that no longer exists.
- `POST/DELETE /admin/users/{id}/game-access[/{game_id}]` endpoints (`backend/app/routers/admin.py`)
  are removed.
- `UserDetailPage.tsx`'s "Game Access" panel (`gameSelections`/`openGamePanel`/
  `grantSelectedGames`/`revokeGameAccess` and the JSX rendering them) is removed — it reads
  `user.game_access`, which no longer exists on the response once the schema field above is gone.
- `game_service.assert_host_can_use_game(db, user, game)` is **redefined**: it used to mean "this
  user has an explicit `UserGameAccess` row for this game"; it now means "this game's `course_id`
  is one this user has `UserCourseAccess(role='HOST')` on" (ADMIN still bypasses, as it always
  has). This is a security-relevant semantic change to an existing function name, not a cosmetic
  rename — anyone touching this function should understand it now grants access transitively
  through course membership, not through an individual per-game record.

This satisfies `instructions.md`'s requirement that the admin UI prioritize "granting course/game
access" — going forward, granting course-HOST access **is** granting game access for that course's
games; there is no longer a separate action for the latter.

### Backend surface: new host-scoped endpoints, not relaxed admin endpoints

All new host-facing endpoints live under the existing `/api/game/*` router
(`backend/app/routers/game.py`), which already uses `require_user` (blocks GUEST only) plus the
`assert_host_can_use_course`/`assert_host_can_use_game` helpers for fine-grained scoping. **None of
the existing `/api/admin/*` endpoints' `require_admin` gate is loosened.** New/changed endpoints:

- `GET /game/my-games` — existing endpoint, query changes from a `UserGameAccess` join to "games
  whose `course_id` is one of my HOST-access courses" (ADMIN still sees everything, as today).
- `POST /game/games`, `GET/PUT/DELETE /game/games/{id}` — game CRUD; `course_id` required on
  create, host must have HOST access to that course.
- `GET/POST /game/games/{id}/questions`, `PUT/DELETE /game/games/{id}/questions/{qid}`,
  `POST /game/games/{id}/questions/reorder` — question CRUD, functionally identical to
  `admin.py`'s existing question endpoints (see "Shared service functions" below).
- `GET /game/games/{id}/export`, `POST /game/games/import?course_id={id}` — JSON export/import.
  **`course_id` is passed as a query parameter, not embedded in the imported JSON file** — this
  keeps existing version-1 `sample_games/*.json` files importable unmodified (T6 requires this).
  Import is `multipart/form-data` (a `file` field), matching `admin.py`'s existing `import_game`
  exactly — not a JSON body — since it's still a file upload; only the query parameter and the
  host-scoped auth are new. `frontend/host/src/lib/api.ts` needs `postForm` added (already
  present in Admin's client) to call this.
- `GET /game/courses/{id}/roster`, `POST /game/courses/{id}/roster/import` (mapped-rows form,
  reusing `roster_service.process_roster_rows`), `PATCH /game/courses/{id}/roster/{entry_id}` —
  roster management, scoped to courses the host has HOST access to.
- `GET /game/my-sessions` (**new**) — a host's own sessions, **all statuses**, not just
  LOBBY/IN_PROGRESS like the existing `GET /game/my-active-sessions` — needed so a host can list
  and download from their own completed sessions. Returns the **same `ActiveSessionItem` shape**
  `schemas/game.py` already defines (`session_id`, `room_code`, `status`, `game_title`,
  `course_name`, `course_semester`) — this endpoint is that same query with the `status.in_(...)`
  filter removed, not a new schema.
- `GET /game/sessions/{id}/report` (**new**) — standalone HTML session summary download,
  host-owned-session only, reusing `report_service.build_session_report` (already used by admin's
  equivalent endpoint).

**Request/response shapes for every new endpoint are the exact same Pydantic models `admin.py`
already uses** (`GameResponse`, `QuestionResponse`, `QuestionCreate`, `QuestionUpdate`,
`RosterEntryResponse`, `RosterUploadResult`, all from `schemas/admin.py`) — imported and reused
directly by `game.py`'s router, not redefined in a parallel `schemas/game.py` set. This is what
makes "functionally identical to admin.py's endpoints" precise rather than something an
implementer has to go derive: same status codes too (`201` + resource body on create, `200` +
resource body on read/update, `204` no body on delete/reorder), because they're the same response
models and the same HTTP-layer conventions `admin.py` already follows.

**Shared service functions, not duplicated business logic.** Game/question/roster create-update-
delete logic is extracted into functions in `game_service.py` that both `admin.py`'s existing
handlers and `game.py`'s new handlers call — only the HTTP-layer authorization differs
(`require_admin` vs. `assert_host_can_use_course`). This is required, not optional, because of the
next point:

**`admin.py` itself must change, in the same unit of work as the migration.** `admin.py`'s
`create_game`, `update_game`, and `import_game` currently construct `Game(...)` with no
`course_id` — once the column is `NOT NULL`, these break immediately. `schemas/admin.py`'s
`GameCreate`/`GameUpdate` use `model_config = ConfigDict(extra="forbid")`, so `course_id` must be
added to the schema itself, not passed around it. `admin.py`'s `import_game` needs the same
`?course_id=` query-parameter treatment as the new host-facing import endpoint, for the same T6
compatibility reason. **`admin.py`'s original game/question/roster endpoints stay live** after this
work (as thin wrappers over the same shared `game_service` functions) even though Admin's own UI
no longer calls them directly (see "Frontend — Admin" below) — removing them would risk weakening
existing tests for no benefit, since they're not duplicated logic once extracted.

**Test and seed fixtures must be updated in the same unit of work, before anything else runs
against the new schema.** `tests/integration/conftest.py`'s `game_setup` fixture and
`scripts/seed_demo.py`'s `create_game()` both currently create games with no `course_id` — both
need one added, and this must land before any test that depends on `game_setup` (nearly all
integration tests do) runs against the migrated schema.

**Every new host-scoped list/read endpoint must explicitly replicate the existing
ADMIN-sees-everything branch.** `GET /game/my-courses` and the current `GET /game/my-games` already
special-case `user.role == "ADMIN"` to return every course/game rather than joining on an access
table. Every new list endpoint in this batch must do the same explicitly — the
`assert_host_can_use_*` helpers guard *write* actions and single-resource *reads*; they don't
automatically make a *list* query return everything for an admin. Missing this means an admin
using the Host UI (see below) sees empty lists, silently breaking the "admin retains full access"
requirement for exactly the role it matters most for.

**Concurrent-host safety.** Because course access now grants every co-host of a course access to
every game in that course (not just games they personally created), one host could otherwise edit
or delete a game — or one of its questions — that a different host currently has live in a room.
The shared service functions must reject **edit/delete of a game, and edit/delete/reorder of any
of its questions**, with `409 Conflict` while that game has any session in `LOBBY` or `IN_PROGRESS`
status — question-level changes are included deliberately, since pulling a question out from under
a live session is exactly as disruptive as deleting the game itself. **This guard applies
universally, including to ADMIN** — it is not part of the existing ADMIN-bypass pattern used
elsewhere in this doc. This is a new guard for everyone: `admin.py`'s existing `delete_game` has
none today, which mattered less when only a single trusted admin role could trigger it; extending
it to also cover admin is a deliberate, small tightening of existing behavior, done here because
the shared-service-function extraction touches this exact code path anyway. **Explicitly out of
scope:** redesigning delete's cascade behavior for `COMPLETED` sessions/scores (it hard-deletes
today; that inherited behavior isn't changed by this task, only the live-session guard is added).

### Migration: `Game.course_id` backfill, in priority order per existing game row

1. If the game's existing sessions are all in one course → backfill to that course.
2. If the game's sessions span more than one course (today's schema allows this — a game and its
   sessions' courses are fully independent until this migration) → backfill to the course of the
   session with the **greatest `GameSession.created_at`** (not `completed_at` — that column is
   `NULL` for any non-completed session, so it can't be the sole ordering key), but **log a
   warning** naming the game and every distinct course it touched. This collapses real data; it
   must never happen silently.
3. If the game has **zero sessions** — before the `UserGameAccess` table is dropped, use it as a
   last read: if every user granted access to this game shares HOST access to exactly one common
   course, backfill to that course. (A freshly imported or seeded-but-never-played game having zero
   sessions is a normal state in this project, not a rare edge case — treating it as an automatic
   hard failure would break the migration on realistic databases.)
4. Anything still unresolved after that → **fail the migration loudly**, listing the unresolved
   game IDs for manual assignment. Never guess (e.g. "the first course in the table").

**Log both directions of the access change, not just the multi-course case above** — the drop of
`UserGameAccess` is a real access-model change and must be auditable:
- Which (user, game) pairs **lose** access: had an explicit `UserGameAccess` grant, but no HOST
  access to the game's now-assigned course.
- Which (user, game) pairs **gain** access: have HOST access to a course, but weren't individually
  granted the specific games now backfilled to it.

`downgrade()` recreates `UserGameAccess` as an empty table (the schema change is reversible; the
grant *data* is not — say so in the migration file's comment).

**Logging mechanism:** the migration script emits its warnings via the project's existing
`structlog` logger (`structlog.get_logger()`, the same pattern already used in
`services/bootstrap.py` and every router) as `logger.warning(...)` calls with structured fields
(`game_id`, `course_ids_touched` for case 2; `user_id`/`game_id`/`course_id` for each entry in the
bidirectional access-change lists) — not `print`, and not a new table. The MR1 migration test
asserts against these by capturing log output (`caplog`, configured for `structlog`'s standard
`logging` integration) rather than parsing stdout.

### Frontend: Host gains a course-first navigation shell

A new `HostLayout` component (sidebar + `<Outlet/>`) is added to `frontend/host/src/App.tsx`,
following the same structural pattern as `frontend/admin/src/App.tsx`'s existing `AdminLayout`.

**Route tree** (new routes added alongside the existing `/login` and `/game/:code/*` live-gameplay
routes, which are untouched):
```
/home                              → HomePage (existing landing dashboard, kept — see below)
/courses                           → CoursesPage (new — "My Courses" list, no create-course action)
/courses/:courseId/roster          → RosterPage (ported)
/courses/:courseId/games           → GamesPage (ported, scoped to :courseId)
/courses/:courseId/games/:gameId/questions → QuestionEditorPage (ported)
/sessions                          → SessionsPage (ported, scoped to the logged-in host's own
                                      sessions across all their courses — not nested under a
                                      single course, same flat shape as today's
                                      `/game/my-active-sessions` usage on HomePage)
```
`/courses/:courseId/roster` deliberately mirrors Admin's existing URL pattern for the same page.

`GamesPage.tsx`, `QuestionEditorPage.tsx`, and `RosterPage.tsx` move from Admin into Host as the
**one real implementation** (not a duplicate) — porting means more than copying the files: every
API call inside them switches from Admin's `/api/admin/*` client to the new `/api/game/*`
endpoints above, and each new host endpoint's response shape must match exactly what the existing
component code already expects (the `Question`/`Game`/`RosterEntry` TypeScript interfaces in those
files), so the port doesn't silently require internal logic rewrites beyond the base-path change.

`SessionsPage.tsx`'s port is **not** a straight copy of Admin's cross-host version — it must be
rescoped: own-sessions only (`GET /game/my-sessions`, not `/admin/sessions`), export
`format=raw` only (the host-facing export endpoint doesn't support the `canvas` format option —
that stays admin-only), and its report/delete actions point at `/game/sessions/{id}/report` and
the existing `DELETE /game/sessions/{id}` instead of the `/admin/sessions/*` equivalents. Porting
Admin's 370-line `SessionsPage.tsx` mostly as-is and only discovering this scoping requirement when
`/admin/sessions` 403s for a non-admin host is exactly the failure mode this note exists to
prevent.

**`HomePage.tsx` stays at `/home` as the landing dashboard** — it is not removed or relocated, just
changed internally: its quick-launch flow (today two independent course/game dropdowns) becomes a
single course dropdown followed by a second dropdown scoped to only that course's games, since a
game now belongs to exactly one course and an unfiltered combination would be rejected by
`create_room`'s new check with no client-side warning otherwise.

### Frontend: Admin restructures around admin-first, cross-links into Host for the rest

`AdminLayout`'s sidebar is reordered to prioritize Users, Courses (creation + access-granting), and
Guests. `GamesPage`, `QuestionEditorPage`, and `RosterPage` routes are **removed** from Admin
entirely (not kept as a parallel implementation); in their place, `CoursesPage` gets one "Manage in
Host App" link per course, targeting **`/host/courses/{course.id}/games`** (Host's route tree,
defined above) and opening in **the same tab** — consistent with every other navigation in the app,
none of which opens new tabs, and simpler than managing two tabs' independent auth state. This
works because an ADMIN already bypasses every `assert_host_can_use_course`/`assert_host_can_use_game`
check via the existing role bypass in `game_service.py` — an admin visiting the Host app can
already do everything a host can, for any course.

**This link's target path depends on Host's route tree existing first — MR4 genuinely depends on
MR3, not just numerically follows it.** The link cannot be finalized (or meaningfully tested) until
the routes it points at are real.

**This cross-link depends on both apps sharing an origin and a token format.** Both apps store
their JWT under the same `localStorage` key (`'token'`) and decode the same access-token claims
shape (`sub`/`role`/`exp`) — verified, not assumed, but worth stating as a fragility point: if
either app's client is changed independently later to use a different key or shape, the link
breaks silently (an unexplained login prompt, no error). The link only works when both apps are
served from one origin — true in the Docker/Nginx stack (`docker compose up` + `npm run build`,
both apps path-routed under `:8080`), **not** true across two standalone `vite` dev servers on
different ports, where `localStorage` doesn't carry over. Test this specifically against the
Docker/Nginx stack.

`SessionsPage` (the cross-host session list — visibility into every host's sessions across every
course) **stays in Admin, unmodified**, just repositioned lower in the nav. This visibility is
inherently admin-only; Host's own session view (scoped to the logged-in host's own sessions) can't
and shouldn't replicate it, so it isn't a cross-link candidate.

## Alternatives Considered

**Relaxing `/api/admin/*`'s `require_admin` check to also accept hosts**, instead of adding new
`/api/game/*` endpoints. Rejected: this would touch roughly 15 existing admin endpoints'
authorization logic, several of which (e.g. `GET /admin/games`) currently return *everything*
unscoped by design, since only a trusted admin could call them. A single missed scoping check
across that many endpoints could leak cross-course data to a host. New, purpose-built endpoints
that reuse the existing `assert_host_can_use_course`/`assert_host_can_use_game` helpers are more
code, but each one is scoped correctly from the moment it's written, with zero risk of inheriting
an admin-only assumption from a handler that was never designed to be called by a non-admin.

**Keeping `UserGameAccess` as an additional grant layer** on top of course-scoped games, so an
admin could allow only some hosts of a course to use only some of that course's games. Rejected:
nothing in the task's requirements asks for that level of granularity, and keeping the table means
every game creation needs a second admin step (granting it to each relevant host) that's easy to
forget — course access alone is a simpler, sufficient model, and the admin UI section this would
have lived in (`UserDetailPage.tsx`'s "Game Access" panel) is removed rather than kept as an
increasingly-pointless extra step.

**Duplicating `GamesPage`/`QuestionEditorPage`/`RosterPage` into Host as independent copies**,
leaving Admin's originals untouched. Rejected: no shared frontend package exists between the three
apps today (each has its own independent `components/ui/` and `lib/api.ts`), so "duplicate" would
mean ~1600 lines of near-identical code maintained in two places — every future bugfix or new
question type (T7) would need making twice, in two separate app bundles, with no compiler or test
to catch drift between them. Moving the implementation to Host and cross-linking from Admin keeps
exactly one copy, and still satisfies "admin retains full access" via reachability rather than a
maintained duplicate.

## Detailed Implementation

Delivered as four separate MRs, each leaving the application fully working — this is by far the
largest task in the project, and one all-encompassing MR would be both hard to review and risky to
land atomically.

**MR 1 — Schema, `admin.py` fixes, fixtures.**
Files: `backend/app/models/game.py` (add `Game.course_id`; **remove** the `UserGameAccess` class
and `Game.user_access` — both live here, not in `course.py`), `backend/app/models/user.py`
(remove `User.game_access`), a new Alembic migration implementing the four-step backfill and
both-direction access logging described above (with `structlog` as the logging mechanism) plus
`downgrade()`, `backend/app/schemas/admin.py` (`GameCreate` gains required `course_id`; `GameUpdate`
is unchanged — see immutability note above; `GameAccessGrant` and
`UserWithAccessResponse.game_access` removed), `backend/app/routers/admin.py` (`create_game`,
`update_game`, `import_game` updated for `course_id`; the two `*/game-access/*` endpoints removed),
`frontend/admin/src/pages/UserDetailPage.tsx` (remove the "Game Access" panel — it reads a field
that no longer exists on the response), `backend/app/services/game_service.py`
(`assert_host_can_use_game`'s redefinition, `create_room`'s updated validation — moved here from
MR 2, see the note under MR 2 below), `backend/app/routers/game.py` (fix the existing
`GET /game/my-games` query, which joins on `UserGameAccess` today), `backend/app/models/__init__.py`
and `backend/app/migrations/env.py` (drop their now-broken `UserGameAccess` imports),
`tests/integration/conftest.py` (`game_setup` fixture), `scripts/seed_demo.py` (`create_game()`).

**One necessary frontend exception to "MR1 is backend-only":** once `Game.course_id` is required
with no default, Admin's existing `GamesPage.tsx` create-game form — which has no course selector
today — would `422` on every game creation the moment this MR ships, and its JSON-import button has
the same problem (`?course_id=` is now required). Since `GamesPage.tsx` is deleted outright in MR4
anyway, MR1 adds the smallest possible fix rather than a nullable-column workaround that would
undercut the whole point of the migration: a single required course `<select>` on `GamesPage.tsx`,
reusing the `/admin/courses` list the page can already fetch, wired into both the create-game form
and the import action. This is genuinely temporary scaffolding, not part of the final design — it
exists only to keep "the app stays fully working after every MR" literally true between MR1 and
MR4, and MR4 deletes the file it lives in.

Test: a dedicated migration test — seed three pre-migration games (one with single-course
sessions, one with multi-course sessions, one with zero sessions but resolvable via
`UserGameAccess` grantees sharing one course), run `alembic upgrade head`, assert each backfill
outcome and that the `structlog` warnings were captured (via `caplog`). This is where this task's
actual risk lives — a fresh-database run never exercises the backfill logic at all, since a fresh
database has no pre-existing `Game` rows.

**MR 2 — Host backend endpoints.**
Files: `backend/app/routers/game.py` (every new endpoint listed above),
`backend/app/services/game_service.py` (shared CRUD extraction, the admin-sees-everything branch
on every new list endpoint, the 409 live-session guard on edit/delete).

**Correction found during implementation of MR 1**: `assert_host_can_use_game`'s redefinition,
`create_room`'s updated validation (both in `game_service.py`), and the existing
`GET /game/my-games` query fix (`routers/game.py`) **move into MR 1**, not MR 2 as originally
written here. MR 1 drops the `UserGameAccess` table and its model class — any code still
referencing that class (all three of the above) would break immediately, the same "must change in
lockstep" reasoning already applied to `admin.py`. MR 2 keeps everything else: the new endpoints,
the shared-CRUD extraction beyond `assert_host_can_use_game` itself, the admin-sees-everything
branch on the *new* list endpoints, and the concurrency guard.
Tests: game creation requires `course_id`; a host can't create/edit/delete a game outside their own
course access; `create_room` rejects a game/course mismatch; JSON import via `?course_id=`
round-trips an unmodified version-1 sample game file; an ADMIN calling the new host list endpoints
sees the full dataset, not an empty one; editing/deleting a game **or one of its questions**
(including reorder) returns 409 while that game has a LOBBY/IN_PROGRESS session — asserted for
**both a HOST and an ADMIN caller**, since the guard is universal, not admin-exempt; the
`report_service` escaping audit passes.
No frontend changes yet.

**Security check, as part of MR2 (the MR that first makes the report host-reachable):**
`report_service.build_session_report` renders HTML built from user-entered question prompts (and,
in Admin's version, player names), and `GET /game/sessions/{id}/report` (introduced in this MR) is
what first makes it reachable by any course host, not only trusted admins — the admin-only path
already exists today and isn't new risk. Read through the whole file and confirm every interpolated
field passes through its existing `_esc()`/`html.escape` helper before this MR ships — don't assume
existing usage is complete just because the helper exists. If a gap is found, the fix lands here
and blocks only this MR's merge, not MR1/3/4, which don't touch this code path.

**MR 3 — Host frontend shell and ported pages.**
Files: `frontend/host/src/App.tsx` (new `HostLayout` + the route tree defined above),
`frontend/host/src/lib/api.ts` (add `postForm`, ported from Admin's client), new
`frontend/host/src/pages/CoursesPage.tsx` (a new, smaller page — Admin's version minus course
creation, not a straight port), new
`frontend/host/src/pages/{GamesPage,QuestionEditorPage,RosterPage}.tsx` (ported from Admin's
versions, repointed to `/api/game/*`), new `frontend/host/src/pages/SessionsPage.tsx` (ported and
**rescoped** per the scoping note above — not a straight port),
`frontend/host/src/pages/HomePage.tsx` (cascading course→game dropdown, page itself stays at
`/home`).
Host becomes fully self-sufficient for course-scoped management after this MR.

**Correction found during implementation of MR 3**: `GamesPage.tsx`'s course-scoped list has no
backend source. `GET /game/my-games` (MR 2) returns every course's games unscoped and its
`MyGameItem` response has no `course_id` to filter on client-side, which MR 2's own text didn't
flag as a gap because MR 2 shipped no frontend page that needed a *single course's* games list.
Added in MR 3's scope instead: `GET /game/courses/{course_id}/games` (`backend/app/routers/game.py`,
`backend/app/services/game_service.py`'s `list_games_for_course`), mirroring the existing
`GET /game/courses/{id}/roster` pattern — access-checked via `assert_host_can_use_course`, covered
by its own integration test. `HomePage.tsx`'s cascading dropdown also uses this endpoint rather than
client-side-filtering `my-games`, for the same reason.

**MR 4 — Admin restructure and cross-link.**
Files: `frontend/admin/src/App.tsx` (reordered sidebar, removed `Games`/`QuestionEditor`/`Roster`
routes), `frontend/admin/src/pages/CoursesPage.tsx` (add the "Manage in Host App" link per course).
Verify the cross-link specifically against `http://localhost:8080` (the Docker/Nginx stack, via
`docker compose up` + `npm run build`), not two separate `vite` dev servers on different ports.

*As implemented (differences from the file list above, found while building it):*
- `frontend/admin/src/pages/GamesPage.tsx`, `QuestionEditorPage.tsx` and `RosterPage.tsx` are
  **deleted**, not just unrouted, so there is one implementation. This also removes MR1's
  temporary course `<select>`.
- The per-course control is **one** link, as specified; it replaces the old "Roster" button on
  `CoursesPage`. The roster is reached from Host's course pages. It is an `<a>` styled like the
  outline `Button`, since a button inside a link is invalid HTML.
- Added beyond the list: `frontend/admin/src/lib/hostApp.ts` (the two link builders, so the
  `/host/` base lives in one place), an "Open Host App" link in a separate "Hosting" group of the
  sidebar (the "secondary" path the task asks for), and the landing route changed from `/courses`
  to `/users` (`App.tsx` fallback and `LoginPage.tsx`), so the first thing an admin sees is user
  management. Nav order is Users, Courses, Guests, Sessions.
- The `frontend/**/CLAUDE.md` files that described Admin as the owner of management pages were
  rewritten in the same MR.
- T8 MR C had added a copy of Host's `lib/configKeys.ts` to Admin so Admin's editor could save
  images safely; it is deleted with the editor.
- **Admins author questions in the Host app.** The Admin editor never supported the newest types,
  so deleting it loses nothing; an admin reaches Host's editors (all five authorable types, image
  controls, and `image_labeling`) through the course link, with every access check applied through
  the existing ADMIN role bypass, not around it.
- Verified in headless Chrome against nginx (not two dev servers): landing, nav order, removed
  routes fall back to `/users`, one link per course, a real click lands on Host's games page for
  that course in the same tab without a login prompt, and an admin can open that course's roster
  in Host (role bypass). Admin's `api.ts` `patch` and `postForm` have no callers now; left in
  place.

**Verification, cumulative across all four MRs:**
- `pytest tests/integration/ -q` full suite green after every MR.
- `ruff check backend/ scripts/` and `ruff format --check backend/ scripts/` clean.
- `npx tsc --noEmit` clean in both `frontend/host` and `frontend/admin`.
- Manual check of the Admin→Host cross-link against the Docker/Nginx stack specifically.
