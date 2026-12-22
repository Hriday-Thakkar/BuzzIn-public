# backend/app/websocket/

## Purpose

All **real-time** traffic. A single Socket.io server (`sio`) does the following:
- authenticates each connection;
- puts sockets into rooms;
- runs the **host-driven phase state machine** (lobby → question → results → … → game over);
- accepts player answers;
- runs the question and host-abandon timers.

Players and hosts hold one persistent connection for the whole game. Everything that happens *during*
a game travels as Socket.io events, not HTTP.

Not here:
- **HTTP endpoints**, in `../routers/`. That includes creating a room (`POST /api/game/rooms`).
- **Game rules and persistence**: scoring, starting and finishing a session, the leaderboard.
  These live in `../services/game_service.py`, and Redis state helpers in
  `../services/state_service.py`. This directory orchestrates them.

**New to the realtime flow?** Read `docs/realtime.md` at the repo root first. It traces one answer
for beginners and explains the player-simulation tooling. This file goes deeper on events, state
and pitfalls, and doesn't repeat it.

## Contents

- **`events.py`**: the 20 event names as constants (T7 added `UPDATE_PLACEMENTS`). The gateway always uses them as `E.X`, never
  as string literals, so `grep` for the constant to find every use. **Don't trust the file's
  grouping comments about who receives what.** For example, `PLAYER_JOINED` sits under
  "broadcast to all in room" but is only sent to the host. Use the event table below instead.
- **`middleware.py`**: `authenticate_socket(auth, db)`. It reads `auth.token` from the connect
  handshake, decodes it, requires `token_type` to be `access` or `temp`, and loads the `User`.
  It raises `ValueError` on any failure. This is a **copy** of the HTTP check in
  `../common/dependencies.py`, so keep the two in sync.
- **`gateway.py`** (about 1300 lines), the whole server:
  - **Setup:**
    - `sio = socketio.AsyncServer(...)`. Outside development it uses
      `socketio.AsyncRedisManager`, so emits reach sockets on other processes; development uses
      the in-memory manager.
    - `main.py` imports `sio` and mounts it into `asgi_app` itself.
  - **Per-process memory:**
    - `_sid_ctx`: socket id → `{user_id, role, room_code, session_id}`, filled at join;
    - `_timer_tasks`: session → the running question-timer task;
    - `_abandon_tasks`: session → the host-abandon countdown task.
  - **Helpers:**
    - `_db()`: an async DB session that commits on exit;
    - `_host_room` / `_user_room`: room-name builders;
    - `_question_payload`: the client-safe question, with no `answer_data`;
    - `_host_question_payload`: rebuilds the full payload from Redis, for host resync;
    - `_answer_reveal`: the correct-answer facts shown at results time;
    - `_emit_error`: sends `error` to one socket.
  - **Background tasks:**
    - `_question_timer_task`: sleeps for the time limit, tells the host, then auto-locks
      0.5 s later;
    - `_auto_unlock_for_host`: resumes a question that was paused by a host disconnect;
    - `_host_abandon_task`: waits `_HOST_GRACE_SECONDS` = 300, then abandons the game.
  - **Handlers:**
    - `connect` and `disconnect`;
    - `on_join_room` and `on_rejoin_room`;
    - `on_host_advance` (→ `_on_host_advance_impl`);
    - `on_submit_answer`;
    - `on_lock_question` (→ `_on_lock_question_impl`).
- **`__init__.py`**: empty.

## Rooms

Each socket joins one or more Socket.io rooms, which decide who receives an emit:

| Room | Who is in it | Used for |
|---|---|---|
| `{code}` (e.g. `ABC123`) | the host and every player | broadcasts: `new_question`, lock/unlock, `host_disconnected`, `game_abandoned` |
| `{code}:host` | the host only | `player_joined/left`, `answer_status`, `answer_phase_ended`, host-shaped results |
| `user:{user_id}` | one player (all their tabs) | personal `question_results` and `game_over` |
| the socket's own `sid` | that socket | `sync_state`, `answer_received`, `error`, late-join `new_question` |

## Event reference

**Client → server**

