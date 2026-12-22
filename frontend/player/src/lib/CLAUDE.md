# frontend/player/src/lib/

## Purpose

The player app's two small helper modules: the **HTTP client** used before a game starts (checking
a room code, guest join, local login) and **class-name / token utilities**. Nothing here talks to
Socket.io. Once a player is in a game, all traffic goes over the socket opened in
`../pages/game/GameLayout.tsx` (see `../pages/game/CLAUDE.md`). Socket `error` events go
through that path, not this one.

**Terms used below:**
- **"production" / nginx setup:** `npm run build`, served by the Docker nginx container at
  `localhost:8080`, with each app under its own path (`/player/`, `/host/`, `/admin/`). Under
  `npm run dev`, each app runs on its own Vite port instead.
- **`BuzzerError`:** the backend's own error type. Its body is `{"error", "message"}`, not
  `{"detail"}`. Defined in `backend/app/common/` (see `backend/app/common/CLAUDE.md`).
- **Temp token:** the 15-minute token from the NetID/OAuth login, exchanged for a real one at
  `/api/auth/exchange-temp`.
- **T8:** the image-support task in `instructions.md`.

## Contents

- **`api.ts`**: a module-private `apiFetch<T>(path, opts)` and the exported `api` object.
  - Every path is prefixed with `/api`. In dev, Vite proxies `/api` to the backend on `:8000`; under
    nginx, `/api/` is routed to the backend.
  - Every request gets `Content-Type: application/json`, plus `Authorization: Bearer <token>` if
    `localStorage.token` exists.
  - **`apiFetch` is not exported**, and `api` exposes **only** `get(path)` and `post(path, body)`.
    `post` JSON-encodes its body. Neither accepts options, so callers can't add headers (the
    `opts.headers` merge inside `apiFetch` is unreachable from outside).
  - Used by `../pages/JoinPage.tsx` (`GET /game/rooms/{code}/ping`) and `../pages/NamePage.tsx`
    (`POST /auth/guest`, `POST /auth/login`).
- **`numeric.ts`** (T7): pure helpers for the `numeric_estimate` screens, with no imports and only
  erasable TypeScript so Node can run them: `parseNumeric` (what the player typed: a number, null,
  or `"ambiguous"` for `1,000`-style input), `describeNumeric` (joins a server string and the unit;
  it **never formats a number**), `tierFor` and `TIER_LABEL` (the score as "Spot on!", "Close",
  "Not quite", "Recorded"). Checked by `../../scripts/check-numeric-parser.ts`, run by hand (no JS
  test runner exists, and CI's `node:20` cannot run TypeScript files).
- **`imageUrl(id)`** (in `api.ts`, T8): `/api/images/{id}`, where a question image is served
  (no auth header; the ID is the capability).
- **`utils.ts`**:
  - `cn(...inputs)`: `clsx` + `tailwind-merge`, which joins class names and lets later Tailwind
    classes override earlier conflicting ones. `Button`, `Card` and `Input` in `../components/ui/` use
    it; `TimerBar` doesn't.
  - `isTokenExpired(token)`: decodes the JWT's payload (the middle segment, base64url) and returns
    `true` if the token is missing, malformed, or past its `exp` claim (seconds since the epoch). A
    token without `exp` counts as expired. **Only the player app has this.** It is used by:
    - `NamePage`, to decide whether the player is already signed in;
    - `GameLayout`, which deletes an expired token from localStorage and sends the player back to
      `/name/:code`.

- **`imageLabeling.ts`** (T7): shared helpers for `image_labeling` results.
  - `countRight(correct, placements)`: k, the spots whose placed label matches the answer;
  - `verdict(k, n)`: "Correct!" / "Partly correct (k of n)" / "Incorrect" and a tone;
  - `labelText(config, labelId)` and `describeBoard(config, placements)` ("1 Aorta, 2 —, …").

  Used by `../pages/game/ResultsPage.tsx` and `GameOverPage.tsx`. The host app has its own
  `frontend/host/src/lib/imageLabeling.ts` (per-spot stats), not a copy of this one.

## Walkthrough: one API call

`api.post('/auth/guest', {display_name, email, room_code})` from `NamePage`:

1. `apiFetch` reads `localStorage.getItem('token')`. For a first-time guest there is none, so no
   `Authorization` header is sent.
2. It calls `fetch('/api/auth/guest', {method: 'POST', body: JSON, headers: {...}})`. If the network
   fails, `fetch` itself throws a `TypeError` (e.g. "Failed to fetch"; the wording varies by browser)
   before any status check.
3. **Not OK (any non-2xx):** it tries to parse the body as JSON and throws
   `new Error(body.detail ?? "HTTP <status>")`. See the table below for what the player ends up
   seeing.
4. **OK:** it reads the body as text. Empty text becomes `{}`; otherwise the text is parsed as JSON
   (invalid JSON throws a parse error) and returned, typed as `T` but **not validated**.
5. `NamePage` stores `access_token` in `localStorage.token`, which every later request and the socket
   use. It also stores `playerName` and `playerEmail` (to prefill the form next time), then navigates
   to `/game/{code}/lobby`. On failure it shows `err.message` inside the form, above the submit
   button. NamePage's own fallbacks (`'Failed to join'` for guest, `'Invalid credentials'` for local
   login) are effectively unreachable, because `apiFetch` always throws an `Error`. So a wrong
   password shows **`HTTP 401`**.

