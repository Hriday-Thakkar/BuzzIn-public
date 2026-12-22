# frontend/player/src/pages/game/

## Purpose

Everything a player sees **after "Join Game"**: one Socket.io connection for the whole game, the five
phase screens (lobby, question, feedback, results, game over), and answer submission. All in-game
traffic is socket events; the only HTTP happens before this folder, in `../` (see `../CLAUDE.md`).

**Terms used below:**
- **Phase:** which screen the player is on: `lobby` | `question` | `feedback` | `results` |
  `gameover` (`PlayerPhase` in `../../types/game.ts`). Each is also a URL, `/game/:code/<phase>`.
- **Socket events:** named messages to and from the backend gateway. The server side of every event
  is in `backend/app/websocket/CLAUDE.md`.
- **Backend "Gotcha 0":** a now-**fixed** server bug, where Redis room status reverted to `LOBBY`
  after the game started, so host-disconnect handling never ran. See
  `backend/app/websocket/CLAUDE.md`.
- **Grading type:** `ACCURACY` questions are scored right or wrong. `COMPLETENESS` questions give
  full points for any answer.
  - The player never receives a grading-type field during a question: `QuestionPayload` has none, and
    only the recap's `QuestionSummaryItem` carries `gradingType`.
  - ResultsPage shows "Answer recorded!" when the server's `answerReveal.type` is `'completeness'`.
- **`answerReveal`:** the correct-answer facts the server sends with results. Its shapes are the
  `PlayerAnswerReveal` union in `../../types/game.ts`.
- **T7 / T8 / T9** (tasks in `instructions.md`): new question types including canvas / image support /
  light and dark themes with accessibility.

## Contents

- **`GameLayout.tsx`**: the parent route for `/game/:code/*`. It **owns the socket and all game
  state** and shares them through a React context, read with `useGame()`. The fields are:
  - `phase` and `gameStatus` (`LOBBY` | `IN_PROGRESS`);
  - `roomCode` and `playerCount`;
  - `hostDisconnected` and `questionLocked`;
  - `lockedRemainingSeconds` (from `question_locked`: `0` = time's up, `> 0` = paused by the host);
  - `currentQuestion` (the last `new_question` payload);
  - `lastAnswerData` (what this player submitted, or for `image_labeling` the last board synced);
  - `answerResult`, `questionResults` and `gameOver` (the last payload of each kind);
  - `emitAnswer(questionId, answerData, answerTimeMs)`;
  - `emitPlacements(questionId, placements)` (`image_labeling` only, see below).

  On mount:
  1. if `localStorage.token` is missing or expired (`isTokenExpired`), it deletes the token and
     redirects to `/name/:code`, or to `/join` if the URL has no code;
  2. otherwise it opens the socket with
     `io({path: '/socket.io', auth: cb => cb({token}), transports: ['websocket', 'polling']})`.
     There's no URL, so it connects to the **same origin**: Vite proxies `/socket.io` to the backend
     in dev, and nginx routes it in production.
  3. it registers the listeners below.

  It renders `<Outlet/>` (the current phase page) with a yellow "Host disconnected" banner on top
  when needed, **or** a full-screen error view when `error` is set. At a bare `/game/:code` (no
  child route), the outlet is empty until `sync_state` navigates.
- **`LobbyPage.tsx`**: the room code, a spinner and the player count. Its text is "Waiting for host
  to start…" or, once `gameStatus` is `IN_PROGRESS`, "Waiting for next question…".
- **`QuestionPage.tsx`**: the answer UI for each question type (table below). It keeps local state
  (`submitted`, `inputValue`, `selectedIndices`, `startTimeRef`). The page does not remount between
  questions, so one `useEffect` keyed on `currentQuestion.questionId` resets all four when the
  question changes (see the "same-path navigation" gotcha).
- **`FeedbackPage.tsx`**: a static "Answer locked in!" screen with a spinner, shown after
  `answer_received`. It needs no state.
- **`ResultsPage.tsx`**: after each question it shows "Correct!", "Incorrect" or "Answer recorded!",
  "You answered: …", points for this question, the running total, and rank of N. `image_labeling` has
  its own branch: the verdict from k right spots ("Correct!" / "Partly correct (k of n)" /
  "Incorrect"), the board read-only with each spot marked (not marked under COMPLETENESS), and the
  correct label for each wrong spot. A `numeric_estimate` replaces the verdict with a tier from the
  score ("Spot on!", "Close", "Not quite", or "Recorded" when the question is worth 0 points or its
  value is unknown), shows "You said: …" from the server's `yourAnswerText` (so it survives a
  reload) and "Answer: …" from the reveal; under COMPLETENESS it still says "Answer recorded!".
