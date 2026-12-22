# frontend/host/src/lib/

## Purpose

Shared, non-visual utilities for the Host app: the HTTP client and a Tailwind class-merging
helper. Everything else in `src/` imports from here rather than calling `fetch` or `clsx`/
`tailwind-merge` directly.

## Contents

- **`api.ts`** — a thin `fetch` wrapper. `apiFetch<T>()` reads the JWT from
  `localStorage.getItem('token')`, sends it as `Authorization: Bearer <token>` plus
  `Content-Type: application/json`, and on a non-OK response parses the JSON body's `.detail`
  field into a thrown `Error` (falling back to `HTTP <status>`). Exports the **full** verb set since
  T4 MR3: `get`/`post`/`put`/`patch`/`delete`, plus
  - **`postForm(path, form: FormData)`** — multipart upload, omits `Content-Type` so the browser
    sets the boundary itself. Used by `GamesPage.tsx`'s game-JSON import. **Not** used by the
    roster CSV upload, which parses client-side and posts JSON rows instead (see Gotchas).
  - **`putForm(path, form)`** (T8 MR C) — the same as `postForm` with `PUT`; used to replace a
    course image. Both go through one `sendForm`, which turns nginx's HTML 413 (over its body
    limit) into "File too large to upload."; the backend's own 413/415 messages come through
    `errorMessage`.
  - **`imageUrl(id)`** — `/api/images/{id}`, where an uploaded image is served (no auth header).
  - **`download(path)`** — fetches with the auth header, reads `filename` out of the
    `Content-Disposition` header, and triggers a browser save via a synthetic `<a download>` click.
    Used by the session HTML report, session scores CSV, and game JSON export.

  This is a port of Admin's client (`frontend/admin/src/lib/api.ts`), not a reimplementation — the
  two are now equivalent in capability.
- **`numeric.ts`** (T7) — pure helpers for the `numeric_estimate` editor, with no imports but
  `configKeys.ts`: `parseAuthorNumber` (a dot only; leading-dot and exponents such as `1e-7`
  accepted so a stored value can be saved back unchanged), `checkNumericFields` (the first problem
  with the form as a sentence; tolerant at the float edges, because the server re-validates with
  exact Decimal arithmetic and a client float check must never reject what it accepts) and
  `buildNumericPayload` (builds `config`/`answer_data` from the stored config, trims and removes a
  cleared `unit`). Checked by `../../scripts/check-numeric-fields.ts`, run by hand (no JS test
  runner exists and CI's `node:20` can't run TypeScript files).
- **`configKeys.ts`** (T7) — `CONFIG_KEYS_BY_TYPE`, a mirror of the server's map in
  `backend/app/schemas/image_refs.py` (keep the two in step when a type is added), and
  `dropForeignConfigKeys(config, newType)`, which an editor uses on a type change. Since T8 MR C
  every type in `QuestionEditorPage` saves through it. (Admin's editor and its copy of this file were
  deleted in T4 MR4, so this is the only one.)
- **`labeling.ts`** (T7 MR 3) — the `image_labeling` editor's data rules, mirroring
  `backend/app/schemas/image_labeling.py` (keep the numbers in step): 2–6 spots, up to 8 labels,
  labels 1–40 characters and unique ignoring case, alt ≤ 255, spots ≥ 0.04 image-widths apart
  aspect-corrected, time ≥ 20 s. `labelingFromQuestion` (keeps every id), `newId` (8 random
  characters, never clashing), `labelingProblem` (the first problem as a sentence),
  `labelingPayload`, `tooCloseSpots` and `shuffledLabels` (the preview). Checked against the live
  API with compiled payloads when MR 3 was built (see the commit message).
- **`utils.ts`** — just `cn(...inputs: ClassValue[])` = `twMerge(clsx(inputs))`, used by every
  component in `../components/ui/` to let a `className` prop override the built-in Tailwind
  classes safely.

- **`imageLabeling.ts`** (T7) — `spotStats(config, reveal, distribution, totalAnswered)` turns
  the `"<spotId>:<labelId>"` answer distribution into per-spot stats for `ImageSpots`: the intended
  label, `pctRight` (null unless the reveal is the graded `image_labeling` one), and the top 3
  placed labels. `revealMapping` reads the mapping from either reveal form (COMPLETENESS carries it
  too).
- **`theme.ts`** (T9) — the saved light/dark choice (`localStorage['buzzer-theme']`) and
  `useTheme()`, which returns the current theme and a function that flips it and saves it. It
  follows the OS while nothing is saved. The inline script in `index.html` applies the choice before
  first paint. Same file in all three apps.

### AI authoring additions

`api.post` and `api.postForm` take an optional `AbortSignal` (for the AI page's Cancel). The
feature's own helpers are in `../features/ai-authoring/`, not here.

## How it fits in

Every page under `../pages/` calls `api.get`/`api.post`/`api.delete` for all server communication
except the live game loop, which goes over Socket.io directly in `../pages/game/GameLayout.tsx`
(not through this client — sockets carry their own JWT via the `auth` handshake option, not this
module).

## Gotchas

- **No refresh-token or 401-redirect logic.** Unlike a typical API client, `apiFetch` doesn't
  retry on expiry or redirect to `/login` automatically — every caller catches the thrown `Error`
  into local page state instead. `RequireAuth` in `App.tsx` only checks that a token *exists* in
  localStorage, not that it's unexpired (contrast with the Player app's `isTokenExpired` helper,
  which Host doesn't have).
- **The roster CSV upload does *not* use `postForm`.** `../pages/RosterPage.tsx` parses the CSV
  **client-side** (its own hand-rolled RFC-4180 parser + column-mapping wizard) and posts the
  already-mapped rows as JSON to `/game/courses/:id/roster/import`. The backend does have a raw
  multipart roster endpoint, but it is admin-only and no frontend calls it. `postForm` here exists
  for the **game JSON import**, not the roster.
- **`download()` swallows the real error message for non-JSON failures.** It assumes an error body
  is JSON with a `.detail`; the host-facing report/export endpoints return `{"error", "message"}`
  on a `BuzzerError`, so a 403/404 surfaces to the user as a bare `HTTP 403`. Same limitation as
  `apiFetch` (see the `../../../player/src/lib/CLAUDE.md` write-up of the identical issue).
- `api.ts` shares the same `apiFetch` core as Player's and Admin's versions — the auth/token
  handling is duplicated three times, once per app, with no shared package. Host's and Admin's are
  now capability-equivalent; Player's is still the minimal one. If token handling ever changes,
  change all three.
