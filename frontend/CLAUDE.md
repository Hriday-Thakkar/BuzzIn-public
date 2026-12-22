# frontend/

## Purpose

All of Buzzer's browser code: **three independent Vite/React/TypeScript apps**, one per audience.
They share no React code, no package and no build. Each has its own `package.json`,
`vite.config.ts`, `tailwind.config.ts` and `CLAUDE.md`. The backend is the only thing that ties
them together, plus one folder of plain files, `shared/theme/` (the colour tokens and a Tailwind
preset, T9; see its README).

- **`host/`**: the big screen a course host runs a game from, and (since T4) where hosts manage
  their courses' games, questions, rosters and sessions.
- **`player/`**: the phone screen students join and answer on.
- **`admin/`**: platform administration (users, courses, access grants, guests, all sessions),
  admin-first since T4, with links into `host/` for everything a host does.

This file is a map. Open the app's own `CLAUDE.md` for whatever you are about to change.

## Contents

| | `host/` | `player/` | `admin/` |
|---|---|---|---|
| Doc | `host/CLAUDE.md` | `player/CLAUDE.md` | `admin/CLAUDE.md` |
| Audience | course HOSTs (and admins) | students, often on phones | platform ADMINs |
| Dev server | `localhost:5173/` | `localhost:5174/` | `localhost:5175/` |
| Under nginx (`:8080`) | `/host/` | `/player/` (`/` redirects here) | `/admin/` |
| Socket.io | yes: runs the game (`src/pages/game/GameLayout.tsx`) | yes: plays it (`src/pages/game/GameLayout.tsx`) | **none**, REST only |
| Backend it calls | `/api/game/*`, `/api/auth/*`, the socket | `/api/auth/*`, the room ping, the socket | `/api/admin/*`, `/api/auth/*` (plus `DELETE /api/game/sessions/{id}` from its sessions page) |
| `api.ts` methods | `get` `post` `put` `patch` `delete` `postForm` `download` | `get` `post` | same as host (`patch` and `postForm` are now unused) |
| Route guard | `RequireAuth`: a token is present | none (`GameLayout` checks token expiry) | `RequireAdmin`: a token is present |
| Layout shell | `HostLayout` sidebar (since T4 MR3) | none (full-screen pages) | `AdminLayout` sidebar |
| `src/types/` | yes (richest payload types) | yes (slimmest) | none |
| `ui/` primitives | Button, Card, Input, TimerBar | the same four, restyled for thumbs | Button, Card, Input |

**The root `package.json`** (one level up) drives all three: `npm run dev` starts them together
with `concurrently`; `dev:host`, `dev:player` and `dev:admin` start one; `build` and `install:all`
run each app's `build` / `npm install` in turn.

## How it fits in

- **Two ways to run.** Under `npm run dev`, each app has its own Vite port and proxies `/api` (and
  `/socket.io` for host and player) to the backend on `localhost:8000`. Under the Docker stack,
  nginx serves all three builds and the backend on **one origin**, `localhost:8080`.
- **One shared login under nginx.** All three apps keep the JWT in `localStorage.token`. On one
  origin that is a single slot: a host's login hides the player's Guest option, a guest join
  overwrites a host's login, and links between apps (admin → host) stay signed in. Under
  `npm run dev` each port has its own storage, so none of this happens. Test cross-app behaviour on
  `:8080`.
- **The backend decides everything.** The frontend guards only check that a token exists (or, in
  player, that it hasn't expired). Roles, course access and game rules are enforced by
  `backend/app/` (see `backend/app/CLAUDE.md`).
- **CI:** every MR runs `tsc --noEmit` in each of the three apps.

### Who does what in a game round

The host app opens a room (`POST /api/game/rooms`) and both apps connect to the same Socket.io
room. **Host** sends `host_advance` to show each question and the results, and sees live answer
counts and the leaderboard. **Player** answers each question with `submit_answer` and sees their
own feedback, results and recap. The full round, server side, is in `backend/app/CLAUDE.md`.

## Gotchas

- **Copies, not shared code.** Every fix has to be made per app (colour values are the exception:
  they live once in `shared/theme/tokens.css`):
  - `ui/` primitives: host and admin are identical; player's have drifted (larger padding, press
    scale, no `initialSeconds` on `TimerBar`);
  - `src/lib/api.ts` exists three times. Host and admin read `message` first, then the `detail`
    array or string (since the image work); **player's** still reads only `detail`, so the
    backend's `message` is lost there;
  - payload types exist in host and player, with different fields;
  - per-type answer rendering exists in player (`describeAnswer`, `describePlayerAnswer`,
    `describeCorrectAnswer`) and separately, inline, in host's game pages.
- **The question editor and roster editor exist once, in host (since T4 MR4).** Admin's copies were
  deleted; admin now links into host (`/host/courses/{id}/games`, same tab). Any editor change goes
  in `host/src/pages/` only. The link needs one origin (nginx) and the shared `token` key.
- **Where each upcoming task lands:**
  - **T7 (new question type):** the host question editor, host's game
    pages, player's `QuestionPage`, results and recap, and both apps' `src/types/game.ts`;
  - **T8 (images):** an image manager in host, its editor, and a prompt area in player, which
    today never shows the prompt during a question;
  - **T9 (themes):** all three apps share one token layer in `frontend/shared/theme/` (CSS variables
    plus a Tailwind preset; see its README), a saved light/dark choice that follows the OS on a first
    visit, and a toggle in each app. Apps are converted from raw palette classes to token classes
    one at a time; `node scripts/check_theme_tokens.mjs` reports what is left.
- **Behaviour differs between dev and nginx** (shared token, the NetID sign-in return, app-to-app
  links). Check anything cross-app at `localhost:8080` after `npm run build`.
- **Check the docs against the code before trusting them.** The T4 restructure left these app docs
  accurate as of MR4; if an app doc disagrees with the table above, the table was checked against
  the code.