- **`GameOverPage.tsx`**: final rank and score, a per-question recap (`QuestionRow`, using
  `describePlayerAnswer` / `describeCorrectAnswer`, which take the question's whole `config`), and
  "Play Again", which deletes the token and goes to `/join`. For `image_labeling` a row is correct
  only when every spot is right; a partly right board gets a "Partly correct (k of n)" line.

## Socket events: what `GameLayout` does with each

| Event (direction) | State change | Route |
|---|---|---|
| `connect` | clear `error`; emit `join_room {room_code, role: 'PLAYER'}` (unless already at game over) | none |
| `connect_error` | set `error` (unless at game over) | error view |
| `sync_state` | set `playerCount`; **if** `questionLocked` is true, set it (never cleared here). `status` comes from MySQL. | `LOBBY` → sets `phase='lobby'`, navigates to `/lobby` with `replace`. `IN_PROGRESS` → only sets `gameStatus`, no navigation. `COMPLETED`/`ABANDONED` → nothing. |
| `player_joined` | `playerCount`. **Dead code for players:** the server sends this only to the host room. | none |
| `new_question` | set `currentQuestion`; reset `questionLocked`, `lockedRemainingSeconds`, `answerResult`, `questionResults`, `hostDisconnected` (**not** `error`); `lastAnswerData` = `{placements: draftPlacements}` when a late join carries a non-empty `image_labeling` draft, else `null` | `/question` |
| `question_locked` / `question_unlocked` | `questionLocked` true / false; `question_locked` also stores `remainingSeconds` as `lockedRemainingSeconds` (the timer still ignores it) | none |
| `answer_received` | ignore if `alreadyAnswered` (the server's reply to a duplicate submission); else set `answerResult` | `/feedback` |
| `question_results` | `questionResults` | `/results` |
| `game_over` | set `gameOver` and `phaseRef = 'gameover'`, then **disconnect the socket** | `/gameover` |
| `host_disconnected` | `hostDisconnected = true` (banner) | none |
| `game_abandoned` | none | `/join` (no message) |
| `error` | set `error` (unless at game over) | error view |
| *(client → server)* `emitAnswer` | set `lastAnswerData`; emit `submit_answer {question_id, answer_data, answer_time_ms}` with **no ack and no timeout** | none |
| *(client → server)* `emitPlacements` | set `lastAnswerData = {placements}`; emit `update_placements {question_id, placements}` (the whole board; the server keeps it as this player's draft and scores it at results if "I'm done" never comes). No reply. | none |

## `QuestionPage`: how each type is answered

| `type` | UI | Submits (`answer_data`) |
|---|---|---|
| `multiple_choice` | colored option buttons labelled A, B, C… (`OPTION_COLORS`); **one tap submits**. When any option has an image (T8), every option is a tile in a 2-column grid instead: picture, then letter and text as the caption | `{selectedIndex}` |
| `true_false` | two large True / False buttons | `{selectedValue: true \| false}` |
| `fill_in_the_blank` | a text input (`maxLength` = `config.maxLength ?? 100`) plus Submit | `{text}` (trimmed; empty is not sent) |
| `multi_select` | toggle buttons with a ✓, then "Submit (N selected)"; tiles when any option has an image, as for `multiple_choice` | `{selectedIndices: [...]}` |
| `image_labeling` | `ImageLabelingBoard` (`../../components/CLAUDE.md`), mounted with `key={questionId}`; every change syncs through `emitPlacements`; "I'm done" (needs ≥ 1 label placed) submits | `{placements: {spotId: labelId}}` |
| `numeric_estimate` | a text field with the range ("Between {minText} and {maxText} {unit}", the server's strings) and Submit; the keypad is `inputMode="decimal"`, or the full keyboard when `config.min < 0` (the iOS decimal keypad has no minus key). The text is parsed by `lib/numeric.ts` (`parseNumeric`): `1,5` and `1.5` are 1.5, `1,000` is **refused as ambiguous** ("use a dot"), anything else non-numeric or out of range shows an inline message and Submit stays disabled | `{value: number}` (the parsed number, never the text) |
| anything else | "Unsupported question type." | none |

The five supported branches each show "Question N of M" and a `TimerBar` remounted with
`key={questionId}` (see `../../components/CLAUDE.md`). The "Loading question…" and "Unsupported"
screens show neither.
- Once `submitted` or `questionLocked`, the option buttons are disabled.
- The fill_in_the_blank form is **replaced** by a "locked in" or "locked" view rather than disabled.
- `submit()` blocks a second local submission. `answer_time_ms` = now − `startTimeRef` (the time
  the page mounted).

## Walkthrough: one round from the player's side

```mermaid
sequenceDiagram
    participant P as Player (GameLayout + page)
    participant S as Server (gateway)
    P->>S: connect (auth token), then join_room PLAYER
    S-->>P: sync_state (LOBBY)
    Note over P: /lobby
    S-->>P: new_question
    Note over P: /question (QuestionPage, TimerBar)
    P->>S: submit_answer (via emitAnswer, no ack)
    S-->>P: answer_received
    Note over P: /feedback
    opt only if the timer ran out (skipped when everyone answered)
        S-->>P: question_locked
    end
    S-->>P: question_results (personal)
    Note over P: /results
    S-->>P: new_question ... (repeat)
    S-->>P: game_over
    Note over P: /gameover, socket disconnected
```

A player who doesn't answer stays on `/question` (locked) until `question_results` arrives.

## Adding a question type (T7) or images (T8): touchpoints here

`image_labeling` (T7, `docs/plans/image-labeling.md`) went through every step below; follow its
branch in each file as a worked example. The design itself (canvas interaction, answer shape, image references) belongs in the T7/T8 design
docs. This list is only where the code has to change:
1. **`QuestionPage`:** add a branch before the "Unsupported question type" fallback.
   - Copy the layout every existing branch repeats: the "Question N of M" label, a `TimerBar` with
     `key={questionId}` / `totalSeconds={timeLimitSeconds}` / `paused={questionLocked}`, the "Answer
     submitted — waiting for results…" line once `submitted`, and the "Answers locked…" message when
     locked and unanswered.
   - `emitAnswer(questionId, answerData, ms)` accepts any `answer_data`. There's no canvas or pointer
   component yet (see `../../components/CLAUDE.md`). Per-question state, such as a canvas drawing,
   must be added to the page's reset effect (keyed on `questionId`), because the page doesn't always
   remount (see Gotchas). The `numeric_estimate` branch is a worked example of a branch with its own
   input and validation.
2. **Types (three copies of the answer shape):** in `../../types/game.ts`, widen the `type` union and
   the `config` type, which are duplicated in `QuestionPayload` and `QuestionSummaryItem`. Then add
   the type's reveal to `PlayerAnswerReveal` and its answer to `QuestionSummaryItem.playerAnswer`.
   `GameOverPage.describePlayerAnswer` takes `QuestionSummaryItem['playerAnswer']`, so it follows
   automatically.
3. **Results and recap are text-only.**
   - `ResultsPage.describeAnswer` and `GameOverPage.describePlayerAnswer` / `describeCorrectAnswer`
     produce strings, and receive only `options`, not the full `config`. A type that needs an image
     or target to describe its answer must change their signatures.
   - A *visual* answer, such as showing the correct point on an image, needs a new render path.
     ResultsPage shows a correct answer only for fill_in_the_blank, and the recap row truncates a
     one-line label.
   - The host app has its own copies of these functions.
4. **"Correct!" means points > 0.** ResultsPage and the recap call any positive score correct, so a
   partial-credit type (such as distance-based scoring) will show "Correct!" for a near miss.
   `numeric_estimate` avoids this by giving its own verdict from `lib/numeric.ts`'s `tierFor` (from
   the score and the question's points value), without touching the rule for other types.
5. **Images in options (done in T8 MR B):** `options` stays `string[]`; images come from the
   parallel `config.option_image_ids`. The MC and multi_select branches switch to tiles when any
   option has one, and results and recap show thumbnails (`OptionThumbs`).
6. **The server-side contract.** What the player receives and how it's graded is defined in the
   backend:
   - `_question_payload` builds `new_question`, and `_answer_reveal` builds `answerReveal`, both in
     `backend/app/websocket/gateway.py`;
   - scoring is `calculate_score` in `backend/app/services/game_service.py`.

   See `backend/app/websocket/CLAUDE.md` and its "Adding a question type" section.

## How it fits in

- **Parent:** `frontend/player/src/pages/` (see `../CLAUDE.md`). Routes are defined in
  `../../App.tsx`: `/game/:code` is `GameLayout`, with children `lobby`, `question`, `feedback`,
  `results` and `gameover`.
- **Uses:** `../../lib/utils.ts` (`isTokenExpired`; see `../../lib/CLAUDE.md`),
  `../../components/ui/` (`TimerBar`, `Button`; see `../../components/CLAUDE.md`), and the payload
  types in `../../types/game.ts`.
- **Server side:** `backend/app/websocket/CLAUDE.md`, for every event's exact payload,
  including the ones this app ignores.

## Gotchas

All of these come from reading the code.

- **The socket effect depends on `[code]` only, never on `navigate`.** react-router 6's `navigate`
  changes identity on every location change, so with it as a dependency the socket reconnected on
  each page of the game. The host doing the same locked and paused every live question on the
  server (`question_auto_locked_host_disconnect`), and a player reconnecting at that moment could
  miss the unlock and sit on "Answers locked". Navigation inside the effect goes through
  `navigateRef`. Host's `GameLayout` has the same rule.
- **The question prompt is never shown during a question.** `QuestionPage` shows only "Question N
  of M" and the options, because the prompt is meant for the host's big screen. The prompt appears
  only in the game-over recap (`QuestionRow` renders `item.prompt`). T8 kept it that way: the
  prompt image shows on the host's screen during play and only as a recap thumbnail here.
- **Reloading loses all context, and what the player then sees depends on the page.**
  `sync_state.status` comes from MySQL, so a mid-game reload correctly reports `IN_PROGRESS` and
  doesn't bounce to the lobby. Then, by page:

  | Reloaded on | What the player sees |
  |---|---|
  | `/lobby` or `/feedback` | fine; these pages need no state |
  | `/question`, unanswered and locked, or before `answer_received` arrived | "Loading question…" (the server only re-sends an open, unlocked, unanswered question) |
  | `/results` | "Loading results…" |
  | `/gameover` | the full-screen error "This game is not accepting players". The session is `COMPLETED`, so the server rejects the re-sent `join_room`, and the recap is lost. |

  The stuck cases wait until the host's next advance sends `new_question` or `question_results`.
- **Same-path navigation does not remount `QuestionPage`.** React Router keeps the page mounted when
  navigating to the route it is already on. A late-join `new_question` for a *different* question
  can arrive while the player is still on `/question`, for example after reconnecting during the
  results phase. `submitted`, `inputValue`, `selectedIndices` and `startTimeRef` used to carry over
  from the previous question, with only `TimerBar` resetting (through its `key`). **Fixed with T7's
  `numeric_estimate`:** a `useEffect` keyed on `questionId` resets all four. Any new per-question
  state must be added to that effect, and any new hook must sit above the early returns.
  `ImageLabelingBoard` takes the same `key`, so it also starts a fresh board per question.
- **The lobby player count never updates.** `player_joined` goes only to the host room, so
  "N players in room" is a snapshot from the player's own `sync_state`.
- **Any socket `error` replaces the whole game view, for the rest of the game.**
  - Only a new socket `connect` clears it. On a healthy socket there isn't one, and `new_question`
    doesn't clear it either, so the player is stuck on "Back to Join".
  - Errors have **no code and no ack**, so routine and fatal ones can only be told apart by their
    message text.
    - Routine: "No active question", "Question is locked", "Question ID does not match the active
      question", "Session is not in progress", "question_id must be an integer".
    - Fatal: "This game is not accepting players", "User not found", invalid payload or
      authorisation messages.
  - A routine race, such as a submit arriving just after the lock, therefore throws the player out
    of the game.
  - Answers are **optimistic**: `lastAnswerData` and `submitted` are set before the server accepts.
    So even without the full-screen error, a rejected answer shows "Answer submitted" and later "You
    answered: X".
  - Because there's no ack or timeout, a submission the server never answers leaves the player
    waiting indefinitely.
  - **When a reconnect does clear the error, the current page remounts with fresh local state.** On
    `/question`, the page then looks unanswered even if the server already recorded the answer. A
    re-submit gets `answer_received {alreadyAnswered: true}`, which `GameLayout` ignores, so the
    player waits on "Answer submitted…" until `question_results` arrives.
- **`sync_state` can only set `questionLocked` to true**, never back to false.
- **The server's own correctness verdict is ignored.**
  - `FeedbackPage` ignores `answerResult` (`isCorrect`, `pointsAwarded`) and always says "Answer
    locked in!".
  - `ResultsPage` shows "Correct!" whenever `yourPoints > 0`, so a **partial** multi_select score
    shows as "Correct!", unlike the server's `is_correct`. `GameOverPage`'s recap uses
    `pointsAwarded > 0` the same way.
  - `ResultsPage.describeAnswer` gained its `multi_select` case in T8 MR B (it had none, so
    multi_select players saw no "You answered" line). ResultsPage shows the correct answer only
    for fill_in_the_blank.
- **The answer-formatting logic is duplicated** in `ResultsPage.describeAnswer`,
  `GameOverPage.describePlayerAnswer` and `describeCorrectAnswer`, plus the host app's own versions.
  Every new type has to be added to all of them, and they already disagree (see the multi_select
  gap).
- **Reconnects use `join_room`, never `rejoin_room`.** Socket.io's auto-reconnect fires `connect`
  again, which re-emits `join_room`. Each reconnect also makes the server send the host another
  `player_joined`.
- **The "Host disconnected" banner outlives the host's return.** When the host drops mid-game, the
  server sends `question_locked` then `host_disconnected`, so the player sees the yellow banner and a
  locked question.
  - When the host rejoins, the server sends `question_unlocked`, which re-enables answering.
  - But there is **no "host reconnected" event**, and `hostDisconnected` is cleared only by the next
    `new_question`. So the banner keeps saying the host is gone while play has resumed.
  - If the host never returns within 300 s, `game_abandoned` sends the player to `/join` without any
    message.
- **`answer_time_ms` is client-measured** from the start of the current question (the reset effect
  restarts it; before that fix it was measured from when the page first mounted, so every answer
  after the first looked slower). The server doesn't check it either, except for `image_labeling`
  and `numeric_estimate`, which replace it with the server's own clock.
- **`phaseRef` is only written at game over.** It mirrors `phase` only for that one purpose: stopping
  reconnects and error screens after the game ends. It resets on a reload.
- **Styling is by token role (T9; `frontend/shared/theme/README.md`).**
  - `OPTION_COLORS` is `bg-choice-1` ... `bg-choice-8` with `text-on-accent`; True/False are
    `bg-success`/`bg-danger` with their `on-*` text. Locked tiles (and a locked multi_select's
    picks) use `saturate-[.35]`, not an opacity fade, so the white text keeps its contrast in the
    light theme. Hover is `brightness-90`, never a translucent fill: phones keep `:hover` on the
    tapped tile, and a lighter fill drops white text below 4.5:1.
  - The fill-in-the-blank and numeric inputs are hand-written (`bg-surface border-line-strong
    text-fg`), not the `Input` component.
  - Verdicts and recap marks are `text-success-text` / `-warning-text` / `-danger-text` /
    `text-accent-text`; the "Host disconnected" banner is `bg-warning text-on-warning`.
  - Emoji are still used as icons (🔒 ✓ ✗).
- **Option buttons carry an explicit `aria-label` ("B: Chloroplast").** The letter and the text are
  adjacent spans with no space, so without it the computed name is "BChloroplast". multi_select
  toggles (both layouts) also set `aria-pressed` and `aria-describedby="multi-select-hint"` (the
  "Select all that apply" line); their ✓ is `aria-hidden`, since the state comes from `aria-pressed`.
- **The player's types are slimmer than what the server sends.** For example, `SyncStatePayload`
  has no `yourScore`, `currentQuestion` or `hasAnswered`, and `QuestionPayload` has no
  `gradingType` or `editDistance`. That data arrives but is never used, which is part of why a reload
  can't restore the screen.
