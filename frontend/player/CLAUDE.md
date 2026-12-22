# frontend/player/

## Purpose

The Player app: the phone-sized screen students use to join a room and answer questions. It is
one of three independent Vite/React/TypeScript apps in `frontend/`. It uses **HTTP only to get
in** (check the room, then sign in as a guest, a local account or a NetID user). Everything after
the lobby travels over **one Socket.io connection** owned by `src/pages/game/GameLayout.tsx`.

This file is a map. Open the child doc for whatever you are about to change.

## Contents

**Child docs:**

- **`src/pages/`** (see `src/pages/CLAUDE.md`): the join funnel. `JoinPage` (room code, or
  `?code=` from the host's QR code, checked with `GET /api/game/rooms/{code}/ping`) →
  `NamePage` (guest, local or NetID sign-in) → `LoginPage` (only the return leg of the NetID
  sign-in). These three pages are the only HTTP users in the app.
- **`src/pages/game/`** (see `src/pages/game/CLAUDE.md`): the in-game flow. `GameLayout` opens
  the socket, holds all game state in a React context read with `useGame()`, maps each server
  event to a route, and renders the five phase screens: `LobbyPage`, `QuestionPage` (one answer UI
  per question type), `FeedbackPage`, `ResultsPage` and `GameOverPage`.
- **`src/components/`** (see `src/components/CLAUDE.md`): four thumb-sized primitives in `ui/`:
  `Button`, `Card` (+ `CardHeader`/`CardContent`), `Input` and `TimerBar`. No feature components;
  the game screens build their controls inline.
- **`src/lib/`** (see `src/lib/CLAUDE.md`): `api.ts` (the `api` object, `get` and `post` only,
  adding `/api` and the Bearer token) and `utils.ts` (`cn`, and `isTokenExpired`, which only this
  app has).

**Top-level files:**

- **`src/App.tsx`**: the route table, inside `BrowserRouter basename={import.meta.env.BASE_URL}`:
  `/join`, `/login`, `/name/:code`, and `/game/:code` (`GameLayout`) with children `lobby`,
  `question`, `feedback`, `results` and `gameover`. Any other path redirects to `/join`. There is
  **no route guard**: `GameLayout` itself sends a missing or expired token back to `/name/:code`.
- **`src/main.tsx`**: mounts `<App/>` in `StrictMode` and imports `index.css`.
- **`src/types/game.ts`**: TypeScript shapes of the socket payloads the player uses
  (`SyncStatePayload`, `QuestionPayload`, `AnswerResultPayload`, `PlayerAnswerReveal`,
  `PlayerResultsPayload`, `QuestionSummaryItem`, `PlayerGameOverPayload`, `PlayerPhase`). They are
  **slimmer than what the server sends** (see `src/pages/game/CLAUDE.md`).
- **`src/index.css`**: imports the shared colour tokens, Tailwind's layers, a `body` painted from
  the tokens (`--c-canvas`, `--c-fg`) and no tap highlight.
- **`tailwind.config.ts`**: scans `index.html` and `src/`, adds a system font stack, and lists the
  shared theme preset (`../shared/theme/tailwind-preset.ts`), which supplies the colour tokens.
- **`vite.config.ts`**: dev server on port **5174**, proxying `/api` and `/socket.io` (with
  websockets) to the backend on `localhost:8000`. Production builds use base `/player/`.
- **`index.html`**: the mount point, plus the inline script that sets `<html data-theme>` before
  first paint (T9). Its viewport meta allows pinch zoom (WCAG resize text); the board and chips set
  `touch-action: none`, so a drag on them still doesn't zoom or scroll.
- **`package.json`**: React 18, react-router 6, socket.io-client, clsx/tailwind-merge, and
  `lucide-react`, which **nothing imports yet**. `npm run build` is `tsc -b && vite build`.

## How it fits in

- **Siblings:** `frontend/host/` and `frontend/admin/` (each with a `CLAUDE.md`). The three apps
  share no code; `ui/` primitives, `api.ts` and the payload types are separate copies that have
  drifted apart.
- **Dev vs nginx:** under `npm run dev` the app runs alone on `localhost:5174/`. Under the Docker
  stack, nginx serves the build at `localhost:8080/player/` and redirects `/` there. Under nginx all
  three apps share one origin, and therefore one `localStorage.token`.
- **Backend:** HTTP to `backend/app/routers/auth.py` (guest join, login, NetID callback, temp-token
  exchange) and `routers/game.py`'s room ping; socket events to `backend/app/websocket/gateway.py`.
  The server side of every event is in `backend/app/websocket/CLAUDE.md`; see also
  `backend/app/CLAUDE.md` for the full game round.
- **CI:** `tsc --noEmit` runs on this app in every MR (`strict`, `noUnusedLocals`,
  `noUnusedParameters`).

### Walkthrough: a player's path through the app

1. **Get in (HTTP).** `/join` pings the room → `/name/:code` gets a token (guest, local login, or
   the NetID round trip through `/login`) and stores it in `localStorage.token`.
2. **Connect (socket).** `/game/:code` (`GameLayout`) connects with that token and sends
   `join_room` as `PLAYER`. The server replies `sync_state`, and the player lands on `/lobby`.
3. **Each question.** `new_question` → `/question`; the player answers, which emits
   `submit_answer` → `answer_received` → `/feedback` → `question_results` → `/results`.
4. **End.** `game_over` → `/gameover` (rank, score, per-question recap), and the socket is closed.
   "Play Again" deletes the token and returns to `/join`.

## Gotchas

These cut across the child docs; each child has the details.

- **Any socket `error` replaces the whole game view until the next reconnect.** Errors carry no
  code, so a routine race (an answer arriving just after the lock) throws the player out the same
  way a fatal one does (`src/pages/game/CLAUDE.md`).
- **Players never see the question prompt during a question.** `QuestionPage` shows only
  "Question N of M" and the options; the prompt appears only in the game-over recap. T8 kept
  this: prompt images show on the host's screen, and here only as recap thumbnails.
- **The client decides "Correct!" by itself.** `ResultsPage` and the recap treat any points > 0 as
  correct and ignore the server's `isCorrect`. The answer text is formatted in three places
  (`ResultsPage.describeAnswer`, `GameOverPage.describePlayerAnswer`/`describeCorrectAnswer`). A
  new question type (T7) must be added to all three, plus `src/types/game.ts`.
- **A reload loses the game context, and `QuestionPage` doesn't always remount.** What a reloading
  player sees depends on the page, and a new question arriving while already on `/question` keeps
  the previous question's local state. Any per-question state a new type adds must be reset on a
  new `questionId`.
- **Backend error messages are lost.** `api.ts` reads only `detail`, while the backend's own errors
  use `message`, and `JoinPage` always shows "Room not found" whatever the real cause.
- **The `token` is shared with the host app under nginx.** A host signed in on the same browser
  sees no Guest option, and a guest join overwrites the host's login. This doesn't show up under
  `npm run dev`, where each app has its own port.
- **NetID sign-in only completes through the campus OAuth2 proxy, on the nginx origin.** Locally,
  use guest or local accounts, or the development-only `netid` login shortcut.
- **The timer is local.** `TimerBar` counts down from when it mounts and ignores the server's
  `remainingSeconds`, so it can disagree with the server after a lock, a late join or a reconnect.
- **Colours come only from the theme tokens (T9).** The app is converted and its preset is
  `strict: true`, so a raw palette class (`bg-slate-800`, `text-white`) compiles to nothing. Pick
  classes by role from `frontend/shared/theme/README.md`; `node scripts/check_theme_tokens.mjs
  player` must stay empty. Answer tiles are `bg-choice-1` ... `bg-choice-8` with `text-on-accent`;
  locked tiles desaturate rather than fade, so that text keeps its contrast. The canvas board reads
  its colours from the CSS variables and redraws on a theme change (`src/components/CLAUDE.md`).
- **The theme toggle** shows on Join, Name and Lobby. It is `position: fixed`, so it is left off
  the question, feedback and results screens (it could cover the timer or an answer) and off Game
  Over, whose recap scrolls under it.
