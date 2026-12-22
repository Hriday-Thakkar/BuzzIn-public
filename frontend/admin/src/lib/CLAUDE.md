# frontend/admin/src/lib/

## Purpose

Shared, non-visual utilities for the Admin app — the richest of the three apps' HTTP clients,
since Admin is the only one that needs full CRUD verbs, multipart uploads, and file downloads.

## Contents

- **`api.ts`** — same `apiFetch<T>()` core as Host/Player (JWT from `localStorage`, throws on
  non-OK with the response's `.detail`), but exports the full set: `get` / `post` / `put` /
  `patch` / `delete`, plus two Admin-only additions:
  - **`postForm(path, form: FormData)`** — multipart upload, omits `Content-Type` so the browser
    sets the multipart boundary itself. **Unused in Admin since T4 MR4**: its only caller was the
    game JSON import on the deleted `GamesPage.tsx` (Host's client has its own `postForm`).
  - **`download(path)`** (`downloadFetch` internally) — fetches with the auth header, reads the
    `filename` out of the `Content-Disposition` response header, converts to a `Blob`, and
    triggers a browser save via a synthetic `<a download>` click. Used for CSV score exports and
    the standalone HTML session report.
- **`utils.ts`** — identical `cn()` helper to Host/Player.
- **`hostApp.ts`** (T4 MR4) — `hostAppHref(path?)` and `hostCourseGamesHref(courseId)` build the
  links into the Host app (`/host/home`, `/host/courses/{id}/games`). They are root-relative
  because Host is served beside Admin by nginx; see `../../CLAUDE.md` for why that needs one
  origin.
- **`theme.ts`** (T9) — the saved light/dark choice (`localStorage['buzzer-theme']`) and
  `useTheme()`, which returns the current theme and a function that flips it and saves it. It
  follows the OS while nothing is saved. The inline script in `index.html` applies the choice before
  first paint. Same file in all three apps.

## How it fits in

Every page in `../pages/` goes through this client exclusively — Admin has no Socket.io usage
anywhere (unlike Host/Player), so this is the *only* way any Admin page talks to the backend.

## Gotchas

- **Host has its own client now.** `../../../host/src/lib/api.ts` gained `put`, `patch`,
  `postForm` and `download` in T4, so the two no longer differ much. Admin's `patch` is also
  unused now (only the deleted roster page called it); `put`, `post`, `delete` and `download`
  (the session report and CSV on `SessionsPage`) are still used.
- **The roster CSV wizard moved to Host.** Admin has no roster upload any more; the client-side
  parse-then-JSON design is documented in `../../../host/src/lib/CLAUDE.md`.
- No refresh/401-redirect handling here either, same as Host/Player — errors are caught per-page
  into local `error` state.
