# frontend/player/src/components/

## Purpose

The player app's reusable UI primitives, in `ui/`, plus **two feature components:
`ImageLabelingBoard.tsx`** (T7) and **`QuestionImage.tsx`** (T8: question images and option
thumbnails). The primitives are sized for thumbs on a phone: large padding,
rounded corners, and press feedback. Every other game screen (answer options, True/False buttons,
results) is built inline in `../pages/` (see `../pages/CLAUDE.md` and `../pages/game/CLAUDE.md`).

**Terms used below** (tasks from `instructions.md` at the repo root):
- **T7:** the new question types, one of which uses an HTML canvas;
- **T9:** light and dark themes built on semantic color tokens, with accessibility requirements
  (contrast, visible focus).

## Contents (`ui/`)

| Component | File | Props | What it renders |
|---|---|---|---|
| `Button` | `button.tsx` | `variant`: `default` \| `outline` \| `ghost` \| `destructive` (default `default`)<br>`size`: `sm` \| `md` \| `lg` (default `md`)<br>plus every native `<button>` prop | a `<button>` with `rounded-xl`, a focus ring, `disabled:opacity-50`, and `active:scale-95` press feedback |
| `Card` | `card.tsx` | native `<div>` props | the dark card surface: rounded, bordered, shadowed |
| `CardHeader` / `CardContent` | `card.tsx` | native `<div>` props | padding wrappers for the top and body of a `Card` |
| `Input` | `input.tsx` | native `<input>` props | a full-width styled `<input>` with a focus ring |
| `TimerBar` | `TimerBar.tsx` | `totalSeconds: number`<br>`paused?: boolean` (default `false`) | a countdown bar plus a `Ns` label |

## `QuestionImage.tsx` (T8 MR B)

- **`QuestionImage`** (`id`, `alt`, `className`): the one way the game screens show a question
  image (`/api/images/{id}` via `../lib/api.ts` `imageUrl`). A failed load becomes a same-size
  "Image unavailable" box and `console.warn("image failed", id)`. Pass `alt=""` when visible text
  beside it names the option.
- **`OptionThumbs`** (`imageIds`, `indices`): small `alt=""` thumbnails of the given options'
  images, for the results and recap lines; nothing when none has an image.

## `ImageLabelingBoard.tsx` (T7 `image_labeling`)

Spec: `docs/plans/image-labeling.md` ("Player UI"), on the canvas contract in
`docs/plans/image-support.md` §10. Props: `mode: 'play'` (`question`, `locked`,
`lockedRemainingSeconds`, `done`, `onChange`, `onDone`) or `mode: 'review'` (`question`,
`placements`, optional `correct`).
- **Drawing:** a `<canvas>` with the image from `/api/images/{canvas_image_id}`, at the image's
  aspect ratio (full width, capped at 60% of the viewport height), a buffer of size ×
  `devicePixelRatio`, numbered spots and placed-label tags (cut to 12 characters, flipped left near
  the right edge). Input stays off until the image loads; a failed load shows "Image failed to
  load". `touch-action: none` on the canvas and chips stops the page scrolling during a drag.
- **Input:** labels are real `<button>` chips. Tap a chip then a spot, or drag a chip (pointer
  events, a 6 px threshold, a floating ghost chip). Both go through `spotAt`: the nearest spot
  centre within **22 CSS px**, else nothing. Dropping on an occupied spot sends its old label back
  to the tray; tapping a placed tag removes it. "Place on spot N" / "Remove <label> from spot N"
  buttons are the keyboard and screen-reader path (chips take Enter/Space, with `aria-pressed`); the
  remove button names the label in full, since the canvas itself is one image to a screen reader.
