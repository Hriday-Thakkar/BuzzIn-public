# backend/app/models/

## Purpose

The SQLAlchemy 2.0 ORM models: the **durable** MySQL schema for users, courses, rosters,
access grants, games, questions, played sessions and per-answer scores. If it must survive a
server restart or appear in a report, it lives here.

**Live game state does not.** The current phase, timer, connected players, running totals and
answer distribution for an in-progress room live in Redis (see `../services/state_service.py` and
`../services/CLAUDE.md`). A running game touches MySQL only to create/finish the session row and
to insert one `SessionScore` per answer.

There is no query logic in this directory: models are plain declarative classes. Reads and
writes happen in `../routers/` and `../services/`.

## Contents

- **`__init__.py`**: imports every model in FK-dependency order (User, then Course /
  CourseRoster / UserCourseAccess, then Image, then Game / Question, then GameSession /
  SessionScore), so `Base.metadata` is complete once `app.models` is imported.
  `../migrations/env.py` relies on this for Alembic autogenerate, and also imports each model by
  name. **Add new model modules in both places.**
- **`image.py`** (T8): `Image` (`images`), a course's image library. A lowercase UUIDv4 string
  `id` (also the public handle in `/api/images/{id}`), `course_id`, display `filename`,
  server-detected `content_type`, `data` (**MEDIUMBLOB, deferred**), `size_bytes`, `width`,
  `height` (after orientation and downscale), `sha256` (the HTTP ETag), `created_by` (nullable,
  `ON DELETE SET NULL`), `created_at`, `updated_at`. Questions reference images **by id inside
  `Question.config`** (`prompt_image_id`, `option_image_ids`; the registry is
  `../schemas/image_refs.py`), so there is no foreign key from questions to images. See
  `docs/plans/image-support.md` §6.
- **`user.py`**: `User` (`users`). A string UUID `id`. All identity fields are nullable
  (`netid`, `email`, `username`, `password_hash`, `display_name`). Only `netid`, `email` and
  `username` are **unique**. Also has `created_at` and `last_login`. The fields are nullable because
  three kinds of account share the table:
  - **NetID/OAuth users** have `netid` (and usually `email`) and no password. They are created on
    first OAuth login by `auth_service.get_or_create_user_by_netid`.
  - **Local accounts** have `username` + `password_hash`. They are created by an admin
    (`POST /api/admin/users`), or by `services/bootstrap.py`'s `bootstrap_admin`, which runs at
    startup and creates the first ADMIN.
  - **Guests** have only `email` + `display_name`. They are created by
    `auth_service.create_guest_user` with `role="GUEST"` when someone joins a room without logging
    in (`POST /api/auth/guest`).

  `role` is the **platform role**: `ADMIN` / `USER` / `GUEST`, default `USER`. Relationships:
  `course_access` (cascade delete-orphan), `hosted_sessions`, `scores`.
- **`course.py`**: three tables.
  - `Course` (`courses`): `name`, `semester`. Owns `roster` and `user_access` (both cascade
    delete-orphan) and has a non-owning `sessions` list.
  - `CourseRoster` (`course_rosters`): one row per student imported from a CSV: `netid`,
    `full_name`, `email`, `is_active` (soft-deactivate instead of delete), `imported_at`. Unique on
    (`course_id`, `netid`). The roster is a list of *who is enrolled*, **not** a login account.
    When a NetID user joins a room, `game_service.authorise_player` looks up an active roster row
    for that `netid` in the session's course and uses its `full_name` as the display name.
  - `UserCourseAccess` (`user_course_access`): the **course role** grant. Composite PK
    (`user_id`, `course_id`), `role` = `HOST` / `PLAYER`. One role per user per course.
- **`game.py`**: the authored content.
  - `Game` (`games`): `title`, `description` (default `''`), `max_players` (default 150), and a
    required `course_id`. **Every game belongs to exactly one course** (added in migration 004 for
    T4; the schemas give no way to change it later). Owns `questions` (cascade delete-orphan,
    returned in `order_index` order).
  - `Question` (`questions`): `type` (free string, see below), `grading_type` (`ACCURACY` /
    `COMPLETENESS`), `prompt` (text), `config` (JSON), `answer_data` (JSON), `time_limit_seconds`
    (default 30), `points_value` (float, default 1.0), and `order_index` (position within the game).
