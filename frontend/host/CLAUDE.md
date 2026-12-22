# frontend/host/

## Purpose

The Host app — one of three independent Vite/React/TypeScript apps in `frontend/`. Two jobs since
T4: it **displays live game state on a large screen** (log in → pick a course+game → run a room),
and it is now the **one real implementation of course-scoped management** — rosters, games,
questions and a host's own session downloads — ported out of the Admin app. Still a shared target
of T9 (theming).

## Contents

- **`src/App.tsx`** — routing shell. `BrowserRouter` with a `RequireAuth` outlet that only checks
  `localStorage.getItem('token')` is *present* (no expiry check — see `src/lib/CLAUDE.md`), and
  **`HostLayout`**, a persistent sidebar shell (Home/Courses/Sessions `NavLink`s + logout) added in
  T4's MR3 and modelled directly on Admin's `AdminLayout`. The management routes render inside that
  shell; `/login` and the `/game/:code/*` live-gameplay routes render outside it, full-screen. No
  role check beyond "has a token" — HOST-role enforcement happens server-side and via the socket's
  `join_room` payload, not in this router.
- **`src/main.tsx`** — mounts `<App/>` in `StrictMode`. Nothing else.
- **`src/pages/`** — see `src/pages/CLAUDE.md`. Seven top-level pages (`LoginPage`, `HomePage`, plus
  the five management pages ported from Admin) and `pages/game/` (the entire live-gameplay
  Socket.io flow: `GameLayout` + 4 phase pages).
- **`src/components/`** — see `src/components/CLAUDE.md`. Four styling primitives
  (`button`/`card`/`input`/`TimerBar`), no feature components.
- **`src/lib/`** — see `src/lib/CLAUDE.md`. `api.ts` (HTTP client, `get`/`post`/`delete` only) and
  `utils.ts` (`cn()` class merger).
- **`src/types/game.ts`** — TypeScript types mirroring the backend's Socket.io payload shapes
  (`QuestionPayload`, `HostResultsPayload`, `HostGameOverPayload`, etc.). Host's version of these
  types is the *richer* of the three apps' — e.g. it's the only one that carries `gradingType` and
  `editDistance` on `QuestionPayload`, since only the host needs to display grading-mode/fuzzy-match
  badges.
- **`tailwind.config.ts`** — no color/theme extension, no `darkMode` key (defaults to the `media`
  strategy, effectively unused since there's no dark-mode-specific styling to trigger). Only
  customization: a system-font stack.
- **`src/index.css`** — imports the shared colour tokens (`../../shared/theme/tokens.css`) and paints
  `body` from them (`--c-canvas`, `--c-fg`), so the page follows the light or dark theme.

### AI quiz authoring

`src/features/ai-authoring/` (own `CLAUDE.md`) and `src/pages/AiAuthoringPage.tsx` add "Generate
with AI". The admin app has a copy; only `config.ts` differs.

## How it fits in

Vite dev server on port 5173 (typical), proxying `/api` and `/socket.io` to the Docker backend.
Built output is served by Nginx at `/host/` in the production-style stack (`docker compose up` +
`npm run build`). Talks to the backend via `src/lib/api.ts` (REST, pre-game) and a direct
`socket.io-client` connection opened in `pages/game/GameLayout.tsx` (realtime, in-game) — see
`docs/realtime.md` at the repo root for the full event-by-event trace.

## Gotchas

- **The management pages here are the *only* implementation, not a second copy.** T4's MR3 moved
  `GamesPage`/`QuestionEditorPage`/`RosterPage` out of Admin rather than duplicating them; MR4
  then deleted Admin's copies and replaced them with a "Manage in Host App" cross-link into
  `/host/courses/{id}/games` (and an "Open Host App" sidebar link). That cross-link only works because both apps share one origin and the
  same `localStorage` token key — true under Nginx at `:8080`, **not** true across two separate
  `vite` dev servers. If you change this app's token key or shape, the cross-link breaks silently.
- **The backend endpoints these pages call are host-scoped, not admin-scoped** (`/api/game/*`, not
  `/api/admin/*`), and are course-access-checked per request. An ADMIN bypasses those checks and can
  use this app for any course — that is the intended path for admins since MR4.
- **Colours come from the shared tokens (T9), not the Tailwind palette.** The token layer, the
  toggle and the theme module are in place (`frontend/shared/theme/README.md`); pages are converted
  to token classes (`bg-surface`, `text-fg-muted`, ...) and `tailwind.config.ts` is `strict: true`, so
  a raw palette class compiles to nothing. `node scripts/check_theme_tokens.mjs host` reports none.
  Text on a solid fill uses the paired `text-on-*` token (the histogram and results bar counts do).
- Host's `RequireAuth` doing only a token-presence check (not expiry, not role) means all real
  authorization is server-enforced — don't assume the frontend route guard implies anything about
  what the backend will actually allow.