- **Sync:** every change calls `onChange` with the whole board. It also re-sends once when a
  late-join `new_question` replaces the question object for the same `questionId` (a reconnect:
  the phone's board wins) and after an unlock.
- **Locked:** read-only, with "Paused" (`lockedRemainingSeconds > 0`) or "Time's up — your board
  was saved" (0). **Review:** read-only; spots green/red against `correct`, or unmarked without it
  (COMPLETENESS).
- **Starting state** is `question.draftPlacements` (play) or `placements` (review). It never resets
  on its own: the caller must remount it per question (`key={questionId}`).

**Where `TimerBar`'s values come from:** `QuestionPage` renders
`<TimerBar key={currentQuestion.questionId} totalSeconds={currentQuestion.timeLimitSeconds}
paused={questionLocked} />`. So the total is the question's time limit (or, for a late joiner, the
remaining time the server substituted), and it pauses whenever the question is locked.

`Button`, `Card` and `Input` pass `className` through `cn` (see `../lib/CLAUDE.md`), so a caller's
Tailwind classes override the defaults. For example, `JoinPage` makes its `Input` large and
monospaced this way.

**Where they're used:**
- `../pages/JoinPage.tsx` and `../pages/NamePage.tsx`: `Card`, `CardHeader`, `CardContent`,
  `Input` and `Button`;
- `../pages/game/GameOverPage.tsx`: `Button` ("Play Again", `variant="outline"`);
- `../pages/game/QuestionPage.tsx`: `TimerBar` and `ImageLabelingBoard` (play);
- `../pages/game/ResultsPage.tsx`: `ImageLabelingBoard` (review) and `OptionThumbs`;
- `../pages/game/QuestionPage.tsx` (option tiles) and `GameOverPage.tsx` (prompt and option
  thumbnails): `QuestionImage` / `OptionThumbs`;
- `../pages/LoginPage.tsx` uses none of them.

**Most in-game controls don't use these.** The answer-option buttons, the True/False buttons, the
fill-in-the-blank input and submit, and the multi_select toggles in `QuestionPage` are all
hand-written `<button>`/`<input>` elements with their own classes.

## Walkthrough: how `TimerBar` counts down

Units: the props and the internal "frozen" value are in **seconds**, while `endTime` is a
`Date.now()` timestamp in **milliseconds**.

1. **Mount:** `endTime = Date.now() + totalSeconds * 1000`, and `timeLeft` starts at `totalSeconds`.
   If `totalSeconds <= 0`, the interval below is never started.
2. **Every 100 ms, unless paused (step 4)**, via one `setInterval` started on mount:
   `remaining = max(0, (endTime - now) / 1000)`. It stores this as the frozen value and updates
   `timeLeft`.
3. **Render:**
   - bar width = `timeLeft / totalSeconds`, clamped to [0, 1];
   - color: green above 60%, yellow above 30%, then red;
   - label: `ceil(timeLeft)` seconds.
4. **`paused = true`** (the question is locked): each tick only slides `endTime` forward to
   `now + frozen` and returns, so the displayed time freezes.
5. **`paused = false` again:** `endTime` is reset to `now + frozen`, so the countdown resumes from
   where the bar stopped.
6. **A new question:** the interval effect runs only once and never re-reads `totalSeconds`, so the
   parent **must remount** the bar. `QuestionPage` does this with `key={currentQuestion.questionId}`.
   Prop changes *without* a remount are only partly applied. A new `paused` value works (steps 4–5),
   but a new `totalSeconds` only rescales the bar's width; it **doesn't reset the countdown**.
- **`ThemeToggle.tsx`** (T9) — the sun/moon switch: `variant="floating"` pins it top-right on pages
  with no sidebar, `variant="inline"` is a row in a sidebar. At least 44px, labelled "Switch to
  light/dark theme". Same file in all three apps.

## How it fits in

- **Parent:** `frontend/player/src/`. The app-level roll-up is `frontend/player/CLAUDE.md`.
- **Depends on:** `../lib/utils.ts` (`cn`).
- **Fed by:** `../pages/game/QuestionPage.tsx`, which reads `currentQuestion` and `questionLocked`
  from `../pages/game/GameLayout.tsx`'s `useGame()` context and passes them to `TimerBar` as props.
  `GameLayout` itself never renders these components.
- **Forked from:** `frontend/host/src/components/ui/`, which has the same four files. They are copies,
  not shared code (see Gotchas).
- **Theme setup** (for T9): `../../tailwind.config.ts` and `../index.css`. See
  `frontend/host/CLAUDE.md` for the host app's equivalent.

