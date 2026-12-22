# frontend/player/src/pages/

## Purpose

The screens a player passes through **before** the game: enter a room code → choose an identity →
arrive in the lobby. These three pages are the only part of the player app that uses HTTP. Everything
after the lobby lives in `game/` (see `./game/CLAUDE.md`), which talks to the server over Socket.io.

**Terms used below:**
- **Three kinds of account:**
  - a **guest** (name + email, created on the spot for one room);
  - a **local** account (username + password, created by an admin);
  - a **NetID** account (UW sign-in through the campus OAuth2 proxy).

  They differ only in how the token is obtained; after that, this app treats them the same.
- **Who may actually play** is decided by the backend's `game_service.authorise_player` when
  `game/GameLayout` joins the room, not here:
  - guests and admins: always;
  - NetID users: need an active roster entry for the room's course;
  - local users: need PLAYER or HOST access to that course;
  - anyone else gets "You are not enrolled in the course roster for this game".
- **Temp token:** the 15-minute token the backend returns after a NetID sign-in, exchanged for a
  real token at `/api/auth/exchange-temp`.
- **"Production" / nginx:** `npm run build`, served by the Docker nginx container at
  `localhost:8080`, with this app under `/player/`. Under `npm run dev`, the app runs on its own Vite
  port (5174) at `/`.
- **Backend context docs:** `backend/app/*/CLAUDE.md`, rolled up in `backend/app/CLAUDE.md`.
  **Backend "Gotcha 0":** a now-fixed server bug in Redis room status; see Gotcha 0 in
  `backend/app/websocket/CLAUDE.md`. **T9:** the light/dark theme and accessibility task in
  `instructions.md`.

## Contents

- **`JoinPage.tsx`** (`/join`; also where any unknown URL redirects):
  - a room-code input, uppercased as you type. It's capped at 6 characters, and the Join button is
    disabled until there are 6. So the browser-side error "Room code must be 6 characters" mostly
    appears only for a bad `?code=` from a QR link;
  - otherwise it calls `api.get('/game/rooms/{code}/ping')`, then navigates to `/name/{code}`;
  - if the URL has `?code=` (from scanning the QR code on the host's screen), it fills the code
    and **submits automatically**.
- **`NamePage.tsx`** (`/name/:code`): choose how to join.
  - **`isAuthenticated`** = `!isTokenExpired(localStorage.token)`, computed at render: a token exists
    and hasn't passed its `exp`. When it's true, the toggle is hidden (including the Guest option) and
    a single **"Join Game"** button goes straight to the lobby.
  - **Otherwise** a two-button toggle offers **"Join as Guest"** (the default) and **"Sign In"**
    (NetID):
    - **Guest:** display name (≤ 50) plus email, sent as `api.post('/auth/guest', {display_name,
      email, room_code})`. It stores the returned token, plus `playerName` and `playerEmail`
      (lowercased) to prefill the form next time. Then it goes **straight to the lobby**.
    - **Sign In (NetID):** a plain link to `/api/auth/oauth2-callback?redirect_to=/player/login`.
      Before leaving, it saves the room code in `sessionStorage.joinRoomCode`. The player comes back
      here through `LoginPage`, now signed in, and taps "Join Game".
    - **Local account:** behind a small "Use local account instead" link under Sign In. It takes a
      username and password, sent as `api.post('/auth/login', ...)`, stores the token, and goes
      **straight to the lobby**. A wrong password shows `HTTP 401`, not NamePage's
      "Invalid credentials" fallback (see the error table in `../lib/CLAUDE.md`).
  - "← Different room code" goes back to `/join`.
- **`LoginPage.tsx`** (`/login`): **only the return leg of the NetID sign-in**, with no login form.
  1. It requires `?from=oauth2`, otherwise it redirects to `/join`.
  2. If `?error=` is present, it shows that text.
  3. It parses `#oauth2_data=<url-encoded JSON>` from the URL hash and takes `temp_token`. If either
     is missing or malformed, it shows "Invalid authentication response".
  4. It exchanges the temp token with a raw `fetch('/api/auth/exchange-temp', {Authorization:
     Bearer <temp>})`, deliberately not through `api`, which would send the stored token instead. On
     failure:
     - a JSON error body shows its `detail`. Without one, for example the backend's usual
       `{"error","message"}`, it shows "Sign-in failed";
     - a non-JSON error body or a network error shows "Sign-in failed. Please try again.".
  5. On success it stores `access_token` and **clears both the query string and the hash** from the
     address bar. It then reads **and deletes** `sessionStorage.joinRoomCode` and goes to
     `/name/{code}`. Without a saved code, it goes to `/join`.

  Every error screen offers "← Back to join".
- **`game/`**: the in-game flow. `GameLayout` opens the socket and drives the lobby, question,
  feedback, results and game-over screens. Full details are in `./game/CLAUDE.md`.

## Walkthrough: the join funnel

```mermaid
flowchart TD
    QR["QR scan: /join?code=ABC123"] --> J
    J["JoinPage /join"] -->|"code not 6 chars"| JL["'Room code must be 6 characters'"]
    J -->|"GET /api/game/rooms/{code}/ping ok"| N["NamePage /name/:code"]
    J -->|"ping fails (any reason)"| JE["'Room not found…'"]
    N -->|"valid token: tap Join Game"| L["/game/:code/lobby<br/>(game/ takes over)"]
    N -->|"Guest: POST /auth/guest"| L
    N -->|"Local: POST /auth/login"| L
    N -->|"Sign In: save joinRoomCode, follow link"| O["backend /api/auth/oauth2-callback<br/>(needs the campus OAuth2 proxy)"]
    O -->|"?from=oauth2#oauth2_data=..."| LP["LoginPage /login<br/>exchange temp token"]
    O -->|"?from=oauth2&error=..."| LPE["LoginPage error screen<br/>'← Back to join'"]
    LP -->|"exchange fails"| LPE
    LP -->|"ok, joinRoomCode saved"| N2["NamePage /name/:code<br/>(now signed in): tap Join Game"]
    LP -->|"ok, no joinRoomCode"| J
    N2 --> L
```

## What the pages store

| Storage | Key | Written by | Read / removed by |
|---|---|---|---|
| `localStorage` | `token` | NamePage (guest, local), LoginPage (NetID) | `../lib/api.ts` (every request), NamePage, `game/GameLayout` (socket auth); removed by GameLayout when expired and by "Play Again" |
| `localStorage` | `playerName`, `playerEmail` (email lowercased) | NamePage (guest) | NamePage, to prefill the guest form. **Never cleared.** |
| `sessionStorage` | `joinRoomCode` | NamePage, just before the NetID link | LoginPage reads it, then **deletes** it |

## How it fits in

- **Parent:** `frontend/player/src/`. The app-level roll-up is `frontend/player/CLAUDE.md`.
  Routes are defined in `../App.tsx`: `/join`, `/login`, `/name/:code`, `/game/:code/*`, and
  `*` → `/join`.
- **Uses:** `../lib/` (`api`, `isTokenExpired`; see `../lib/CLAUDE.md`) and `../components/ui/`
  (`Card`, `Input`, `Button`; see `../components/CLAUDE.md`).
- **Backend:** the auth endpoints in `backend/app/routers/auth.py` (`guest_join`, `login`,
  `oauth2_callback`, `exchange_temp`) and `ping_room` in `backend/app/routers/game.py`. See
  `backend/app/routers/CLAUDE.md`.

## Gotchas

- **NetID sign-in needs the campus OAuth2 proxy, and only finishes on the nginx origin.**
  - `oauth2_callback` trusts the `X-Auth-Request-User` header set by a proxy in front of the backend.
    **Nothing in this repo's local config (nginx, docker-compose) sets it**, so locally the callback
    just reports "No user information received from OAuth2 provider".
  - **For local testing**, use the development-only `netid` shortcut on `POST /auth/login`
    (`LoginRequest.netid`, accepted only when `APP_ENV=development`), or use guest and local
    accounts.
  - Even with a proxy, the backend sends the browser back to `FRONTEND_URL` (default
    `http://localhost:8080`) plus `redirect_to`, and only `/host/login` and `/player/login` are
    allowed (`_ALLOWED_REDIRECT_PATHS`). Under `npm run dev` (port 5174), the return lands on the
    nginx origin, whose sessionStorage has no `joinRoomCode`, so the player ends up on `/join`.
  - NamePage's link also hardcodes the `/player/` prefix.
- **A host logged in on the same browser can't easily join as a guest (production).**
  - Under nginx, `/host/` and `/player/` share `localStorage.token`. A host's valid token makes
    NamePage hide the toggle, **including Guest**, and show only "Join Game" as that account.
  - What happens next depends on `authorise_player`: an **admin** joins as itself; a non-admin
    host who isn't allowed to play gets the full-screen "You are not enrolled…" error (see
    `./game/CLAUDE.md`).
  - The stored token includes the user's `role`, which a fix could check (for example, offering
    "Join as guest instead").
  - Conversely, a guest join overwrites the host's login, and the player's "Play Again" deletes it.
