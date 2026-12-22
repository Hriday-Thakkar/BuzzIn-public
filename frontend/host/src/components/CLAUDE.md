# frontend/host/src/components/

## Purpose

Reusable presentational building blocks used across every Host page: `components/ui/` — four
primitives with no business logic of their own — plus two feature components: `ImageSpots.tsx` for
T7's `image_labeling` and `NumericHistogram.tsx` for T7's `numeric_estimate`.

## Contents

- **`ui/button.tsx`** — `variant`: `default` (indigo, primary action) / `outline` (bordered,
  secondary) / `ghost` (text-only) / `destructive` (red, for delete actions). `size`: `sm`/`md`/`lg`.
  `rounded-lg`, tighter padding than Player's equivalent (Host is a large-screen/desktop surface,
  not a touch target).
- **`ui/card.tsx`** — `Card` / `CardHeader` / `CardContent`. `rounded-xl border-slate-700
  bg-slate-800/60 shadow-xl`. Used to frame every page's main content block (`HomePage`,
  `LoginPage`).
- **`ui/input.tsx`** — single styled `<input>`, `rounded-lg border-slate-600 bg-slate-800`, focus
  ring in indigo. Used only in `LoginPage`'s username/password form today.
- **`ui/TimerBar.tsx`** — the countdown bar shown during a live question. Takes `totalSeconds`,
  optional `initialSeconds` (for resuming mid-countdown on reconnect), optional `paused` (frozen
  while the host has locked the question). Uses a 100ms `setInterval` against a `Date.now()`-based
  end-time ref rather than decrementing React state each tick, so the countdown stays smooth and
  accurate independent of render cadence; correctly re-derives the end time when `paused` flips.
  Color shifts green → yellow → red as time runs out. This is the more complex of Host's two
  `TimerBar` variants (larger, supports pause/resume) — see Gotchas.

- **`ImageSpots.tsx`** — an `image_labeling` diagram for the projector: an `<img>` from
  `/api/images/{id}` with numbered spot markers positioned in percent (an `<img>`, not a canvas: the
  host never interacts, and HTML markers stay sharp at any size). Optional `stats` (from
  `../lib/imageLabeling.ts` `spotStats`) add each spot's intended label and "% right", plus a
  top-3 popover on tap/hover; `compact` shrinks it for game-over cards. Shows "Image unavailable"
  if the image fails. Used by `QuestionPage`, `ResultsPage` and `GameOverPage` in `../pages/game/`.
- **`NumericHistogram.tsx`** — the host's chart for a `numeric_estimate` question: the room's
  guesses across 10 equal bins. Props: `binEdges` (the 11 labels from the server), `distribution`
  (counts keyed `"0"`..`"9"`), optional `reveal`, `unit`, `totalAnswered`/`totalPlayers` and
  `compact` (the recap cards). It **computes nothing**: the target's bin and the bins each credit
  band touches come in the reveal, so Python and TypeScript can't disagree on an edge. Full credit
  is green, partial amber (full wins where they overlap), the target's bin says "◎ Answer", and
  the ✓/~ marks and an `aria-label` carry the same information as text. Renders nothing for a
  missing or malformed `binEdges`. Used by `ResultsPage` and `GameOverPage`.

- **`ImagePicker.tsx`** (T8 MR C) — a modal listing a course's images, with "Upload new" (the
  upload is picked at once) and "No image". Props: `courseId`, `selectedId`, `title`,
  `onPick(id | null)`, `onClose`. A keyboard-safe modal: focus starts on the close button, Tab
  stays inside the dialog, Escape or a click outside closes it, and focus returns to the opener.
  It reads `onClose` through a ref, so callers may pass a new arrow each render. Used by
  `QuestionEditorPage` and `ImageLabelingEditor`.
- **`ImageThumb.tsx`** (T8 MR C, widened in MR B) — **the host's one image component**: thumbnails
  in the Images page, picker and editor, and prompt and option images on the game screens. A
  lazy `<img>` from `imageUrl(id)`; `className` sets the size and can override the default
  `object-contain` fit (`cn`). A failed load shows an icon placeholder (`role="img"`, labelled
  with the alt or "Image unavailable") and `console.warn`; it resets when `id` changes. Pass
  `version` (the sha256) so a replaced image refetches (`?v=`); the backend ignores the query.
  Lazy by default; `eager` for images on screen from the start (the host's prompt image and
  results thumbnails).
  `QuestionEditorPage`; T7's canvas editor is meant to reuse it.
- **`ImageThumb.tsx`** (T8 MR C, widened in MR B) — **the host's one image component**: thumbnails
  in the Images page, picker and editor, and prompt and option images on the game screens. A
  lazy `<img>` from `imageUrl(id)`; `className` sets the size and can override the default
  `object-contain` fit (`cn`). A failed load shows an icon placeholder (`role="img"`, labelled
  with the alt or "Image unavailable") and `console.warn`; it resets when `id` changes. Pass
  `version` (the sha256) so a replaced image refetches (`?v=`); the backend ignores the query.
  Lazy by default; `eager` for images on screen from the start (the host's prompt image and
  results thumbnails).

- **`ImageLabelingEditor.tsx`** (T7 MR 3) — the `image_labeling` part of the question editor:
  choose the image (`ImagePicker`, alt text required), **click the image to add a spot** (up to
  6; a press that moves isn't a click) and **drag a numbered marker** to move it, type each spot's
  correct label, and add extra labels (up to 8 in all). **Keyboard path:** "Add spot in the
  middle", arrow keys move a focused marker (Shift: further), Delete removes it. Spots too close
  for a finger turn red, and the current problem (`labelingProblem`, the check that stops a save)
  shows live under the editor. "Preview as player" shows `ImageSpots` with the labels shuffled.
  Reports the image's status (`'loading'`, `'failed'` or its natural size) through
  `onImageStatus`; picking the same image again keeps it. Nothing can be added until it loads.
  State and rules: `../lib/labeling.ts`.
- **`ThemeToggle.tsx`** (T9) — the sun/moon switch: `variant="floating"` pins it top-right on pages
  with no sidebar, `variant="inline"` is a row in a sidebar. At least 44px, labelled "Switch to
  light/dark theme". Same file in all three apps.

## How it fits in

`../pages/` and `../pages/game/*` compose these four primitives; there is no intermediate
"feature component" layer apart from `ImageSpots` and `NumericHistogram` (e.g. no dedicated
`QuestionCard` or `PlayerList` component — those are inlined directly in the page files that use
them, like `GameOverPage.tsx`'s local `QuestionCard` function).

## Gotchas

- **All four components hardcode the Tailwind slate/indigo/red/green/amber palette directly** —
  no CSS variables, no semantic tokens, no `dark:` variants (there's no light theme at all). This
  is the exact thing T9 needs to replace: expect to touch every file in this directory when
  building the token system.
- **`TimerBar.tsx` here is not the same file as Player's or Admin's.** Host's version supports
  `initialSeconds`/`paused` for the pause-on-lock and reconnect-with-remaining-time flows; Player's
  is simpler (no pause/resume — a player never needs to resume a frozen countdown the way the host
  dashboard does after a lock/unlock). If you unify these for T9 or otherwise, don't just delete
  the "duplicate" — the extra props are load-bearing for Host specifically.
- No `TimerBar` memoization/key discipline check needed by callers beyond what's already
  done: `QuestionPage.tsx` passes `key={currentQuestion.questionId}` when rendering it, which is
  what forces a clean remount (and thus a fresh countdown) on every new question — relying on
  prop changes alone wouldn't reset the internal `useRef`-based timer state.