## Gotchas

- **Colours are theme tokens (T9), and the preset is `strict: true`.** The primitives use the same
  roles as Host's copies (`bg-accent text-on-accent`, `border-line-strong`, `bg-surface/60`,
  `focus:ring-focus`, `focus:ring-offset-canvas`); `TimerBar` is `bg-success`/`bg-warning`/
  `bg-danger` on a `bg-raised` track. A raw palette class compiles to nothing, so it shows up at
  once as a missing style.
- **Every file is a fork of the host app's version, and every one has drifted:**

  | File | Player | Host |
  |---|---|---|
  | `Button` | `rounded-xl`, larger padding, `active:scale-95` | `rounded-lg`, smaller padding, no press scale |
  | `Card` | `rounded-2xl`, `px-5` | `rounded-xl`, `px-6` |
  | `Input` | `rounded-xl px-4 py-3` | `rounded-lg px-3 py-2` |
  | `TimerBar` | `h-4`, `text-sm`, `w-8` label, `gap-3`; no `initialSeconds` | `h-6`, `text-lg`, `w-12` label, `gap-4`; has `initialSeconds` (resume mid-countdown) |

  A fix or theme change in one app doesn't reach the other.
- **`TimerBar` never syncs with the server.**
  - It counts down from when it *mounts*, so network delay makes the player's bar finish a little
    after the server's timer.
  - **Both** `question_locked` and `question_unlocked` carry `remainingSeconds` (seconds, a float),
    and `GameLayout` ignores both payloads. The bar pauses and resumes from its *own* frozen value,
    so it can disagree with the server.
  - If a question is unlocked after it already timed out, the bar stays at `0s` while answers are
    accepted again (see the backend websocket gotcha "Unlocking a timed-out question reopens it with
    no timer", in `backend/app/websocket/CLAUDE.md`).
  - **A fix would involve** either copying host's `initialSeconds` or adding a prop whose changes
    reset the internal end time and frozen value, fed from `GameLayout` through `useGame()`. The
    actual design belongs in the T9/sync work, not here.
- **Late join and reconnect make the bar wrong.**
  - **Late join:** the server replaces `timeLimitSeconds` with the remaining time in whole seconds,
    **minimum 5**. So a late joiner's bar starts full and green rather than partly drained, and it can
    lead the server by up to about 4 s. The server may auto-lock while the bar still shows time left.
  - **Reconnect:** `GameLayout` re-sends `join_room` on every socket connect. An unanswered player
    then receives the same question again with a smaller `timeLimitSeconds`. The `key` is unchanged,
    so the bar is not remounted. It just rescales (walkthrough step 6) and keeps counting from its
    old end time.
- **A `totalSeconds` of 0 isn't fully handled.** The interval guard stops the ticking, but the width
  becomes `0/0` = NaN, so the browser ignores it and the bar shows full and red at `0s`. It can't
  happen today, because the backend requires at least 2 seconds and late joins get at least 5. Keep it
  in mind if a new question type sets its own timing.
- **Accessibility (T9):**
  - `TimerBar`'s track is a `role="progressbar"` with `aria-valuenow` and "N seconds left" (T9);
  - every `Button` variant, `ghost` included, has a `ring-focus` ring offset by the page colour,
    on top of the global `:focus-visible` outline from `tokens.css`.
- **The board's canvas reads its colours from the tokens (T9).** `tokenColor('accent')` reads
  `--c-accent` from `<html>` at draw time, and `useThemeVersion` redraws when `data-theme` changes
  (the toggle) or the OS preference changes (no saved choice). Markers sit on a photo, so each fill
  is paired with its own text token and ringed in `paper`: unplaced `overlay`, placed `accent`,
  right `success`, wrong `danger`, and an empty spot while a label is selected is a white target
  with an `accent` ring. Label tags are solid `overlay`, never translucent. Don't add a hex colour
  here: `check_theme_tokens.mjs` reports it.
- **Touch drag is verified only with a mouse here.** The spec requires a real-phone pass (drag
  without the page scrolling) before the type is called done.
