# frontend/host/src/pages/

## Purpose

Every screen in the Host app: seven pages at the top level, plus a `game/` subfolder holding the
entire live-gameplay flow (lobby → question → results → game over), driven by one shared Socket.io
connection.

Two distinct halves live here, and they barely interact:
- **Management** (`CoursesPage`, `GamesPage`, `QuestionEditorPage`, `RosterPage`, `SessionsPage`) —
  plain REST CRUD through `../lib/api.ts`, rendered inside the `HostLayout` sidebar shell. Added by
  T4's MR3, ported from the Admin app (see Gotchas for what "ported" did and didn't change).
- **Running a game** (`HomePage` to launch, then everything in `game/`) — Socket.io, full-screen.

## Contents

### Top level

- **`LoginPage.tsx`** — Host sign-in. Two paths: (1) primary "Sign in with UW NetID" — a plain
  `<a href="/api/auth/oauth2-callback?redirect_to=/host/login">`, full-page nav to the backend's
  OAuth2 flow; the *same component* also handles the **return leg** of that flow — on mount, if
  `?from=oauth2` is present, it parses a `temp_token` out of a `#oauth2_data=` URL hash fragment,
  exchanges it via a raw `fetch('/api/auth/exchange-temp')` (not the `../lib/api.ts` client — needs
  a different bearer token mid-flow), stores the real token, strips the hash, and navigates to
  `/home`. (2) secondary local username/password form → `POST /auth/login`.
- **`HomePage.tsx`** (`/home`) — the launch dashboard. On mount fetches `/game/my-courses` and
  `/game/my-active-sessions`; a **second effect** then fetches `/game/courses/:id/games` whenever
  the selected course changes. Shows an "Active Sessions" card (rejoin or two-step-confirm delete)
  when any exist, and a "Create Game Room" card. The two dropdowns **cascade** — the quiz dropdown
  is disabled until a course is picked and only ever lists that course's games, because a game
  belongs to exactly one course since T4 and `create_room` rejects a mismatched pair server-side.
  Auto-selects when there is exactly one course, and again when that course has exactly one game.
- **`CoursesPage.tsx`** (`/courses`) — "My Courses", from `/game/my-courses`. Read-only list with
  Roster, Images and Games buttons per row. **No create-course action by design** — course creation and
  access grants stay admin-only; a host only ever sees courses they already have HOST access to
  (an ADMIN sees every course, via the role bypass in the backend query).
- **`GamesPage.tsx`** (`/courses/:courseId/games`) — game CRUD for one course: list from
  `/game/courses/:courseId/games`, inline create/edit, JSON import (hidden file input →
  `postForm('/game/games/import?course_id=…')` → navigates straight to the new game's question
  editor), `confirm()`-gated delete. **The course comes from the route, not a dropdown** — Admin's
  version carries a temporary course `<select>`; this one doesn't need it and deliberately omits it.