| Event | Sent by | Payload | Handler, what it does |
|---|---|---|---|
| `join_room` | host or player | `{room_code, role: "HOST"\|"PLAYER"}` | `on_join_room`: checks access, joins rooms, replies `sync_state`. A player who joins while a question is open also gets a late-join `new_question`. |
| `rejoin_room` | either | `{room_code}` | `on_rejoin_room`: like join, but the server *decides* the role itself |
| `host_advance` | host | ignored | `_on_host_advance_impl`: moves to the next phase |
| `host_lock_question` | host | ignored | `_on_lock_question_impl`: toggles the lock, pausing or resuming the timer |
| `update_placements` | player | `{question_id, placements}` (the whole board) | `on_update_placements` (T7): stores the `image_labeling` board as the player's draft (an empty board deletes it), with a server-measured `elapsed_ms`. **Every rejection is silent** (wrong phase, locked, wrong question, already done, bad shape): a socket `error` would replace the player's whole screen. No reply |
| `submit_answer` | player | `{question_id, answer_data, answer_time_ms}` | `on_submit_answer`: validates, scores, and sends the result |

**Server → client** (⚠ marks an event with more than one payload shape)

| Event | To | Payload keys |
|---|---|---|
| `sync_state` ⚠ | sid | **host:** `role, status, questionPhase, questionIndex, players, playerCount, currentQuestion` (the full question payload plus `startedAt`, an ISO time), `questionLocked, timerRemainingSeconds`<br>**player:** `role, status, playerCount, yourScore, currentQuestion` (raw Redis record), `hasAnswered, questionLocked` |
| `new_question` | `{code}`, or sid for a late join | `questionId, type, gradingType, prompt, config, timeLimitSeconds, pointsValue, orderIndex, questionNumber, totalQuestions`, plus `editDistance` for fill_in_the_blank, and `binEdges` (11 labels), `minText` and `maxText` for numeric_estimate (derived from the public `config` only). **On a late join, `timeLimitSeconds` is replaced** by the remaining whole seconds (minimum 5), and an `image_labeling` question adds `draftPlacements` (that player's stored board, or `{}`). |
| `answer_received` ⚠ | sid | `questionId, isCorrect, pointsAwarded, totalScore`, **or** `questionId, alreadyAnswered: true` |
| `answer_status` | `{code}:host` | `userId, answeredCount, totalPlayers` |
| `answer_phase_ended` ⚠ | `{code}:host` | `questionId, answeredCount, totalPlayers`, plus `allAnswered: true` when every player answered |
| `question_locked` / `question_unlocked` | `{code}` | `questionId, remainingSeconds` |
| `question_results` ⚠ | **host:** `{code}:host`<br>**player:** `user:{id}` | **host:** `questionId, answerReveal, answerDistribution, totalAnswered, totalPlayers`<br>**player:** `questionId, answerReveal, yourPoints, yourScore, yourRank, playerCount`, plus `yourAnswer` (the stored board, or `null`) for `image_labeling` |
| `game_over` ⚠ | **host:** `{code}:host`<br>**player:** `user:{id}` | **host:** `scores` (anonymous), `playerCount, maxPossibleScore, questionSummary`<br>**player:** `yourFinalScore, yourFinalRank, playerCount, questionSummary` |
| `player_joined` / `player_left` | `{code}:host` | `userId, displayName` (joined only), `playerCount` |
| `host_disconnected` | `{code}` | `abandonAt` (ISO time, 300 s ahead) |
| `game_abandoned` | `{code}` | `{}` |
| `error` | sid | `message` |

## Connection lifecycle

1. **`connect`:**
   1. outside development only, there is a per-IP rate limit of 10 connections per 10 s (Redis
      key `ws_rate:{ip}`). It is skipped for a matching `stress_key`, and also skipped if Redis is
      down;
   2. `authenticate_socket` runs. A `ValueError` from it returns `False`, which rejects the
      connection, and the client sees a `connect_error`. Only `ValueError` is caught; any other
      exception (such as a DB error) escapes the handler;
   3. only the user id is stored in the socket.io session.
2. **`join_room`:**
   - **HOST branch:**
     1. allowed if the user is the session's `host_user_id` **or** an ADMIN;
     2. cancels any pending abandon countdown;
     3. joins `{code}` and `{code}:host`;
     4. if the question was paused by a disconnect, auto-unlocks it;
     5. replies with the full host `sync_state`.
   - **PLAYER branch:**
     1. the session must be `LOBBY` or `IN_PROGRESS`;
     2. `game_service.authorise_player` must pass (see `../models/CLAUDE.md` for who passes);
     3. the player is added to Redis, or marked connected again;
     4. joins `{code}` and `user:{id}`;
     5. `player_joined` goes to the host;
     6. the player gets `sync_state`, plus a late-join `new_question` if a question is open.
3. **`rejoin_room`:** the role is *inferred* (`host_user_id` or ADMIN means host). The host branch
   matches `join_room`, but the **player branch is not the same**:
   - if the player's Redis record exists, it is only marked connected again, and **the
     game-status check is skipped**. Only a missing record triggers `authorise_player` and a
     re-add;
   - **the host is not sent `player_joined`**, so after a `player_left` the host never learns the
     player came back;
   - **no late-join `new_question`** is pushed (see Gotcha 6).
4. **`disconnect`:**
   - **A host leaving an `IN_PROGRESS` game** (unless another host socket for the same session is
     still connected, for example a second tab; then nothing happens):
     1. an open question is auto-locked, its remaining time is saved, and the timer is cancelled;
     2. `host_disconnected` is broadcast;
     3. `_host_abandon_task` starts. If the host is not back within 300 s, `abandon_game` runs
        and `game_abandoned` is broadcast.
   - **A player leaving:** the player is marked `is_connected=False` (but **not** removed) and the
     host gets `player_left`.

## Walkthrough: one question, end to end

All of this is driven by the host pressing "next" (`host_advance`). `_on_host_advance_impl` first
cancels any running timer, then branches on `room_state.question_phase`:

1. **Start a question** (phase `None` = lobby, or `RESULTS`):
   - in the lobby, `game_service.start_game` sets MySQL and Redis to `IN_PROGRESS`. The gateway
     then **re-reads** `room:{code}` before adding the question IDs, so it doesn't save its
     pre-start copy over that status (see Gotcha 0);
   - Redis gets phase `QUESTION` with `question_locked=False`, and
     `state.set_current_question` writes `session:{id}:question` (question id, `started_at`,
     time limit, number, total);
   - `new_question` is broadcast and `_question_timer_task` starts.
2. **Players answer** (`on_submit_answer`):
   1. **checks:** phase is `QUESTION`, not locked, the `question_id` matches, not already answered
      (Redis set `session:{id}:answered:{qid}`), the session is `IN_PROGRESS`, and the shape is
      valid (multi_select only);
   2. **scoring:** `game_service.record_answer` scores the answer, inserts a `SessionScore`
      (flushed; committed when `_db()` exits), and updates the Redis score, answered set and
      answer distribution;
   3. **replies:** `answer_received` goes to the player and `answer_status` to the host. If
      everyone has answered, the timer is cancelled and the host gets `answer_phase_ended` with
      `allAnswered`.
3. **Time runs out.** The timer task sends `answer_phase_ended` to the host, waits 0.5 s, then sets
   `question_locked` and broadcasts `question_locked`.
4. **Show results** (phase `QUESTION` → `RESULTS`, on the host's next `host_advance`):
   - the gateway builds `_answer_reveal`, the Redis answer distribution, the MySQL leaderboard,
     and this question's scores;
   - it emits the host `question_results`, then one personal `question_results` per player.
5. **Repeat steps 1–4.** When there is no next question, `game_service.complete_game` sets
   MySQL `COMPLETED`, the host `game_over` and one personal `game_over` per player are sent, and
   the Redis phase and status become `COMPLETED`.

**Lock and unlock (`host_lock_question`).**
- Locking stores the remaining seconds and cancels the timer.
- Unlocking rewrites `started_at` to a **virtual start**, `now - (limit - remaining)`, so that a
  later lock computes the remaining time correctly, then starts a new timer for `remaining`.
- A host disconnect uses the same mechanism, flagged with `question_locked_by_disconnect`, and
  `_auto_unlock_for_host` resumes the question when the host rejoins.
- An unlock after the timer has already auto-locked the question stores 0 s remaining, so **no new
  timer starts** (Gotcha 4b).

```mermaid
sequenceDiagram
    participant H as Host
    participant G as gateway.py
    participant S as services (game/state)
    participant P as Player
    H->>G: host_advance
    G->>S: start_game / set_current_question
    G-->>H: new_question (room {code})
    G-->>P: new_question (room {code})
    Note over G: _question_timer_task started
    P->>G: submit_answer
    G->>S: record_answer (score, SessionScore, Redis)
    G-->>P: answer_received
    G-->>H: answer_status
    Note over G: timer expires or all answered
    G-->>H: answer_phase_ended
    G-->>H: question_locked (+0.5 s, timer path, room {code})
    G-->>P: question_locked (+0.5 s, timer path, room {code})
    H->>G: host_advance
    G->>S: leaderboard, answer distribution
    G-->>H: question_results (host shape)
    G-->>P: question_results (personal, room user:{id})
    Note over H,P: ...repeat per question, then game_over
```

## Where state lives

| In-process memory (`gateway.py`) | Redis (`state_service`) | MySQL (`../models/`) |
|---|---|---|
| `_sid_ctx`: which socket is which user, role and room | `room:{code}`: status, phase, question index and IDs, lock flag, paused remaining time | `GameSession.status`: `LOBBY`, `IN_PROGRESS`, `COMPLETED` or `ABANDONED` |
| `_timer_tasks`: the running question timer | `session:{id}:question`: current question and `started_at` | `SessionScore`: one row per answer |
| `_abandon_tasks`: the host-abandon countdown | `session:{id}:players` / `:player:{uid}`: name, score, connected flag | `Question`: loaded per question |
| | `session:{id}:answered:{qid}`: who answered | |
| | `session:{id}:dist:{qid}`: the answer distribution | |
| | `session:{id}:draft:{qid}`: `image_labeling` boards not yet scored (2 h TTL) | |

**The fields in `room:{code}`:**
- written by `game_service.create_room`: `session_id`, `game_id`, `course_id`, `host_user_id`,
  `status`, `created_at`;
- added by the gateway: `question_ids`, `question_index`, `question_phase`, `question_locked`,
  `timer_remaining_seconds`, `question_locked_by_disconnect`, `host_sid`.

Every update is a read-modify-write of this one JSON blob. A stale copy saved after another
function has written the blob silently undoes that write, which is exactly what caused Gotcha 0.

**Lifetimes and commits:**
- **Only `room:{code}` expires.** It has `ROOM_TTL` = 90 minutes, set on every write and
  refreshed by `refresh_room_ttl` on activity.
- The `session:*` keys have **no TTL**. `complete_game` doesn't delete them; only
  `abandon_game`, the HTTP `delete_session` and `game_service.delete_game` (which wipes every
  session of the game, so a deleted game's finished rooms stop counting toward `MAX_ROOMS`) call
  `delete_room_state`. So a completed game that still exists leaves `session:*` keys in Redis.
- Commits: answers are flushed and then committed when the handler's `_db()` block exits.
  `start_game` and `complete_game` **commit immediately**.

In-process state is **lost on restart and not shared between processes**. Redis is the live game.
MySQL is the permanent record.

## `image_labeling` (T7): drafts and finalize

The board on the player's device is the answer (`docs/plans/image-labeling.md`):
- `update_placements` keeps a draft per player in Redis (see the event table);
- **"I'm done"** is `submit_answer` with a shape check (`_placements_valid`), the server's
  answer time (`_question_elapsed_ms`, never the client's), and claim-first through
  `mark_answered`; if scoring fails the claim is undone and the error re-raised;
- **QUESTION → RESULTS** runs `_finalize_drafts` **before** the reveal and leaderboard: it locks
  the question, then scores each remaining draft in its own savepoint (a failure undoes only that
  player's claim and logs `draft_finalize_failed`), then deletes the drafts;
- the host's "N / M answered" counts Done only; drafts are scored at results.

## `numeric_estimate` (T7): the submit path

`on_submit_answer` handles `numeric_estimate` in four steps (rules in
`schemas/numeric_estimate.py`, plan in `docs/plans/numeric-estimate.md`):
1. **Check** (both gradings): `numeric_estimate.check_answer(config, answer_data)` returns the
   normalised answer `{"value": v}` or an error. A non-dict `answer_data`, a `value` that is not a
   finite number in `[min, max]` (booleans, `NaN` and strings included), and a question whose
   stored `min`/`max` are malformed (`"This question is misconfigured"`) are refused with an
   `error` event, nothing is claimed, and the player may resubmit. The stored answer is exactly
   `{"value": v}`: nothing else the client sent is kept.
2. **Server clock**: `answer_time_ms` is replaced by `_question_elapsed_ms`, as for `image_labeling`.
3. **Claim first**: `mark_answered` returns whether this call added the player to the answered
   set; the loser gets `answer_received {alreadyAnswered: true}` and scores nothing. If
   `record_answer` raises, the claim is undone with `unmark_answered` and the error re-raised.
   Without this, 5 concurrent submits scored 4 times (found by a test).
4. The personal `question_results` adds `yourAnswerText` (the stored guess as display text, or
   `null`), which survives a page reload.

An absurdly large integer never reaches the handler: the socket.io library refuses it while
decoding the packet (`Integer is too large`), logs it and sends no reply. Over HTTP the same value
is a clean 422.

## Adding a question type (T7): touchpoints here

The data shapes are decided in the T7/T8 design docs. This list is only where the gateway has to
change:
1. **`_question_payload`.** Decide whether the type needs extra client fields; fill_in_the_blank
   adds `editDistance`. Never send `answer_data` itself. Images (T8) would travel inside `config`
   or a new field.
2. **`_answer_reveal`.** Add a branch. An unknown type returns `{}`, so the results screen shows
   no answer.
3. **`on_submit_answer`.** Add a **shape check** for the new answer, the way multi_select does
   (types and bounds). Today every other type reaches scoring unchecked, and a canvas answer
   (coordinates or drawing data) is exactly the kind of payload that needs bounds checks.
4. Outside this folder:
   - `game_service.calculate_score`;
   - `record_answer`, where you decide **how an answer maps to an answer-distribution key**,
     because the host's results chart is built from those keys;
   - the summary functions;
   - the **fourth** `_answer_reveal` copy, in `../services/report_service.py`;
   - the player and host `GameLayout` and question pages.

Constraints for the new answer check (the coordinate or answer format itself is decided in the T7
design doc):
- reject `bool` explicitly (Python's `bool` passes an `int` check);
- reject NaN and infinity in numeric fields;
- bounds-check against the question's `config`.

## How it fits in

- **Parent:** `backend/app/`. `../main.py` imports `sio` and wraps it with the FastAPI app into
  `asgi_app`.
- **Calls:** `../services/game_service.py` (sessions, `authorise_player`, `record_answer`,
  leaderboard, summaries) and `../services/state_service.py` (all Redis). See
  `../services/CLAUDE.md`.
- **Auth:** `middleware.py` here, a copy of `../common/dependencies.py` (see `../common/CLAUDE.md`).
- **Data:** `../models/CLAUDE.md` (tables, and who `authorise_player` admits).
- **Clients:** `frontend/host/src/pages/game/GameLayout.tsx` and
  `frontend/player/src/pages/game/GameLayout.tsx` open the socket and handle these events.

## Gotchas

All of these come from reading the code. The races are *read, not reproduced*.

**Fixed bug (kept as a warning)**

0. **The Redis status used to revert to `LOBBY` after the game started (fixed).**
   - **What happened:** `_on_host_advance_impl` read `room_state`, called
     `game_service.start_game` (which writes `status: "IN_PROGRESS"` to Redis itself), then saved
     its stale copy, putting the status back to `"LOBBY"`.
   - **Effects:** `disconnect`'s host branch never ran (no auto-lock, no `host_disconnected`, no
     abandon), and the ping reported `LOBBY` mid-game.
   - **The fix:** the gateway re-reads `room_state` right after `start_game`.
   - **Tests:** `tests/integration/test_host_disconnect.py` covers host disconnect and reconnect,
     and the two-tab case.
   - **The lesson for new code:** any service call that writes `room:{code}` itself must be
     followed by a re-read before the gateway saves its own copy.

**Correctness and security**
1. **An answer can be scored twice** (every type except `image_labeling` and `numeric_estimate`, which claim first:
   its "I'm done" path and the results-time finalize both `SADD` before scoring, and only the
   caller that added the member scores).
   - `on_submit_answer` checks `has_answered` and then awaits several DB and Redis calls.
   - Only after that does `record_answer` call `update_player_score`, and *after that*
     `mark_answered`.
   - So two quick submits from the same player can both pass the check, producing two
     `SessionScore` rows and a doubled Redis score.
   - No DB unique constraint stops it (see `../models/CLAUDE.md`).
   - **Fix hint:** `mark_answered` is a Redis `SADD`, and SADD returns 1 only for a newly added
     member. "Claim first" (SADD before scoring, and continue only on 1) makes the check atomic.
   - A unique constraint on (`session_id`, `user_id`, `question_id`), added through a migration
     in `../migrations/versions/`, would be the DB backstop.
2. **Any ADMIN can act as host in any room.**
   - `join_room` with `role: "HOST"` accepts the session's `host_user_id` **or** any ADMIN.
   - `rejoin_room` *decides* "host" the same way, so an admin who joined as a player and
     reconnects via `rejoin_room` comes back as the host.
3. **The connection rate limit trusts a client-controlled header.**
   - `_client_ip` reads `X-Forwarded-For` first. Unless nginx overwrites that header, a client
     can put a different value on each connection and dodge the per-IP limit.
   - The limit is also off in development and skipped when Redis is down.
4. **The server never enforces a deadline on answers.**
   - `on_submit_answer` only checks the lock flag.
   - The auto-lock comes 0.5 s after the timer, and a host's unlock reopens the question.
   - `answer_time_ms` comes from the client and isn't checked.

   4b. **Unlocking a timed-out question reopens it with no timer.** The timer's auto-lock stores
   `timer_remaining_seconds = 0`. If the host then unlocks, `remaining` is 0, so no timer task
   starts, and the question stays open until the host advances or locks it again.
5. **Redis is updated before the MySQL commit.**
   - `record_answer` updates the Redis score, answered set and answer distribution, then only
     flushes the `SessionScore`.
   - **Fixed (`fix/commit-timing`):** `on_submit_answer` now commits right after `record_answer`,
     *before* emitting `answer_received`, `answer_status` or `answer_phase_ended`. Before that,
     a host who advanced as soon as the last answer arrived got results without that row
     (`tests/integration/test_commit_timing.py`). The single commit sits **after** the
     `image_labeling`/other-types scoring branch, so it covers both. (It was lost once, when the
     `gateway.py` conflict between `fix/commit-timing` and `feat/image-labeling-backend` was
     resolved, and restored in `fix/restore-submit-answer-commit`; the test above catches a
     repeat.)
   - Still true: if that commit fails, **Redis and MySQL disagree** (the live score and the
     "answered" mark stay, but the score row is gone).
   - `docs/realtime.md` says the answer is written "immediately": it is flushed, then committed
     before the player is notified.

**Reconnects and state**
6. **A player's `sync_state` has no question content.** It sends the raw Redis record (IDs and
   times only). The host's version sends the full payload.
   - `join_room` pushes a late-join `new_question` only if the question is open, unlocked and
     unanswered.
   - `rejoin_room` never pushes one.

   So a reconnecting player may have no question to show.
7. **Late joiners get extra time.** Their remaining time is computed in whole seconds with a
   **minimum of 5 s**, so a late joiner can be shown more time than the server timer actually has
   left.
8. **Disconnected players still count.** They stay in the players set, so `all_players_answered`
   waits for them and `totalPlayers` includes them.
9. **Timers and socket mappings exist in one process only.**
   - `_sid_ctx`, `_timer_tasks` and `_abandon_tasks` are per-process.
   - `AsyncRedisManager` spreads *emits* across processes, but not these.
   - With more than one backend instance, a lock or advance handled by another process can't
     cancel this process's timer.
10. **Abandon edge cases.**
    - Only an `IN_PROGRESS` game is ever abandoned. A `LOBBY` room never is.
    - `abandon_game` deletes **all** of the room's Redis keys (`delete_room_state`).
    - **Two host tabs (guarded):** `disconnect` skips the lock and the countdown while another
      socket in `_sid_ctx` is still HOST for the same session. This check only sees **this
      process's** sockets (Gotcha 9), so with several backend instances, a host tab on another
      process would be missed.
    - **Countdown bookkeeping (fixed):** `_host_abandon_task` removes only its own
      `_abandon_tasks` entry, and `disconnect` cancels any previous countdown before starting a
      new one.

**Error handling**
11. **Errors go only to the sender**, via `_emit_error` (`error {message}`, often `str(exc)` from
    a service).
    - A wrong-role or unknown sender gets **no response at all**.
    - Only `host_advance` and `host_lock_question` wrap their bodies in a catch-all `try/except`.
    - An unexpected exception in join, rejoin or submit escapes, and the client hears nothing.
12. **`host_advance` after game over silently does nothing.** Phase `COMPLETED` matches no branch,
    and no error is sent.

**Protocol shape**
13. **The ⚠ events above carry different payloads depending on the receiver.** A client must not
    assume one shape per event name. This is especially true for `question_results` and
    `game_over`, which use different keys for the host and players.

**Minor**
14. These don't affect behaviour:
    - `socket_app` in `gateway.py` is never used (`main.py` builds its own ASGI app);
    - the host `sync_state` code is copied between join and rejoin;
    - some imports are inside functions (see the MissingGreenlet comment);
    - `create_task` and `ensure_future` are both used.
