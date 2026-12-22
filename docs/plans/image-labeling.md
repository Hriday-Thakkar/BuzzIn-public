# Image Labeling Question Type (T7, canvas)

Owner: Partner 2 (amiah). Status: design, not yet implemented. Requirements: `instructions.md` §T7
(two new question types, one canvas-based; one classroom, one party). This is the **canvas** type and
the **classroom** type; Partner 1 builds the other, party, type. It builds on the T8 image design
`docs/plans/image-support.md` (MR !18), in particular its §10 "Canvas Placement" contract and its
image library.

> **Note for implementers:** the context docs for `backend/app/routers/` and
> `backend/app/services/` lag the code after T4 (question CRUD and import live in
> `services/game_service.py`, not `routers/admin.py`). Line numbers below were checked on
> `main` at `8554b5a` and are hints, not contracts. Trust the code.

## Problem

T7 asks for a question type where the player interacts through an HTML canvas. The subject is a
classroom one: **"Label the parts of the human heart."** The player sees a diagram with numbered
spots and a set of labels, and puts each label on its spot. That's how anatomy, geography,
circuits or code-reading are actually quizzed: the knowledge is *where things are*. Each correct
placement earns credit.

The type must be general, not biology-specific: any image, any labels. It must also fit the
existing architecture, which has no canvas, SVG or drag code anywhere today (every "canvas" match in
the repo is the Canvas LMS gradebook export).

## Technical Plan

### Summary of decisions

| Decision | Choice |
|---|---|
| Type name | `image_labeling` |
| Spots | The author places **2–6 marked, numbered spots** on an image; players don't hunt for locations |
| Labels | One correct label per spot, plus optional **distractors**; **at most 8 labels** in total; text ≤ 40 characters |
| Answer | `{"placements": {spot_id: label_id}}`; partial answers allowed. **The board on the device is the answer:** every change is synced to the server as a **draft**, and there's **no Submit button**. An optional **"I'm done"** locks the board in early |
| Scoring | ACCURACY: `points_value × correct_spots / n_spots` (partial credit; a full board scores exactly `points_value`); `is_correct` only if every spot is right. COMPLETENESS: full points for at least one valid placement |
| Verdict shown to players | **Correct** (all right) / **Partly correct (k of n)** / **Incorrect** (none right) |
| Distractors | Belong on no spot; no penalty beyond making that spot wrong |
| Player interaction | A `<canvas>` with the image and numbered markers, plus a tray of label chips. **Tap a chip then a spot, or drag**, sharing one hit-test |
| Timeout | Nothing to auto-submit: when results start, the server scores each player's **last synced draft** |
| Projector during the question | Image + numbered spots, plus the existing prompt, timer and answered count. **No label list** |
| Host results | Each spot shows its correct label and the % of players who got it; tap or hover shows the top labels placed there |
| Prompt on phones | No (projector only, like other types) |
| T8 prompt image | **Not allowed** on this type |
| Timer | The existing per-question `time_limit_seconds`; the editor defaults this type to **60 s**, and validation requires **≥ 20 s** |
| Schema | **No migration** (proof in "Persistence") |

### Data model (in `Question.config` and `Question.answer_data`)

**`config` is public:** `_question_payload` (`backend/app/websocket/gateway.py`) broadcasts it
verbatim to every player, guests included. So it carries nothing that reveals the answer:

```text
config = {
  "canvas_image_id":  "<lowercase uuid>",          # T8 image; required
  "canvas_image_alt": "<1–255 chars>",             # required (T8 alt_key)
  "spots":  [ {"id": "<sid>", "x": 0.42, "y": 0.31}, ... ],   # 2–6; shown numbered 1..n in array order
  "labels": [ {"id": "<lid>", "text": "Aorta"}, ... ]         # n_spots..8; real + distractors, SHUFFLED
}
answer_data = { "correct": { "<sid>": "<lid>", ... } }        # private; every spot → a distinct real label
```

- `x`, `y` are normalized to the image's stored width and height, origin top-left (T8 §10).
- **IDs** match `^[a-z0-9]{6,12}$`. The editor generates them as **8 random lowercase
  alphanumerics** (`crypto.getRandomValues`); the validator also accepts 6–12 for hand-written
  imports
  when a spot or label is created, and **keeps them stable across edits**. That way the placements
  stored in `SessionScore.answer_data` for sessions already played still match the question.
  Server-side re-keying was rejected for exactly that reason.
- **The label order in `config` is shuffled by the server on every save** (create, update and
  import), with `random.SystemRandom().shuffle`. If labels were stored in spot order, or had
  predictable IDs, the mapping would leak through `new_question` to anyone reading the socket
  traffic. Accepted residual risk: a hand-written import file with meaningful IDs only leaks its
  own author's answer.
- Labels not in `answer_data.correct` are distractors.
- **Player answer** (`SessionScore.answer_data`, stored raw): `{"placements": {sid: lid}}`.
  - It may be partial (unplaced spots are wrong);
  - each spot holds at most one label;
  - each label is used at most once.