- **`session.py`**: the played record.
  - `GameSession` (`game_sessions`): one row per room ever opened. A string UUID `id`, a unique
    6-character `room_code`, `game_id`, `course_id` (which must equal the game's course, enforced in
    `game_service.create_room`, not by the DB), nullable `host_user_id`, `status`
    (`LOBBY` / `IN_PROGRESS` / `COMPLETED` / `ABANDONED`), and `completed_at`. Owns `scores`
    (cascade delete-orphan).
  - `SessionScore` (`session_scores`): **one row per (player, question) answer**: `session_id`,
    `user_id`, `question_id`, `points_awarded`, `is_correct`, `answer_time_ms`, and `answer_data`
    (the player's raw submission, e.g. `{"selectedIndex": 2}`), plus a `timestamp`. Indexed on
    (`session_id`, `user_id`). A player's total is the sum of their rows. **There is no unique
    constraint on (`session_id`, `user_id`, `question_id`).** Only the gateway's Redis
    "already answered" check prevents duplicates (see `../websocket/CLAUDE.md`).

## Question `type`, `config` and `answer_data`

`type` is an unconstrained `String(50)` in the DB. The allowed set and the per-type JSON shapes
are enforced only by `QuestionCreate` in `../schemas/admin.py`. See `../schemas/CLAUDE.md` for the
full validation rules. In outline:

| `type` | `config` | `answer_data` (ACCURACY) | Player submits |
|---|---|---|---|
| `multiple_choice` | `{"options": [str, ...]}` (≥ 2) | `{"answer_points": [num per option]}` | `{"selectedIndex": int}` |
| `true_false` | `{}` | `{"answer_points": {"true": num, "false": num}}` | `{"selectedValue": bool}` |
| `fill_in_the_blank` | `{}` (optional `maxLength`, read only by the player UI) | `{"acceptedAnswers": [str], "answerPoints": [num], "editDistance"?: int}` | `{"text": str}` |
| `multi_select` | `{"options": [str, ...]}` (≥ 2) | `{"answer_points": [num per option]}` (negatives allowed) | `{"selectedIndices": [int]}` |
| `numeric_estimate` | `{"min": num, "max": num, "unit"?: str}` (only these keys, plus the prompt-image keys) | `{"target": num, "full_tolerance": num, "partial_tolerance"?: num, "partial_fraction"?: num}` (the two `partial_*` keys together or not at all) | `{"value": num}`, stored as exactly that |

Scoring is `game_service.calculate_score`, which works like this:
- an **empty submission dict** (`{}`) scores 0;
- under **`COMPLETENESS`**, any non-empty dict earns full `points_value`, *regardless of its
  content*. `{"text": ""}` gets full marks, and so does a question of an unknown type;
- under **`ACCURACY`**, the score depends on the type's branch, and an unknown type scores 0.

## Walkthrough: lifecycle of a game's data

0. **`User` rows already exist.** They come from one of four places: the startup
   `bootstrap_admin`, an admin creating a local account, a first OAuth login, or a guest join (see
   `user.py` above).
1. **Admin creates a `Course`** and grants a `User` `UserCourseAccess(role="HOST")` on it.
   A roster CSV fills `CourseRoster`.
2. **A host or admin creates a `Game`** under that course and adds `Question` rows (order via
   `order_index`).
   - Admins use `/api/admin/games`; since T4, hosts use `/api/game/games`, limited to courses where
     they are HOST.
   - Both call the same `game_service` functions (`create_game`, `create_question`, …).
   - Validation happens in the schemas, before the model is built.
3. **The host opens a room.** `game_service.create_room` checks HOST access and that the game
   is in that course, then inserts a `GameSession` (`status=LOBBY`, fresh `room_code`). Live
   state is mirrored into Redis.
4. **Players join.** `game_service.authorise_player` decides who may join, checking in order:
   1. GUEST: always allowed (a guest `User` is created first, at `POST /api/auth/guest`);
   2. ADMIN: always allowed;
   3. a NetID user with an active `CourseRoster` row;
   4. a `UserCourseAccess` row with role `PLAYER`, or with role `HOST`.

   Nothing else is written to MySQL yet.
5. **The game starts.** `status` becomes `IN_PROGRESS`.
6. **Each answer** inserts exactly one `SessionScore` (`game_service.record_answer`). Running
   totals are updated in Redis at the same time.
7. **The game ends.** `status` becomes `COMPLETED` with `completed_at`. Reports, CSV exports and
   the host/player summaries are all computed from the `SessionScore` rows.
   - **`ABANDONED`** is set by `game_service.abandon_game` only when the host disconnects from an
     **`IN_PROGRESS`** game and doesn't return within the grace period.
   - A **`LOBBY`** room whose host leaves is never abandoned. It stays `LOBBY` in MySQL
     indefinitely.
8. **After the game: guest merge.** Rows can still change. `merge_guest` (`../routers/admin.py`)
   and `merge_guest_for_session` (`../routers/game.py`) move a guest's `SessionScore.user_id` to
   a real account. The admin version can instead promote the guest in place (setting `netid`,
   `role="USER"`).

```mermaid
erDiagram
    USERS ||--o{ USER_COURSE_ACCESS : "has course roles"
    COURSES ||--o{ USER_COURSE_ACCESS : "grants"
    COURSES ||--o{ COURSE_ROSTERS : "enrolls"
    COURSES ||--o{ GAMES : "owns (games.course_id NOT NULL)"
    GAMES ||--o{ QUESTIONS : "owns (cascade)"
    GAMES ||--o{ GAME_SESSIONS : "played as"
    COURSES ||--o{ GAME_SESSIONS : "played in"
    USERS |o--o{ GAME_SESSIONS : "hosts (nullable)"
    GAME_SESSIONS ||--o{ SESSION_SCORES : "owns (cascade)"
    USERS ||--o{ SESSION_SCORES : "answered"
    QUESTIONS ||--o{ SESSION_SCORES : "answered"

    USERS { string id PK "uuid"
            string netid "nullable, unique"
            string role "ADMIN|USER|GUEST" }
    COURSES { int id PK
              string name
              string semester }
    USER_COURSE_ACCESS { string user_id PK
                         int course_id PK
                         string role "HOST|PLAYER" }
    GAMES { int id PK
            int course_id FK }
    QUESTIONS { int id PK
                int game_id FK
                string type
                json config
                json answer_data }
    GAME_SESSIONS { string id PK "uuid"
                    string room_code "unique, 6 chars"
                    string status }
    SESSION_SCORES { int id PK
                     float points_awarded
                     json answer_data "player's raw answer" }
```

## Migrations

Schema changes go through Alembic in `../migrations/versions/`. Files are hand-numbered
`NNN_snake_description.py` with revision IDs `"001"`…`"005"` in one linear chain:
`001_initial_schema`, `002_add_answer_data_to_scores`, `003_float_points`,
`004_course_scoped_games`, `005_images`. Changing a model **requires** a new migration
(`alembic revision --autogenerate -m "..."`, then renumber and hand-check it). Autogenerate misses
enum changes and data backfills.

Migration 004 is the worked example of a data backfill. It adds `games.course_id` as nullable,
then fills it per game in priority order:
1. all of the game's sessions are in one course: use it;
2. they span several courses: use the most recent session's course, and log a warning;
3. the game has no sessions: use the single course on which all of the game's old
   `user_game_access` grantees are HOST;
4. still unresolved: **abort the migration** and list the game IDs.

It then makes the column NOT NULL, adds the FK, logs who gained and lost access, and drops
`user_game_access`.

## How it fits in

- **Parent:** `backend/app/`. `../database.py` defines `Base` and the async session factory
  (`expire_on_commit=False`; `get_db` commits at the end of each request).
- **Validated by:** `../schemas/` (Pydantic request/response models; see `../schemas/CLAUDE.md`).
- **Read/written by:** `../routers/` (admin CRUD; see `../routers/CLAUDE.md`) and `../services/`
  (rooms, scoring, reports; see `../services/CLAUDE.md`). `../websocket/` reaches the DB only
  through services.

## Foreign keys and delete behavior

| FK | NOT NULL | DB `ON DELETE` | ORM cascade from parent |
|---|---|---|---|
| `course_rosters.course_id` → courses | yes | CASCADE | `Course.roster` all, delete-orphan |
| `user_course_access.user_id` → users | PK | CASCADE | `User.course_access` all, delete-orphan |
| `user_course_access.course_id` → courses | PK | CASCADE | `Course.user_access` all, delete-orphan |
| `games.course_id` → courses | yes | **none** | none |
| `questions.game_id` → games | yes | CASCADE | `Game.questions` all, delete-orphan |
| `game_sessions.game_id` → games | yes | **none** | none |
| `game_sessions.course_id` → courses | yes | **none** | none |
| `game_sessions.host_user_id` → users | no | none (ORM sets NULL) | none |
| `session_scores.session_id` → game_sessions | yes | CASCADE | `GameSession.scores` all, delete-orphan |
| `session_scores.user_id` → users | yes | **none** | none |
| `session_scores.question_id` → questions | yes | **none** | none |
| `images.course_id` → courses | yes | **none** | none |
| `images.created_by` → users | no | SET NULL | none |

The rows marked **none** on a NOT NULL column are the ones that block deletes (see Gotchas).

**Model to copy for deletes:** `delete_session` in `../routers/game.py`. It checks ownership,
clears the room's Redis keys (`state_service.delete_room_state`), then deletes the session, and
the ORM cascade removes its scores. It is the one existing delete path that cleans up both
datastores.

## Gotchas

- **Several NOT NULL foreign keys have no `ON DELETE`, so you must delete in the right order by
  hand.**
  - `session_scores.user_id` → `users`, `session_scores.question_id` → `questions`,
    `game_sessions.game_id` → `games`, `game_sessions.course_id` → `courses`, and
    `games.course_id` → `courses` have no `ondelete`.
  - The matching ORM relationships (`User.scores`, `Question.scores`, `Game.sessions`,
    `Course.sessions`) have no cascade either, so SQLAlchemy's default on parent delete is to SET
    NULL on the children, which the NOT NULL columns reject.
  - Two delete paths do this by hand:
    - `game_service.delete_game` in `../services/game_service.py` (shared by the admin and host
      routes): scores of its sessions, then sessions, then game;
    - `delete_user` in `../routers/admin.py`: their scores, then the user.
- **Deleting a question that has been played will fail.** `game_service.delete_question` (called by
  both `DELETE /api/admin/...` and the host route `DELETE /api/game/games/{id}/questions/{qid}`)
  deletes the `Question` directly without removing its `SessionScore` rows first, so it hits the
  `question_id` NOT NULL constraint and returns a 500.
  - `assert_game_not_live` only blocks games with a `LOBBY`/`IN_PROGRESS` session, so a game with a
    *finished* session still hits this.
  - **Since T4, hosts can trigger it too**, not just admins. The same applies to
  any future course-delete endpoint (games and sessions reference the course). There is no
  course-delete endpoint today. **Open team decision (T4):** what deleting a played question
  should do. The options are:
  - delete its scores, which rewrites past session results and totals;
  - refuse (409) once it has scores;
  - soft-delete it (needs a new column and a migration).

  Whichever is chosen, also decide what happens to the remaining questions' `order_index`, and
  what happens if a live session is currently on that question. T5's note applies: every deletion
  path has to clean up what its creation path set up, in MySQL **and** Redis.
- **Guests skip the course check entirely.** `authorise_player` returns early for any `GUEST`,
  so anyone with the room code can play any course's game as a guest. T4 says "a game is only
  accessible to hosts and players of that course", so the team needs an explicit decision on
  whether guest play is an allowed exception. The schema has nothing that ties a guest to a
  course.
- **`type` is not constrained in the DB.** A new question type (T7) needs no migration for the
  column itself. But every place that branches on `type` must learn it: the schemas, scoring,
  answer reveal and the frontends. Until it does, an unknown type scores 0 under `ACCURACY` and
  full points under `COMPLETENESS`.
- **Model and DB defaults disagree.** ORM inserts always send these values, so this only bites
  raw SQL inserts or seed scripts:
  - `questions.points_value`: the DB `server_default` is still `1000` (from migration 001,
    carried through 003), but the ORM default is `1.0`.
  - `games.description`: the model declares `server_default ''`, but no migration creates it, so
    a raw insert without `description` fails NOT NULL.
- **`user_game_access` no longer exists.** It was dropped in migration 004 (downgrading recreates
  it empty). Access to a game now derives from HOST/PLAYER access to its course. Older docs or
  code comments may still mention per-game grants.
- **`Image.data` is deferred, and reading it un-loaded raises `MissingGreenlet` (a 500).** With
  the async engine a deferred column never lazy-loads. Any path that needs the bytes must ask for
  them in its query with `undefer(Image.data)` (today: serving and export in
  `../services/`).
- **Image references are JSON ids, not foreign keys.** Deleting an image can't cascade or be
  blocked by the DB; `image_service.delete_image` refuses (409) while any question in the course
  references it, by scanning the course's question configs. A row deleted some other way leaves a
  dangling id, which serving answers with 404 and export writes as `null`.
- **Image ids must stay lowercase.** `images.id` uses MySQL's case-insensitive collation, while the
  Python reference scan compares strings exactly, so an uppercase reference could resolve in SQL
  yet be missed by the delete check. The schemas reject non-lowercase ids.
- **`005_images` downgrade drops every stored image.** It drops only the table: MySQL refuses to
  drop `ix_images_course_id` first while the `course_id` foreign key needs it (error 1553).
- **`SessionScore.answer_data` is free-form JSON.** It is whatever the client sent (only
  multi_select and numeric_estimate are shape-checked in the gateway, and numeric_estimate's is
  rewritten to exactly `{"value": v}` before it is stored). Don't trust its shape when building reports for a
  new type. A canvas type (T7) that submits a large payload (such as a drawing) will also be stored
  here, once per player per question.