```mermaid
flowchart LR
    A["api.get / api.post"] --> B["apiFetch: read localStorage.token"]
    B --> C["fetch /api + path<br/>JSON + optional Bearer header"]
    C -->|network failure| N["fetch throws TypeError<br/>('Failed to fetch')"]
    C -->|2xx| D["text, then JSON or {}<br/>(invalid JSON throws)"]
    C -->|non-2xx| E["throw Error(detail or 'HTTP status')"]
```

### What the player sees for each failure

| Failure | Backend body | Error message the page gets |
|---|---|---|
| `BuzzerError` (400, 401, 403, 404, 409), e.g. guest join's 404 "Room '…' not found or has expired" or 409 "This game has already ended" | `{"error", "message"}` | `HTTP 404`, `HTTP 409`, …. **The real message is lost.** |
| 422 validation error | `{"error", "detail": [ ... ]}` (a list) | `[object Object]`, repeated once per validation error and joined by commas |
| 429 rate limit (e.g. `/auth/guest`: 10 per 15 minutes, outside development) | `{"error": "Rate limit exceeded: …"}` | `HTTP 429` |
| 500 unexpected server error | `{"error", "message"}` | `HTTP 500` |
| `HTTPException` (e.g. unknown route) | `{"detail": "..."}` | the `detail` text, the only case that works |
| Network failure | none | the browser's text, e.g. `Failed to fetch` |
| 2xx with invalid JSON | n/a | a JSON parse error message |
- **`theme.ts`** (T9) — the saved light/dark choice (`localStorage['buzzer-theme']`) and
  `useTheme()`, which returns the current theme and a function that flips it and saves it. It
  follows the OS while nothing is saved. The inline script in `index.html` applies the choice before
  first paint. Same file in all three apps.

## How it fits in

- **Parent:** `frontend/player/src/`. The app-level roll-up is `frontend/player/CLAUDE.md`.
- **Siblings:** `../components/ui/` (button, card, input) import `cn`. `../pages/*` import `api` and
  `isTokenExpired`.
- **Backend counterpart:** the HTTP API in `backend/app/routers/`. Its error shapes are documented in
  `backend/app/common/CLAUDE.md`.
- **Same-named files elsewhere:** `frontend/host/src/lib/` and `frontend/admin/src/lib/` have their
  own `api.ts` / `utils.ts`. They are forked copies, not shared code. **`apiFetch` itself is
  identical in all three apps**, so all three share the error-message problem. The differences are in
  the exported `api` objects:
  - host adds `delete`;
  - admin adds `put`, `patch`, `delete`, `postForm` and `download`.

## Gotchas

- **Backend error messages are mostly lost** (see the table). `apiFetch` only reads `detail`, while
  the backend's own errors use `message`. Two fixes are needed, and fixing only one isn't enough:
  - change the read to `detail ?? message`, handling 422's list. `apiFetch` is identical in host,
    admin and player, so fix it in all three (or extract a shared module);
  - **`JoinPage` ignores the error entirely.** It catches any failure (expired room, 429, 500,
    network) and always shows "Room not found. Check the code and try again.", so a better
    `apiFetch` alone won't change what JoinPage displays (see `../pages/CLAUDE.md`).
- **Every request is forced to JSON.** `Content-Type: application/json` is always set, so a
  `FormData` body would be mislabelled. A player-side T8 upload would need a separate multipart path.
  - Admin's `api.ts` has one, `postForm` (it sends no `Content-Type`, so the browser sets the
    multipart boundary), but it also reads only `detail`.
  - Still undecided, and belonging to the T8 design doc: which endpoint, whether a **guest** token
    may upload at all, and the size and type limits.
- **Only `get` and `post`**, with no options. The host app's `api` has `delete`; this one does not.
- **An empty 2xx body becomes `{}`.** If `/auth/guest` or `/auth/login` ever returned an empty body,
  `NamePage` would store the string `"undefined"` as the token, because
  `localStorage.setItem('token', undefined)` stores `"undefined"`.
- **The `token` key is shared with the host app in production.** Under nginx, `/host/` and `/player/`
  are the same origin, so both apps read and write `localStorage.token`. A guest join on the same
  browser overwrites a host's login, and vice versa. Under `npm run dev` each app has its own port
  (origin), so this doesn't show up in development. For what this means on the join screen (a host
  can't easily join as a guest), see the gotcha in `../pages/CLAUDE.md`.
- **`isTokenExpired` is a UI hint, not a security check.** It doesn't verify the signature, and the
  backend still decides whether a token is valid. It also ignores clock skew between the device and
  the server.
- **Not every request goes through `api`.** `../pages/LoginPage.tsx` calls
  `fetch('/api/auth/exchange-temp')` directly, because it must send the *temp* token, not
  `localStorage.token`. So changes here (new headers, base path, error handling) won't apply there.
  Its own error handling has the same blind spot: a backend error body with `message` and no
  `detail` shows "Sign-in failed" (see LoginPage in `../pages/CLAUDE.md`).
- **Responses aren't validated.** `apiFetch<T>` casts the parsed JSON to `T`. If the backend shape
  changes, the type is wrong silently.