**Registering the image key** (in T8's `backend/app/schemas/image_refs.py`):

```text
"canvas_image_id": ImageKeySpec(kind "single", allowed_types {"image_labeling"},
                                locks_dimensions True, alt_key "canvas_image_alt")
```

That gives this type, for free:
- T8's reference checks (exists, same course);
- the delete-blocked-while-referenced rule;
- export/import v2 remapping;
- the replace rule that refuses an aspect-ratio change, which would move the spots.

### Persistence (proof that no migration is needed)

- `questions.type` is `String(50)` with no enum (`backend/app/models/game.py`), so the new value
  needs no schema change.
- `questions.config` and `questions.answer_data` are `JSON NOT NULL`, which holds the nested
  structures above.
- `session_scores.answer_data` is `JSON` (nullable, migration 002), which holds `placements`.
- The image lives in T8's `images` table (T8 migration 005), which isn't part of this type.
- **Therefore `image_labeling` adds no migration,** provided T8 MR A has landed.

### Validation

**`QuestionCreate.validate_structure`** (`backend/app/schemas/admin.py`), for
`type == "image_labeling"`:
1. Add `image_labeling` to the `type` regex in **both** `QuestionCreate` and `QuestionUpdate`.
2. `config` has exactly the keys `canvas_image_id`, `canvas_image_alt`, `spots` and `labels`. The
   T8 rules cover the image ID format and the alt. **`canvas_image_id` must be a non-null image ID
   on this type**: `null` or absent gives 422. T8 allows `null` for optional image keys, but this
   one is required. `prompt_image_id` and `option_image_ids` are
   rejected on this type.
3. **Spots:** a list of 2–6 objects with exactly the keys `id`, `x`, `y`.
   - `id` matches the ID regex, and IDs are unique.
   - `x` and `y` are numbers, **not `bool`**, finite, in [0, 1].
4. **Labels:** a list of `n_spots`–8 objects with exactly the keys `id`, `text`.
   - `id` matches the ID regex, and IDs are unique and distinct from all spot IDs.
   - `text` is a `str`, non-empty after `strip()`, ≤ 40 characters, unique case-insensitively
     after `strip()` (two identical labels would make placements ambiguous).
5. `answer_data` has exactly the key `correct`: a dict whose keys are **exactly** the set of spot
   IDs, and whose values are distinct label IDs.
6. `time_limit_seconds ≥ 20` for this type.
7. Under COMPLETENESS, `answer_data.correct` is still required, because results still show the
   intended answer.

**Service-layer rule (`game_service.create_question`/`update_question`, and the import path).**
Spots must be at least **0.04 apart in image-width units**, aspect-corrected:
`sqrt(dx² + (dy·h/w)²) ≥ 0.04`. This needs the image's stored `width`/`height`, which the schema
can't read. **Where the dimensions come from, per path:**
- **create and update:** a new small query, **`image_service.get_dimensions(db, image_id) ->
  (width, height)`** (selects only those two columns), called with `canvas_image_id` right after
  T8's `assert_images_usable` has confirmed the ID is usable. T8's `assert_images_usable` is
  raise-only and returns no rows, and it isn't changed. If the row doesn't exist, `get_dimensions`
  raises **`InvalidReferenceError` (422)** "image no longer exists; choose a new image", never a
  `None` unpack (a 500).
  - **On update, run the spacing check only when `spots` or `canvas_image_id` differ from the
    stored config** (this mirrors T8's "check only new IDs"). Otherwise an unrelated edit, such as
    a time-limit change, would fail when the stored image row is gone (the accepted delete race),
    or when a same-ratio replace shifted the dimensions by under 1%. Accepted: a stored question
    whose spots are somehow too close stays editable without being forced to fix them; create
    always checked it;
- **import:** the dimensions `validate_and_normalize` computed for that bundle image (T8 §13 import
  step 2), since the row doesn't exist yet when questions are validated.

A violation raises `fastapi.exceptions.RequestValidationError` (the same 422 `VALIDATION_ERROR`
body as the schema rules), naming the two spot numbers that are too close. Why 0.04: on a phone the
image is about 360 CSS px wide, so 0.04 ≈ 14 px between spot centres. Closer spots can't be told
apart by a finger.

**Type changes into or out of `image_labeling` (D4).** A question changed from, e.g.,
`fill_in_the_blank` would carry keys this type rejects (`maxLength`, `prompt_image_id`). So:
- in T8's `backend/app/schemas/image_refs.py`, **`prompt_image_id.allowed_types` becomes every
  type except `image_labeling`**;
- a new per-type map in the same module, `CONFIG_KEYS_BY_TYPE`, lists the config keys each type
  uses:
  - `multiple_choice` / `multi_select`: `options`, `option_image_ids`, plus the prompt image keys;
  - `fill_in_the_blank`: `maxLength`, plus the prompt image keys;
  - `true_false`: the prompt image keys;
  - `image_labeling`: `canvas_image_id`, `canvas_image_alt`, `spots`, `labels`.

T8 §12's editor type-change rule is extended: on a type change, the editor first removes **every**
config key not in `CONFIG_KEYS_BY_TYPE[new_type]` (image keys and their `alt_key`s included), then
spreads and sets as usual. **On the server, the foreign-key rejection applies only to
`image_labeling`:** its `validate_structure` branch rejects any config key outside
`CONFIG_KEYS_BY_TYPE["image_labeling"]`. Existing types keep today's acceptance of extra keys
(apart from T8's image-key rules). With T8's update re-validation, a stricter rule for every type
would make any stored question that carries a stray key fail every later edit. The sample games are
clean, but existing database rows haven't been checked. **This changes T8's registry:** it must be carried by MR !18 or
T8 MR A and reviewed on the T8 side (see Dependencies).

**Updates** get the same validation through T8's prerequisite fix (`update_question` merges the
stored row and re-runs `QuestionCreate`; T8 §13). **This type must not ship before that fix**: with
today's unvalidated `PUT`, a broken labeling question would crash scoring or the results UI.

### Answer submission (gateway): server-held drafts plus optional "I'm done"

**The board on the device is the answer.** There's no Submit button. The player's board is synced
to the server on every change and held as a **draft**; when results start, the server scores each
player's last draft. An optional **"I'm done"** scores the board immediately and lets the question
end early when everyone is done, as for other types.

**Shape check** (one helper, used by both events below). It returns whether a payload is valid:
- `answer_data` is a dict with exactly the key `placements`, which is a dict;
- `len(placements)` ≤ number of spots;
- every key is a spot ID in `question.config.spots`;
- every value is a `str` label ID in `question.config.labels`;
- the values are unique.

`submit_answer` additionally requires `len(placements) ≥ 1`. An empty board isn't an answer, and
`calculate_score` gives COMPLETENESS questions full points for any non-empty dict.
`update_placements` allows an empty board (the player cleared it).

**1. `update_placements` (new client → server event).**
- Add `UPDATE_PLACEMENTS = "update_placements"` to `backend/app/websocket/events.py`.
- **Payload:** `{question_id, placements}`, the **whole board**.
- **When it's sent:** the player sends it after every discrete change (a drop, a removal, a swap).
  A drag in progress sends nothing. There's no debounce, because changes are taps, not a stream.
  The last board sent must win. Socket.io *delivers* one connection's messages in order, but
  python-socketio runs each event handler as its own task (`async_handlers=True`), and this
  handler awaits several Redis/DB calls before writing, so two quick taps can be *processed* out
  of order and store the older board (found in MR 1's review: 5 of 10 rapid bursts). So
  **`on_update_placements` takes a per-player `asyncio.Lock`** (keyed by session and user, so a
  reconnected socket shares it) **as its first await**. Handler tasks start in arrival order and
  lock waiters are served first-in-first-out, so writes happen in send order. The lock is
  in-process, matching the existing single-backend-process assumption (timers); a multi-process
  deployment would need a client sequence number checked atomically in Redis instead.
- **Handler: new `on_update_placements` in `gateway.py`.** It acts only if **all** of these hold:
  - the sender's role is PLAYER;
  - the room phase is `QUESTION`;
  - the question is **not locked**;
  - `question_id` matches the current question;
  - the session is `IN_PROGRESS`;
  - `question.type == "image_labeling"`;
  - the player isn't already answered (`has_answered`);
  - the shape check passes (empty allowed).
- **Rejections are silent:** log at debug or warning, and **never `_emit_error`**, because a socket
  `error` replaces the whole player screen (player `GameLayout.tsx`, ~l.163). Routine rejections
  (locked, wrong phase, already done) are normal at the lock. Shape-invalid ones can only come from
  a modified client.
- **Storage:** Redis hash `session:{id}:draft:{qid}`, field = `user_id`, value = JSON
  `{"placements": {...}, "elapsed_ms": <int>, "updated_at": "<UTC ISO>"}`. An empty board
  **deletes** the field. There's no reply.
  - **`elapsed_ms`** is computed **when the draft is written**: `now − current_question.started_at`
    in ms, clamped to [0, `time_limit_seconds` × 1000]. It's measured against the *current*
    `started_at`, which an unlock rewrites to a virtual start (`now − (limit − remaining)`,
    `gateway.py` ~l.256 and ~l.1284). Drafts are only written while the question is unlocked, so
    `elapsed_ms` is always question time, and a pause can't make it negative. Computing it at
    finalize (`updated_at − started_at`) would go negative after a pause and unlock. `updated_at`
    is kept for debugging only.
  - Every write also **refreshes a 2-hour TTL** on the hash (`EXPIRE`). A write that races past
    finalize's `delete_drafts` then expires on its own, instead of lingering forever: completed
    games never call `delete_room_state`.
  - New `state_service` helpers: `set_draft`, `delete_draft_field`, `get_draft`,
    `get_all_drafts`, `delete_drafts`.
- Add the key to the namespace comment at the top of `backend/app/services/state_service.py`
  (l.5–10), and to `delete_room_state` (l.79) as pattern `session:{session_id}:draft:*`. That way
  abandoning a game (`abandon_game`) and deleting a session (HTTP `delete_session`) remove drafts
  too.

**2. "I'm done" = the existing `submit_answer`,** with `{placements}` (non-empty), plus a
**claim-first** step for this type:
- After the existing checks (phase, not locked, ID match, session) and the shape check,
  `on_submit_answer` calls **`state.mark_answered`** before scoring. If it returns **False** (the
  player was already claimed), it replies `answer_received {alreadyAnswered: true}` and stops.
  Otherwise it calls `record_answer`, and **deletes the player's draft field**. **If
  `record_answer` raises after a successful claim**, the handler removes the member again
  (`SREM` on the answered set) and re-raises. Otherwise the player would be marked answered with
  no score, and finalize would skip their draft. (Finalize also undoes the claim per player, but
  continues instead of re-raising; see step 3.)
- **Answer time for Done:** for this type, `on_submit_answer` **ignores the client's
  `answer_time_ms`**, which restarts from the page mount after a reload. It uses the same
  server-side formula as drafts instead: `now − current_question.started_at` in ms, clamped to
  [0, `time_limit_seconds` × 1000].
- Then it continues as today: `answer_received` to the player (→ `/feedback`), `answer_status` to
  the host, and the early end via `answer_phase_ended {allAnswered}` once every player is done.
- **`state_service.mark_answered` must return whether this call added the user**: today it returns
  `None` (a bare `SADD`, `state_service.py` l.195). Change it to `return bool(await
  redis.sadd(...))`. Existing callers ignore the return value, so this is backward-compatible.
- **Why claim first:** without it, a "Done" that passed the earlier `has_answered` check and a
  results-time finalize could both score the same player. Whichever claims first scores. Other
  types keep today's check-then-score order (websocket gotcha 1); changing them is out of scope.

**3. Finalize drafts at results.** In `_on_host_advance_impl`'s `QUESTION → RESULTS` branch,
**before** it builds the reveal, the distribution and the leaderboard, for
`question.type == "image_labeling"`, in the same `_db()` block, **in this order**:

```text
room_state["question_locked"] = True          # 1. stop new drafts first: on_update_placements refuses while locked
set_room_state(room_code, room_state)          #    (written before reading drafts; the host may press
                                               #     "Show Results" while the question is still unlocked)
for user_id, draft in get_all_drafts(session_id, qid):      # 2. read
    if not mark_answered(session_id, qid, user_id):         #    claimed already (pressed Done) → skip
        continue
    try:
        async with db.begin_nested():                        #    one SAVEPOINT per player
            record_answer(answer_data={"placements": draft.placements},
                          answer_time_ms=draft.elapsed_ms)   #    server-measured at write time
    except Exception:
        srem answered(session_id, qid, user_id)              #    undo this player's claim
        logger.error("draft_finalize_failed", session_id=..., question_id=qid, user_id=user_id,
                     exc_info=True)
        continue                                             #    the other players are still scored
delete_drafts(session_id, qid)                               # 3. delete
```

**Why a savepoint per player:** all players are scored in one `_db()` transaction. Re-raising on
the first failure would roll back every earlier player's `SessionScore` row, while their claims and
their Redis scores (`record_answer` updates Redis after the flush) remained. On the host's retry
they would then be skipped as already answered, with no row at all. With a savepoint, a failure
rolls back only that player's row and claim. Results still go out, and the failed player is simply
unscored.
- **Accepted:** if the failure happens after `record_answer` already updated that player's Redis
  score, that Redis score stays (the existing websocket gotcha 5).
- **Accepted:** continuing past a failure could hide a database outage as "some players unscored".
  That's why it's an `error`-level log, and the host summary shows the lower `totalAnswered`.

The **Done** path keeps its single-player rule: undo the claim and re-raise.

The existing code later pops `question_locked` and sets `question_phase = "RESULTS"`, as today.
**Accepted race:** an `update_placements` that passed its locked check just before step 1 can write
after step 2's read. That last change isn't scored, and if it lands after step 3 its hash is
removed by the 2-hour TTL. The window is the time between one Redis read and one write.

Players with no draft (or an empty one) get no score row, like a player who never answers any
other question.

**4. Reconnect.** The late-join `new_question` the gateway sends to a single reconnecting socket
(~l.641) gains `draftPlacements` (that user's stored board, or `{}`) for this type.
- **Fresh mount** (page reload): the board starts from `draftPlacements`. Without this, a player
  who reloads sees an empty board, and their next drop would overwrite the saved draft.
- **Socket reconnect without a remount (the phone wins):** the page is still showing the same
  question, so the board keeps its **current** state and **immediately re-emits it**
  (triggered by a `useEffect` keyed on the `currentQuestion` object's identity while its
  `questionId` is unchanged, since a late-join `new_question` replaces the object) with
  `update_placements`. Changes made while offline may have been buffered and flushed before the
  server re-registered the socket, and then silently rejected; the re-emit makes the server draft
  match what the player sees. The re-emit is refused like any update if the question locked
  meanwhile, so offline changes count only if the phone is back before the lock.
- **`lastAnswerData`:** the player `new_question` handler resets it to `null` today (`GameLayout.tsx`
  ~l.118). For `image_labeling` it is instead set to `{placements: draftPlacements}` when
  `draftPlacements` is non-empty, so the results ✓/✗ still work after a rejoin. The board's own
  re-emit then updates it again.
- **Reload while locked or paused:** the server sends a late-join `new_question` only for an open,
  **unlocked** question (`gateway.py` ~l.624; websocket gotcha 6). So a player who reloads during
  a pause, or after the timer lock, can't see their board until results arrive. **Their draft is
  still scored** at finalize.

**5. Host count.** "N / M answered" counts **players who pressed Done** (the existing answered set
and `answer_status`). No new event. Players who only placed labels are scored at results.

**What players see:**
- the board is editable until the lock;
- **on the lock** it's read-only and stays on `/question`. `question_locked` is the same event for
  a timeout and a pause, so the text depends on its `remainingSeconds` (the player `GameLayout`
  passes it to the page through context):
  - `0` (timer expired): "Time's up — your board was saved";
  - `> 0` (host pause or host disconnect): "Paused", and the board becomes editable again on
    `question_unlocked`;
- `lastAnswerData` is set to the last board sent, for the results ✓/✗;
- a host pause then unlock keeps the board editable and synced;
- pressing Done goes to `/feedback` as for other types.

**Accepted limits:**
- a change made within about one network round trip of the lock (about 100 ms) can arrive after
  it and be dropped. That's far better than losing the whole board;
- updates arriving while locked are refused, so a modified client can't edit after time is up.

### Scoring and distribution (`backend/app/services/game_service.py`)

**`calculate_score`**, a new branch:
- ACCURACY: `correct = count(placements[s] == answer_data.correct[s] for each spot s)`;
  `is_correct = (correct == n_spots)`; `points = points_value` **exactly** when `is_correct`
  (no float drift from `pv × n / n`), otherwise `points_value × correct / n_spots`. (The player
  verdict is computed from k alone, not from points; see Player UI.)
- COMPLETENESS: handled by the existing early return (any non-empty `answer_data` → full points).
  That's safe because `submit_answer` rejects empty or invalid placements first, and finalize only
  scores non-empty drafts that passed the shape check when stored.

**`record_answer`**, the distribution keys: for each `(sid, lid)` in `placements`, increment
`"<sid>:<lid>"` in Redis `session:{id}:dist:{qid}` (like `multi_select`, which increments one key
per selection). This gives, per spot, how many players placed each label there.

**Per-spot % correct**, for the host: `dist["<sid>:<correct lid>"] / totalAnswered`. The
denominator is **`totalAnswered`**: the players with a score row, whether they pressed Done or had
a draft finalized, as already sent in `question_results`. Players who placed nothing aren't
counted.

### Answer reveal and summaries (all four reveal copies, all three distribution copies)

Type logic is duplicated across the backend today, and has already drifted: the report and the
player `describeAnswer` have no `multi_select` branch, and neither does the integration test
engine. **Every one of these gets an `image_labeling` branch in the same MR:**

| Site | Change |
|---|---|
| `gateway.py` `_answer_reveal` (~l.137) | `{"type": "image_labeling", "correct": {sid: lid}}` (ACCURACY); under COMPLETENESS `{"type": "completeness", "correct": {sid: lid}}`: the type stays `completeness` (players keep the existing message) and **adds the mapping**, which the host results need to show the intended labels (decided 2026-10-04; the first version sent `{"type": "completeness"}` only, which made that host view impossible) |
| `game_service.get_player_question_summary` (~l.845) | Same reveal; the player's `placements` already come from `SessionScore.answer_data` |
| `game_service.get_host_question_summary` (~l.924) | Same reveal; the distribution is rebuilt from MySQL with the same `"sid:lid"` keys (one per placement) |
| `report_service._answer_reveal` (~l.46) | Same reveal |
| `report_service._extract_answer_key` (~l.71) | Returns **one key per answer** today. Change it to return a **list** of keys (one per placement here), and update its caller (~l.432) to increment each key. This also gives `multi_select` its missing branch with the same change |
| `report_service` rendering | A labeling section (see "Session report") |

The reveal is safe to send at results time. `config` already holds the label texts, so clients turn
IDs into names themselves.

**Edited questions and old placements.** Summaries and the report read historical
`SessionScore.answer_data` against the **current** question. If a spot or label was deleted after
a session was played, a stored placement can reference an ID that's no longer in `config`. **Every
consumer skips `sid` or `lid` values that aren't in the current config**: distribution counts,
per-spot %, ✓/✗ rendering and the report table. It never raises on them. Stable IDs (Data model)
keep the common case, an unchanged spot, intact.

### Player UI (`frontend/player`)

**New component `src/components/ImageLabelingBoard.tsx`**, used by `pages/game/QuestionPage.tsx`'s
new `image_labeling` branch. The page is one large component with an `if` per type, and an
unknown type falls through to "Unsupported question type." The page renders the board with
**`key={currentQuestion.questionId}`**. React Router keeps the same `/question` page mounted from
one question to the next, so without the key the previous question's board state would carry over.
The board's initial state is `currentQuestion.draftPlacements ?? {}` (see "Reconnect").
- **Canvas** (the T8 §10 contract):
  - draws `/api/images/{canvas_image_id}`, keeping its aspect ratio;
  - the drawing buffer is scaled by `devicePixelRatio`;
  - input is disabled until the image's `onload`;
  - a load failure shows "Image failed to load" and keeps input disabled.

  It draws numbered spot markers and each placed label as a short tag (the first ~12 characters)
  next to its marker. `touch-action: none` on the canvas stops the page scrolling during a drag.
- **Tray:** the unplaced labels as HTML `<button>` chips below the canvas, in `config.labels`
  order (already shuffled). Chips are real buttons, so text stays readable and the tray is
  accessible.
- **Interaction** (one hit-test, shared):
  - *tap-then-tap:* tap a chip (selected), then tap the canvas;
  - *drag:* pointer-down on a chip, move (a ghost chip follows the finger), pointer-up over the
    canvas;
  - **either way, the drop targets the spot whose centre is nearest the pointer, within 22 CSS
    px.** Otherwise nothing happens;
  - dropping on an occupied spot sends the old label back to the tray;
  - tapping a placed tag returns it to the tray.
- **Accessibility:** a row of buttons below the tray, so keyboard and screen-reader users never
  need the canvas:
  - when a chip is selected: "Place on spot N";
  - for each occupied spot: **"Remove <label> from spot N"** (the label's full text, so a
    screen-reader user knows what is on a spot the canvas can't describe), which returns it to the
    tray.

  The canvas has `aria-label = canvas_image_alt`.
- **Draft sync:** after **every discrete change** (place, remove, swap), the board emits
  `update_placements {question_id, placements}` with the whole board through a new
  `GameLayout.emitPlacements`. A drag in progress emits nothing. It also updates `lastAnswerData`
  in the game context to `{placements}`, so the results ✓/✗ work even without Done.
  **After a late-join `new_question` for the question already on screen** (a socket reconnect
  without a remount), the board keeps its state and re-emits it once (see "Reconnect": the phone
  wins).
- **"I'm done"** (no Submit button): enabled when ≥ 1 label is placed. It calls the existing
  `emitAnswer(questionId, {placements}, ms)`, and on `answer_received` the page goes to
  `/feedback` as for other types.
- **On lock:** the board becomes read-only and stays on `/question`, replacing the generic
  "Answers locked" message. The text depends on `question_locked`'s `remainingSeconds` (passed
  through the game context):
  - **`0`** (timer expired): **"Time's up — your board was saved"**;
  - **`> 0`** (host pause or host disconnect): **"Paused"**.

  On `question_unlocked` the board becomes editable again **and re-emits its current state once**
  with `update_placements`. During a pause there's no late-join `new_question`, so edits made
  offline before the pause would otherwise stay unsynced until the next change. The re-emit is
  cheap and idempotent.
- **Verdict (D3)** on Results and the recap, defined **from k alone** (k = correctly placed spots,
  n = number of spots):
  - **Correct** when k = n;
  - **Partly correct (k of n)** when 0 < k < n;
  - **Incorrect** when k = 0.

  k is computed client-side from **`yourAnswer.placements`** (see below), falling back to
  `lastAnswerData.placements`, and `answerReveal.correct`. Points
  aren't used for the verdict, so a question worth `points_value = 0` still gets the right verdict.
  Under COMPLETENESS, the existing completeness message is shown.
- **Results** (`pages/game/ResultsPage.tsx`): the board read-only, with ✓/✗ per spot and the
  correct label shown on the wrong spots. `describeAnswer` gains a branch (the verdict text).
- **Game over** (`pages/game/GameOverPage.tsx`): **`describePlayerAnswer` and
  `describeCorrectAnswer` gain a `config` argument.** They take only `options` today, and this
  type needs `spots` and `labels` to turn IDs into "1 Aorta, 2 …". Existing callers pass the
  question's `config` too. The verdict as on Results.
- **Types** (`src/types/game.ts`):
  - add `'image_labeling'` to the type union;
  - add `canvas_image_id`, `canvas_image_alt`, `spots` and `labels` to both config-type copies;
  - add `draftPlacements?: Record<string, string>` to the question payload type;
  - add `yourAnswer?: { placements: Record<string, string> } | null` to the personal results
    payload type.
- **`yourAnswer` in the personal `question_results` (server side).** The client's `lastAnswerData`
  doesn't survive a reload: after Done (on `/feedback`), while locked or paused, or when a phone
  browser evicts the tab. Without it, k = 0 and the player would see "Incorrect" while the server
  awarded points. So for `image_labeling`, the gateway's personal `question_results`
  (`gateway.py` ~l.903–916) gains **`yourAnswer`**: that player's stored
  `SessionScore.answer_data`, or `null` if they have no row. It comes from the existing
  per-question score query (~l.875), which selects `user_id, points_awarded` and gains
  `answer_data`. Results and the recap use `yourAnswer` first. Other types' payloads are unchanged.
- **Layout:** the `image_labeling` branch keeps the standard header used by the other types:
  "Question N of M" and the `TimerBar`, above the board.

### Host UI (`frontend/host`)

- **Question screen** (`pages/game/QuestionPage.tsx`):
  - the image with numbered spot markers, **no labels**, alongside the existing prompt, badges,
    timer bar and "N / M answered";
  - sized like T8's prompt image (about 45% of the viewport height);
  - hidden together with the prompt while locked.

  It's rendered as an `<img>` with absolutely positioned markers in percentages
  (`src/components/ImageSpots.tsx`), not a canvas. The host never interacts, and HTML markers stay
  crisp on a projector.
- **Results** (`pages/game/ResultsPage.tsx`): the same `ImageSpots` with, at each spot, its
  correct label and `% right`, computed from `answerDistribution` and **`totalAnswered`** (see
  "Scoring and distribution"). Tapping or
  hovering a spot shows its top 3 placed labels with counts. Under COMPLETENESS, it shows the
  intended labels without %.
- **Game over** (`pages/game/GameOverPage.tsx` `QuestionCard`): a small `ImageSpots` with per-spot
  % right.
- **Types:** as for the player (both config copies).

### Editor (Host `QuestionEditorPage`, after T4 MR3)

This lands in the Host app's `src/pages/QuestionEditorPage.tsx` (T4 MR3 ports the Admin editor
there), in a new section component, `src/components/ImageLabelingEditor.tsx`:
1. Pick the image with T8's `ImagePicker` (T8 MR C). The canvas alt text is required.
2. **Click the image to add a spot** (up to 6); drag a marker to move it; delete it with its row's
   ✕. Spots are numbered in list order.
3. For each spot, type its **correct label**.
4. Add or remove **distractor** labels, up to a total of 8 labels.
5. **Live checks** in the editor, mirroring the server:
   - spots too close (< 0.04, aspect-corrected) are highlighted;
   - duplicate or blank labels, and over 40 characters, are flagged.
6. **Preview as player:** renders the player board with the labels shuffled.
7. The time limit defaults to **60 s** for this type; the field rejects < 20.
8. **On save:** keep existing IDs and generate random ones for new spots and labels; build
   `config.spots`, `config.labels` (any order; the server shuffles) and `answer_data.correct`.
   **A newly generated ID is checked against every existing spot and label ID in the question and
   regenerated on a clash**, so spot and label IDs never collide (the validator rejects a clash).
   Follow T8's **save-from-stored-config** rule: spread the stored config, then overwrite only
   this editor's keys.
9. **Type change:** apply the D4 rule (Validation): remove every config key not in
   `CONFIG_KEYS_BY_TYPE[new_type]` before spreading. Changing to or from `image_labeling` never
   leaves foreign keys behind.

The editor's error messages go through T8's client error helper, so 422 detail lists are shown
readably.

### Session report (`backend/app/services/report_service.py`)

A labeling question renders:
- the image (embedded per T8: a downscaled WebP data URI) inside a relatively positioned
  container;
- an **SVG overlay** in percentage coordinates, with a numbered circle per spot and its `% right`;
- a table `Spot | Correct label | % right | Most common wrong label`.

All text goes through `_esc`. No Pillow work is needed beyond T8's existing embedding.

### Export / import

Mostly no type-specific work. `export_game_bundle` writes `type`, `config` and `answer_data`
verbatim, and T8's v2 bundle remaps `canvas_image_id`. Import re-validates through
`QuestionCreate`, runs the spacing check (with the bundle image's dimensions), and re-shuffles the
labels like any save.

**One exception: a dangling canvas image.** T8 exports a dangling image ID as `null` (and drops its
alt). That's fine for an optional prompt image, but for this type `canvas_image_id` is
**required**, so the resulting bundle would fail its own import. So `export_game_bundle` **refuses
to export** a game where an `image_labeling` question's `canvas_image_id` doesn't resolve, with 409
`ConflictError` "Question <n> (image labeling) uses an image that no longer exists; choose a new
image before exporting". A clear error now beats a bundle that can't be re-imported.

## Alternatives

- **Free placement** (no markers; a label scores if dropped inside a hidden region). It tests
  whether players know *where* a thing is, not just which name goes on which marker. Rejected:
  it's fiddly and unfair on small phones, and the scoring needs hidden regions and float
  tolerance. Marked spots are also the classic worksheet format ("label A–E on the diagram").
- **Ranking or text-to-text matching.** A simpler data model, but neither needs a canvas (a
  sortable list or two columns do it better), and neither uses T8's canvas image requirement.
- **Drawing the label chips inside the canvas.** Purer "canvas-only", but worse text rendering and
  much worse accessibility. The interaction (spots, placing, hit-testing, the drawn tags) is on the
  canvas; only the tray of choices is HTML.
- **Server-generated, re-keyed label IDs on every save.** Guarantees unpredictable IDs, but it
  breaks the link between already-played `SessionScore` placements and the question, so old
  reports and summaries would mismatch. Rejected for stable client-generated IDs plus a
  server-side shuffle.
- **Timeout handling: server-held drafts chosen.** Alternatives considered:
  - *A Submit button only* (today's model): a player who placed 4 of 5 labels but didn't press
    Submit scores 0;
  - *the phone auto-submits shortly before its own timer ends:* clock drift and manual host locks
    lose work;
  - *auto-submit when the lock arrives, with a 2-second server grace window* (the first version of
    this spec): whether the board arrives depends on the network, it shrinks under host
    auto-advance, and a rejected late submit would show a full-screen error.

  Drafts cost a new socket event and a Redis hash, but the answer no longer depends on any
  last-moment message.
- **Exact tap points and a heatmap for results.** Not needed, because answers are discrete
  (spot → label).
- **A per-type handler registry** (one module per type implementing reveal, distribution and
  scoring). It would remove the 7-way duplication that has already drifted, but it's a refactor of
  every existing type, out of T7's scope. Recorded under Risks as the follow-up.

## Detailed Implementation

**Dependencies:**
- **T8 MR A** (images table, `IMAGE_CONFIG_KEYS`, the `update_question` re-validation) must be
  merged first;
- **T8 registry change (D4).** `prompt_image_id.allowed_types` excludes `image_labeling`, and the
  new `CONFIG_KEYS_BY_TYPE` map plus the extended type-change rule belong in T8's
  `image_refs.py`. Record them in the T8 spec (MR !18) or carry them in T8 MR A, and have Partner 1
  review them on the T8 side;
- the **T4 MR3** Host editor and **T8 MR C**'s `ImagePicker` are needed for the editor MR.

**MR 1: backend** (`feat/image-labeling-backend`).
Files:
- `backend/app/schemas/admin.py` (regex and validator);
- `backend/app/schemas/image_refs.py`: register `canvas_image_id`; the D4 change to
  `prompt_image_id`; `CONFIG_KEYS_BY_TYPE`;
- `backend/app/services/game_service.py`:
  - `calculate_score` (exact full score), `record_answer`, both summaries (skip unknown IDs);
  - the spacing check in create/update/import (`image_service.get_dimensions` on create/update;
    bundle dimensions on import);
  - the label shuffle on save;
  - the dangling-canvas export refusal;
- `backend/app/services/state_service.py`:
  - `mark_answered` returns a bool;
  - the draft helpers;
  - the namespace comment;
  - `delete_room_state` deletes `draft:*`;
- `backend/app/websocket/events.py`: `UPDATE_PLACEMENTS`;
- `backend/app/websocket/gateway.py`:
  - `_answer_reveal`;
  - the shared shape check;
  - `on_update_placements` (silent rejections);
  - claim-first plus draft deletion in `on_submit_answer` for this type;
  - draft finalize in `_on_host_advance_impl`;
  - `draftPlacements` in the late-join `new_question`;
- `backend/app/services/report_service.py`: reveal, list-valued `_extract_answer_key` (with
  `multi_select`), rendering;
- `tests/integration/engine/scoring.py`: `QuestionSpec` gains an `image_labeling` variant,
  `compute_question_score`, `_build_reveal`;
- `tests/integration/scenarios/all_question_types.py` (and an `edge_cases.py` partial-answer
  case);
- `tests/integration/test_image_labeling.py` (new);
- `scripts/simulate_players.py`: an answer generator with random placements.

Tests (Docker stack):
- *Validation:*
  - spot count outside 2–6, labels outside n..8, a duplicate label (case-insensitive), a label over
    40 characters, a `bool`/NaN/out-of-range coordinate, `correct` missing a spot, repeating a
    label, or naming a distractor-only ID, spots closer than 0.04 (aspect-corrected),
    `time_limit_seconds` < 20, and a `prompt_image_id` on this type each give 422;
  - a valid question gives 201, and its stored `config.labels` order differs from the submitted
    order in at least one of 20 saves (shuffle).
- *Gateway (Done):* an unknown spot, an unknown label, a duplicate label, an empty `placements`, a
  list instead of a dict, extra keys, and a `bool` label each give an error emit, with no score
  row.
- *Scoring:* all correct gives exactly `points_value` and `is_correct`; 3 of 5 gives
  0.6 × points; a distractor on a spot makes that spot wrong; COMPLETENESS with one placement
  gives full points.
- *Drafts:*
  - a draft (no Done) is scored when the host advances to results, with a server-measured
    `answer_time_ms`;
  - an empty or cleared draft gets no score row;
  - an `update_placements` after Done is ignored (the score is unchanged);
  - `update_placements` while locked or in the wrong phase is ignored, and **no `error` event**
    reaches the player;
  - a shape-invalid draft is ignored silently;
  - **a Done/finalize race scores exactly once:** send Done and advance concurrently, and assert one
    `SessionScore` row;
  - abandoning the game (and `DELETE /game/sessions/{id}`) removes `session:{id}:draft:*`;
  - a player reconnecting mid-question gets `draftPlacements` equal to their last board in the
    late-join `new_question`;
  - "N / M answered" counts only Done.
  - **(A) answer time across a pause:** write a draft at about 10 s, pause at about 20 s, unlock
    after a long pause, then advance. The finalized `answer_time_ms` is about 10 000 (never
    negative, never above the time limit);
  - **(B) finalize order:** after the host advances, an `update_placements` sent for that question
    is ignored, the draft hash for the question doesn't exist, and the hash carries a TTL whenever
    it exists (`TTL > 0`);
  - **(C) reconnect, the phone wins:** reconnect the socket (same user, no new page) after placing
    labels while disconnected; re-send the board as the client would; the server draft equals the
    re-sent board. While locked, the same re-send is ignored;
  - **(G) finalize failure isolation:** two players with drafts; make `record_answer` fail for the
    first (e.g. patch it to raise in a unit-style test). The second player is still scored, the
    first has no `SessionScore` row and **isn't** left in the answered set, `draft_finalize_failed`
    is logged, and results are still sent. Separately, a failing Done submit undoes the claim and
    re-raises;
  - **`yourAnswer`:** the personal `question_results` for this type carries the player's stored
    placements, whether they came from Done or a finalized draft, and `null` for a player with no
    row;
  - **Done answer time:** a Done submit's stored `answer_time_ms` comes from the server formula,
    not the client value;
  - **Unchanged-image edit:** with the canvas image row deleted directly in the test DB, a `PUT`
    changing only `time_limit_seconds` gives 200 (no spacing check). A `PUT` that moves a spot gives
    422 "image no longer exists";
  - **`canvas_image_id: null`** on create gives 422.
- *Edited question:* delete a spot after a session was played; the host and player summaries and
  the report skip the orphaned placement without error.
- *Export:* a game whose labeling question's canvas image row was deleted gives 409 on export,
  naming the question.
- *Type change:* changing a `fill_in_the_blank` question (with `maxLength`) to `image_labeling`
  through the editor rule succeeds; a `prompt_image_id` on `image_labeling` gives 422.
- *Distribution:* `"sid:lid"` counts match the submissions; per-spot % in the host summary matches.
- *Reveal and summaries:* all four reveal sites return `{"type": "image_labeling", "correct": …}`.
- *Report:* it contains the SVG overlay and the per-spot table.
- *Export/import:* a round trip into another course (via T8 v2) keeps spots, labels and the answer
  key intact.
- The full engine scenario passes with an `image_labeling` question in the game.

**MR 2: gameplay UI** (`feat/image-labeling-play`).
Files:
- player `src/components/ImageLabelingBoard.tsx` (new);
- player `src/pages/game/{QuestionPage,ResultsPage,GameOverPage,GameLayout}.tsx`;
- player `src/types/game.ts`;
- host `src/components/ImageSpots.tsx` (new);
- host `src/pages/game/{QuestionPage,ResultsPage,GameOverPage}.tsx`;
- host `src/types/game.ts`.

Verification:
- `npx tsc --noEmit` in both apps;
- **manual on a real phone** (no frontend tests exist):
  - tap-then-tap and drag both place labels;
  - a drop between two spots goes to the nearest one within 22 px, otherwise nothing;
  - the page doesn't scroll during a drag;
  - a timer expiry with 2 of 4 placed and **no Done** scores 50%, and the player sees "Time's up —
    your board was saved";
  - reloading the page mid-question restores the board;
  - pressing Done shows feedback, and when every player is done the question ends early;
  - a host pause and resume keeps the board editable;
  - the "Place on spot N" and "Remove <label> from spot N" buttons work with a keyboard;
  - the next question starts with an empty board (`key` reset);
  - the verdict shows Correct, Partly correct (k of n) and Incorrect correctly;
  - a broken image shows the error and blocks input.

**MR 3: editor** (`feat/image-labeling-editor`; after T4 MR3 and T8 MR C).
Files:
- host `src/components/ImageLabelingEditor.tsx` (new);
- host `src/pages/QuestionEditorPage.tsx` (type option, section, 60 s default).

Verification:
- `tsc`;
- by hand:
  - create a heart diagram question;
  - edit only its time limit and confirm the spots, labels and answer survive (T8 stored-config
    rule);
  - move a spot too close and see it flagged;
  - preview shows shuffled labels;
  - play it end to end.

**As built (2026-10-05):** `ImageLabelingEditor.tsx` plus `lib/labeling.ts` (pure rules and the
payload builder). Two changes from the steps above, both agreed with the user:
- **Preview (step 6) is light:** the image with numbered spots (host `ImageSpots`) and the labels
  as shuffled chips, not the player's interactive board, which lives in the player app and would
  have to be copied (~400 lines).
- **D4 (step 9) needed no editor code of its own:** T7's `numeric_estimate` (!37) added
  `lib/configKeys.ts`, and T8 MR C made every type save through `storedConfigFor`, which drops
  the keys the new type doesn't use.

The payloads were checked against the live API by running the compiled helpers in node: valid
questions are accepted; too-close spots (in x, and in y once aspect-corrected) and labels that
differ only by case are refused by both the editor and the server; a time-limit-only edit keeps
every id; a multiple-choice question changes type cleanly.

**T6:** the two sample games each need an `image_labeling` question. They must be **version 2**
bundles (they carry the image). Generate them by exporting from the app after authoring.

**After every MR:**
- `pytest tests/integration/ -q` green;
- `ruff check`/`ruff format --check` on `backend/ scripts/`;
- `tsc --noEmit` in touched apps;
- update the context `CLAUDE.md` files for `schemas/`, `services/`, `websocket/` and the touched
  frontend `pages/`/`components/` (`.claude/rules/context-sync.md`).

## Risks and open items

| Risk | Mitigation | Detection |
|---|---|---|
| The answer key leaks through the public `config` | Mapping only in `answer_data`; server shuffles the label order; random IDs | Review: `new_question` payload contains no `correct` and no spot-ordered labels |
| A broken question reaches gameplay (today's `PUT` is unvalidated) | Ship only after T8's `update_question` re-validation | The validation tests above |
| A new type misses one of the 7 duplicated switch sites | The table in "Answer reveal and summaries"; tests at every site | A reveal/summary test failing; "Unsupported question type" on a screen |
| Phone drag is fiddly or scrolls the page | Tap-then-tap, 22 px nearest-spot hit-test, `touch-action: none`, 0.04 minimum spacing | Manual real-phone check |
| Dense diagrams make placed tags overlap | Short tags on the canvas; full text in results; 6-spot limit | Manual check with a busy diagram |
| Players lose work at the lock | Server-held drafts, scored at results | Draft tests |
| A change made within about one round trip (~100 ms) of the lock arrives after it and is dropped | Accepted: the previous board is kept and scored | n/a |
| An update passes its locked check just before finalize locks, and writes after the drafts are read | Accepted: that last change isn't scored; the 2 h TTL removes a hash written after `delete_drafts` | Draft finalize-order test |
| A reload while locked or paused shows no board until results | Accepted (existing late-join rule, websocket gotcha 6); the draft is still scored | n/a |
| Scoring fails after a player was claimed | Claim undone with `SREM` on exception, then re-raised; only a database failure triggers it | Claim-undo test |
| Finalize runs in the race-prone advance handler, and ~150 score inserts (each in its own savepoint) slow the RESULTS transition | One `_db()` block with a savepoint per player; claim-first prevents double scoring; expected well under a second at class scale. **Measure it once** with `simulate_players.py` | The Done/finalize race test; slow results in the logs |
| One player's finalize fails | Savepoint rollback, claim undone, `draft_finalize_failed` at error level, others still scored. Accepted: a database outage then shows as "some players unscored", plus a Redis score already applied (websocket gotcha 5) | The error log; a lower `totalAnswered` in the host summary |
| The draft hash is a new Redis key every cleanup path must know | Added to `delete_room_state` and the namespace comment | Abandon/delete test |
| The D4 change edits T8's registry | Recorded under Dependencies; reviewed on the T8 side (!18) | Review |
| The image fails to load on a phone | T8 §10: input disabled, error shown; the timer still runs (T8's accepted slow-load risk) | `console.warn` from `onError` |
| Overlap with Partner 1's type in the same files | Tell him the type now; both MRs touch the same switch sites, so coordinate merge order and rebase | Merge conflicts |
| Report/test-engine gaps for `multi_select` (pre-existing) | Fixed in passing where this MR touches the same function (`_extract_answer_key`); the rest is reported to Partner 1 | — |
| The 7-way type duplication keeps growing | Follow-up: a per-type handler registry (Alternatives) | — |

## Definition of Done

- [ ] A host can author a labeling question in the Host editor and play it end to end on real
      phones and a projector.
- [ ] Scoring, partial credit and `is_correct` behave as specified.
- [ ] Drafts are scored at results, Done scores exactly once, and pause behavior is verified.
- [ ] All MR 1 tests pass, the existing suite stays green, and nothing is deleted or weakened
      (T5).
- [ ] Every one of the 7 type-switch sites has an `image_labeling` branch (review checklist).
- [ ] No answer data in `new_question` (review).
- [ ] Both T6 sample games include an `image_labeling` question and import cleanly.
- [ ] T8's R4 ("image placed on a canvas question") is satisfied: the image key is registered with
      `locks_dimensions`, and the board renders per T8 §10.
- [ ] Context docs updated; Partner 1 informed of the type and the shared switch sites.
- [ ] Each MR reviewed and approved by Partner 1.