- **`QuestionEditorPage.tsx`** (`/courses/:courseId/games/:gameId/questions`, about 1,160 lines, the
  largest page in this app) — full question authoring for 6 types × 2 grading modes (the four
  originals plus T7's `numeric_estimate` and `image_labeling`). Its
  `formToPayload`/`questionToForm` pair is the canonical mapping between the flat editor form state
  and the `config`/`answer_data` JSON the backend stores — it mirrors exactly what
  `game_service.calculate_score` reads. Handles create/edit/delete, up/down reordering
  (`POST .../questions/reorder`) and Export JSON (`api.download`). **This is where each T7 type
  needs a matching form section** (`QuestionForm`'s type-specific branches).
  - **`numeric_estimate` section:** Minimum, Maximum, Unit; under ACCURACY also Target, Full-credit
    tolerance and an optional Partial-credit tolerance with Fraction of points. Form state holds
    the text the author typed (`FormState.numeric`); `lib/numeric.ts` parses it (a dot only,
    leading-dot and exponents allowed) and `checkForm` shows the first problem inline before
    saving. The Points value field is shown for this type under **both** gradings (its points
    can't be derived from option points); the list shows a one-line summary and an "Estimate" label.
  - **Save from the stored config, every type.** `FormState` keeps the question's stored
    `baseConfig`/`baseType`. A save starts from all of it when the type is unchanged, else from
    only the keys the new type uses (`dropForeignConfigKeys`, `lib/configKeys.ts`), and overwrites
    only the keys the form manages, so keys it doesn't know about (images) survive.
    `buildNumericPayload` does this for `numeric_estimate` (T7, !37); `storedConfigFor` does it for
    the other four (T8 MR C).
  - **Images (T8 MR C):** a prompt image with a required description (alt text, ≤ 255) on every
    type here, and an image per multiple-choice / multi-select row, chosen through
    `../components/ImagePicker.tsx`. Options are rows of `{text, points, imageId}`, split into
    `options`, `option_image_ids` and `answer_points` only on save, so they can't misalign;
    `checkForm` refuses an option with an image but no text, and an image without a description.
  - **`image_labeling` section (T7 MR 3):** `../components/ImageLabelingEditor.tsx`, with the
    rules in `../lib/labeling.ts`. `FormState.labeling` holds the image, its spots (each with its
    correct label) and extra labels; a stored question fills it with every id kept, and a save is
    `storedConfigFor` plus `labelingPayload`. Choosing the type sets the time limit to 60 s when
    it was under 20 (the minimum) or a new question's untouched default and a 1-point value to 10 (points are split across the spots);
    the Points value field shows under both gradings; the prompt
    image is hidden and its keys removed (this type's image is the canvas). `checkForm` takes the
    image's status (`ImageStatus`: its loaded size feeds the spacing check). The list shows spot and label counts.
- **`ImagesPage.tsx`** (`/courses/:courseId/images`, T8 MR C) — the course image library from
  `/game/courses/:courseId/images`: lazy thumbnails (`../components/ImageThumb.tsx`) with filename,
  size, dimensions and "used by N questions"; upload several files (one `postForm` each, per-file
  errors); replace in place (`putForm`, same ID, so every question using it changes); delete behind
  an in-page confirm, showing the server's 409 inline while a question still uses the image.
- **`RosterPage.tsx`** (`/courses/:courseId/roster`) — the CSV import wizard: a hand-rolled
  RFC-4180 parser, Canvas-format auto-detection (`sis login id` column → strips `@domain`,
  "Last, First" name reversal, auto-skip of the "Points Possible" metadata row), a column-remapping
  UI with live raw/mapped preview tables, then `POST /game/courses/:id/roster/import` with the
  **already-parsed rows** — not a raw file upload. Below the wizard: an editable roster table
  (inline edit via `PATCH`, active/inactive counts).
- **`SessionsPage.tsx`** (`/sessions`) — the host's **own** sessions from `/game/my-sessions`, all
  statuses, with client-side status-filter tabs (the endpoint takes no `status` query parameter).
  Per row: HTML report download, scores CSV download, two-step-confirm delete. **Deliberately
  thinner than Admin's version** — see Gotchas.

### `game/` — the live gameplay flow

All five files share state through one React Context defined in `GameLayout.tsx` and consumed via
`useGame()` — none of the child pages fetch their own data or manage their own socket.

- **`GameLayout.tsx`** — the whole realtime layer for Host. Opens one `socket.io-client` connection
  per room. Its effect depends on `[code]` only and navigates through `navigateRef`: with
  `navigate` as a dependency the socket reconnected on every page change, and each host reconnect
  made the server lock and pause the live question. The socket uses `path: '/socket.io'` and
  passes the JWT via the `auth` handshake callback; it emits `join_room
  {room_code, role: 'HOST'}` on connect, and exposes `emitAdvance()` (`host_advance`) /
  `emitLockQuestion()` (`host_lock_question`) through context. Listens for every server event in
  the vocabulary (`sync_state`, `player_joined`/`left`, `new_question`, `answer_status`,
  `answer_phase_ended`, `question_locked`/`unlocked`, `question_results`, `game_over`,
  `game_abandoned`, `error`) and reacts by updating context state **and** calling
  `navigate()` — the URL, not a rendered `phase` switch, is what actually determines which child
  page is on screen (`phase` in context is read by children for UI-only branching, e.g. deciding
  whether to show the auto-advance countdown). Also renders the persistent bottom-right QR-code +
  room-code panel visible across every game sub-page via `<Outlet/>`.
- **`LobbyPage.tsx`** — big QR code + room code, live player count, the auto-advance toggle
  (state lives in `GameLayout`'s context, not here), and the "Start Game" button
  (`emitAdvance()`, disabled until ≥1 player).
- **`QuestionPage.tsx`** — shows type/grading-type/edit-distance badges (and, for a
  `numeric_estimate`, "Guess a number from {minText} to {maxText} {unit}" using the server's
  strings), `TimerBar` (computed
  remaining time from `currentQuestion.startedAt`, frozen via `paused={questionLocked}`), the
  prompt (hidden once locked — so the host's own screen doesn't reveal wording mid-lock the way
  a paused game would look odd otherwise), live `answeredCount`/`playerCount`, and two buttons:
  Lock/Unlock (`emitLockQuestion`) and "Show Results" (`emitAdvance`). If `autoAdvance` is on and
  `answerPhaseEnded` becomes true, auto-fires `emitAdvance()` after a 1.5s delay. For
  `image_labeling` it also shows the diagram with numbered spots (`ImageSpots`, never the labels),
  hidden with the prompt while locked. "N / M answered" counts only players who pressed "I'm
  done"; drafts are scored at results, so the count can jump there. **T8:** a question's prompt
  image shows above the prompt (`ImageThumb`, at most 45% of the viewport high, its alt text),
  hidden with the prompt while locked; this is the only place players' prompt images show in play.
- **`ResultsPage.tsx`** — renders either a local `WordCloud` component (fill-in-the-blank —
  sizes words by frequency, colors accepted-answer matches green via a **local Levenshtein
  reimplementation**, not shared with the backend's `rapidfuzz` or `report_service.py`'s own copy)
  or the shared `NumericHistogram` (`numeric_estimate`, from `../../components/`), or a local
  `AnswerBarChart` (MC/TF/multi-select — green=correct, slate=incorrect,
  indigo=neutral for completeness questions), or for `image_labeling` an `ImageSpots` with each
  spot's intended label and "% right" (`answerDistribution["spot:label"] / totalAnswered`; no %
  under COMPLETENESS) and the top 3 placed labels on tap/hover. Option images (T8) appear as
  thumbnails before the bar labels, with empty boxes keeping labels aligned. 10-second auto-advance countdown when
  `autoAdvance` is on, else a manual "Next Question" / "Show Final Results" button.
- **`GameOverPage.tsx`** — score-distribution histogram (custom bucket-width algorithm targeting
  ~8 buckets, `chooseWidth`/`buildBuckets`), avg/high/player-count stats, "New Game" button (→
  `/home`), and a full per-question breakdown via a local `QuestionCard` component that
  re-implements the same bar-rendering logic as `ResultsPage.tsx`'s `AnswerBarChart` — a second,
  slightly different copy, not a shared component. (`image_labeling` cards use the shared
  `ImageSpots`, compact; `numeric_estimate` cards use the shared `NumericHistogram`, compact;
  T8 adds a prompt thumbnail beside the prompt and option thumbnails beside the labels.) All
  data for this page arrives in one
  `game_over` socket payload; there are no additional API calls.

### AI authoring

- **`AiAuthoringPage.tsx`** (`/games/generate`, optional `?course=<id>`) — "Generate with AI":
  form, loading (with Cancel), review/edit/regenerate/delete, and Save. State machine and server
  calls only; the pieces are in `../features/ai-authoring/` (see its `CLAUDE.md`). `GamesPage`
  has the "Generate with AI" button; `QuestionEditorPage` shows a success banner passed in router
  state (`{flash}`) after a save. The draft is mirrored to `sessionStorage` per user and a
  `beforeunload` warning guards it (no `useBlocker`: the app uses `BrowserRouter`). A leftover
  draft is never auto-restored: the form offers "Resume draft" / "Discard it and start new", and the
  review screen has "Start over with a new quiz" at the top.

## How it fits in

Routing lives in `../App.tsx`, not here. `/login` renders bare; everything else sits behind a
`RequireAuth` outlet. The management pages additionally render inside **`HostLayout`** (a sidebar
shell — Home/Courses/Sessions nav plus logout — modelled on Admin's `AdminLayout`), while
`/game/:code/*` renders outside it as a full-screen `GameLayout` with `lobby`/`question`/`results`/
`gameover` children.

```
/home                                       HomePage          ┐
/courses                                    CoursesPage       │ inside HostLayout
/courses/:courseId/roster                   RosterPage        │ (sidebar shell)
/courses/:courseId/games                    GamesPage         │
/courses/:courseId/games/:gameId/questions  QuestionEditorPage│
/courses/:courseId/images                   ImagesPage        │
/sessions                                   SessionsPage      ┘
/game/:code/{lobby,question,results,gameover}  GameLayout + children (full-screen, no sidebar)
```

Every page here composes primitives from `../components/ui/` and calls either `../lib/api.ts`
(management + pre-game) or the socket exposed by `GameLayout`'s context (in-game) — no page talks
to the backend by any other path.

## Gotchas

- **`SessionsPage.tsx` is intentionally not a clone of Admin's.** `GET /game/my-sessions` returns
  the lean `ActiveSessionItem` shape (`session_id`, `room_code`, `status`, `game_title`,
  `course_name`, `course_semester`) — there is **no** `game_id`, `course_id`, `host_display_name`,
  `created_at`, `completed_at` or `player_count`, so this page shows no dates and no player counts.
  Export is **raw CSV only** with no options panel, because the host-facing export endpoint takes
  no query parameters at all; the Canvas-gradebook format with roster-matching and per-question
  toggles stays admin-only. Don't "restore" those controls here without adding the backend
  support first.
- **A course HOST can edit any game in their course but can only download reports/scores for
  sessions they personally hosted.** Management pages scope by course access; session actions scope
  by `session.host_user_id`. A co-host's session will simply not appear in `/sessions`. See
  `../../../../backend/app/routers/CLAUDE.md` for why the two checks are deliberately different.
- **Porting these pages from Admin meant more than copying files.** Every API call was repointed
  from `/api/admin/*` to `/api/game/*`, `GamesPage` lost its course dropdown in favour of the route
  param, `SessionsPage` was rescoped as above, and several `\uXXXX` escapes that Admin's originals
  have sitting in **raw JSX text and attribute values** were replaced with the real characters.
  Those escapes only work inside JS string literals (`{cond ? 'Saving…' : …}`); in JSX children
  or a bare attribute they render as the literal six characters. Admin's copies still have that bug
  in `GamesPage.tsx` and `QuestionEditorPage.tsx`; those files are deleted in T4's MR4.
- **Phase state and URL can drift** if you add new phases or navigation paths — `GameLayout.tsx`
  treats `navigate()` calls inside socket handlers as the source of truth for which page renders,
  while `phase` in context is a *parallel*, separately-set piece of state read by children. They're
  kept in sync today because every socket handler sets both together, but a bug here (or a new
  T4/T7 phase that forgets one of the two) would show the wrong page for the wrong reason.
- **`currentQuestionIdRef`** in `GameLayout.tsx` exists specifically to reject stale
  `answer_phase_ended` events from a previous question's orphaned server-side timer task — don't
  remove it as "unused-looking" without understanding why (see `../../../docs/realtime.md` and the
  backend's `services/CLAUDE.md` timer-task gotcha).
- **Bar-chart and word-cloud rendering logic is duplicated between `ResultsPage.tsx` and
  `GameOverPage.tsx`**, each with its own local Levenshtein implementation. `numeric_estimate` did
  **not** add a third copy: it uses the shared `NumericHistogram`, which computes nothing (bins,
  labels and every number come from the server). A host refresh while on the results screen
  restores the question (`currentQuestion`, with its `binEdges`) but not the chart, because
  `question_results` is not re-sent (true of every type).
- **No error boundary beyond `GameLayout`'s single `error` state** — any socket `error` event or
  `connect_error` replaces the *entire* game view with a generic error screen; there's no
  per-page/per-action error surfacing.