- **JoinPage hides the real error.** It catches every failure and always shows "Room not found.
  Check the code and try again.". The ping's real failures are:
  - 404 "Room '…' not found", whether the room never existed or has expired from Redis;
  - 409 "This game has already ended";
  - 5xx;
  - a network error.

  The ping has no rate limit. **Showing the real reason needs two changes:** `apiFetch` has to read
  the backend's `message` (see `../lib/CLAUDE.md`), *and* JoinPage has to display `err.message`
  instead of its fixed text.
- **The ping reports the Redis room status**: `LOBBY` before the game starts and `IN_PROGRESS`
  during it. Both count as joinable. Before the Gotcha 0 fix, it wrongly reported `LOBBY` mid-game.
- **NamePage's error text loses the backend message.** Errors come through `apiFetch`, which reads
  only `detail`, so guest join's 404 "Room '…' not found or has expired" and 409 "This game has
  already ended" show as `HTTP 404` / `HTTP 409`.
- **"Already signed in" is decided only by expiry.** `isAuthenticated` checks that a token exists
  and hasn't expired, not who it belongs to or whether the server still accepts it. Whether that
  account may play is decided later, when `GameLayout` joins the room.
- **The guest form remembers the last person.** `playerName` and `playerEmail` are never cleared,
  so on a shared classroom device the next student sees the previous student's name and email
  prefilled.
- **LoginPage depends on the exact URL format the backend builds**: `?from=oauth2`, optional
  `&error=`, and `#oauth2_data=` URL-encoded JSON containing `temp_token`. That format is produced by
  the HTML redirect script in `backend/app/routers/auth.py`'s `oauth2_callback`. Change both sides
  together.
- **Hand-styled controls (T9 made their colours tokens, not their structure):**
  - the mode toggle (`bg-accent text-on-accent` when selected);
  - the NetID button, which is a raw `<a>` styled to look like a `Button`;
  - LoginPage's plain `<button>` for "Back to join".
