# frontend/admin/

## Purpose

The Admin app — one of three independent Vite/React/TypeScript apps in `frontend/`. Since T4 it is
**admin-first**: it owns platform-wide work only — users and their course access, course creation,
guests, and the cross-host session list. Everything a host does (games, questions, rosters, own
sessions) lives in the Host app; Admin links into it instead of keeping a second copy. An admin
keeps full host capability there through the normal role bypass, as a secondary path.

## Contents

- **`src/App.tsx`** — routing shell: `RequireAdmin` (token-presence check only, same shallow
  pattern as Host) wraps a persistent sidebar `AdminLayout` around every route except `/login`.
  Nav order is admin-first: **Users, Courses, Guests, Sessions**, then a separated "Hosting"
  group with one "Open Host App" link (a plain `<a>` to `/host/home`, since Host is a separate
  app). The landing route (`/`, `*`, and after login) is `/users`. Routes: `/users`,
  `/users/:userId`, `/courses`, `/guests`, `/sessions`.
- **`src/main.tsx`** — mounts `<App/>` in `StrictMode`. Nothing else.
- **`src/pages/`** — see `src/pages/CLAUDE.md`. 6 pages (login, courses, users, user detail,
  guests, sessions). The game, question-editor and roster pages that used to be here were deleted
  in T4 MR4; Host has the only copy.
- **`src/components/`** — see `src/components/CLAUDE.md`. Three UI primitives, byte-for-byte
  identical to Host's copies (no shared package between apps). No `TimerBar` (Admin has no
  Socket.io usage at all).
- **`src/lib/`** — see `src/lib/CLAUDE.md`. The API client (`get`/`post`/`put`/`patch`/`delete`/
  `postForm`/`download`), `utils.ts`, and `hostApp.ts` (builds the links into the Host app).
- **`tailwind.config.ts`** — identical to Host's (no color/theme extension, no `darkMode` key).
- **`src/index.css`** — imports the shared colour tokens and paints `body` from them, as Host and
  Player do.

## How it fits in

Vite dev server on port 5175 (typical), proxying `/api` to the Docker backend. Built output served
by Nginx at `/admin/`. Unlike Host/Player, **no Socket.io usage anywhere** — Admin is a pure REST
CRUD app; nothing here participates in the live game loop at all.

**Link into Host.** `CoursesPage` shows a "Manage in Host App" link per course, to
`/host/courses/{id}/games` in the **same tab**, and the sidebar has "Open Host App". This works
because both apps are served from one origin (nginx: `/admin/` and `/host/`) and both read the JWT
from the same `localStorage` key, `token`. An ADMIN passes every `assert_host_can_use_*` check in
`services/game_service.py`, so Host just works for them, with no extra backend path.

## Gotchas

- **The Host link only works on one origin.** Two standalone `vite` dev servers on different ports
  do not share `localStorage`, so the link lands on Host's login screen (no error). Check it against
  the Docker/nginx stack on `localhost:8080` after `npm run build`. Both apps must also keep
  using the key `token` and the same claims; change one without the other and the link breaks
  silently.
- **Admin is not a place to host anymore.** Do not re-add game, question or roster pages here; add
  them to Host (`frontend/host/CLAUDE.md`) and, if Admin needs a shortcut, add a link in
  `src/lib/hostApp.ts`.
- **What stays admin-only on purpose:** user account management, course/access *granting*, guests
  and the cross-host session list (platform scope). See `src/pages/CLAUDE.md`.
- **Colours come from the shared tokens (T9).** See `frontend/shared/theme/README.md`.
  `tailwind.config.ts` is `strict: true`, so a raw palette class compiles to nothing;
  `node scripts/check_theme_tokens.mjs admin` reports none.
