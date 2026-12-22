# backend/app/common/

## Purpose

Shared HTTP plumbing that every router relies on: FastAPI auth dependencies, the app's error
types and the handlers that turn them into JSON, structured-logging setup, and the rate
limiter. There is **no business logic here**. Nothing in this directory knows about games,
courses or questions. Real-time (Socket.io) code does **not** use this directory's auth or
error handling. See `../websocket/CLAUDE.md`.

**Two kinds of role. Don't mix them up:**
- **Platform role:** `User.role`, one of `ADMIN` / `USER` / `GUEST` (`../models/user.py`). This
  is the only kind checked here.
- **Course role:** `UserCourseAccess.role`, one of `HOST` / `PLAYER`. It is per (user, course)
  (`../models/course.py`) and is checked in services. "Host" in this doc always means a course
  HOST, i.e. a `USER` (or `ADMIN`) with a `HOST` row for that course.

**Tokens.** RS256 JWTs from `../services/auth_service.py`. Every token carries `sub` (user id),
`token_type`, `iat` and `exp`. Access tokens also carry `role`. The types are:
- `access`: 2 hours.
- `refresh`: 7 days, sent in a cookie.
- `temp`: 15 minutes, handed out by the OAuth callback and swapped for an access token at
  `POST /api/auth/exchange-temp`.

## Contents

- **`dependencies.py`** — FastAPI `Depends` helpers that answer "who is calling, and are they
  allowed?"
  - `_token_from_request` returns the JWT from an `Authorization: Bearer …` header, or failing
    that from an `access_token` cookie, or `None`. Despite the leading underscore,
    `../routers/auth.py` imports it directly for `POST /exchange-temp`.
  - `get_current_user` requires a token, decodes it with `auth_service.decode_token`, and checks
    that `token_type` is `"access"` or `"temp"`. It then loads the `User` by the `sub` claim.
    A missing token, a bad or expired token, a wrong type, or an unknown user each raise
    `UnauthorizedError` (401). The exception: a correctly signed token with no `sub` claim
    raises `KeyError`, which becomes a 500 (see Gotchas).
  - `require_admin` builds on `get_current_user` and allows only `role == "ADMIN"` (else 403).
  - `require_user` builds on `get_current_user` and rejects `role == "GUEST"` (403). It is a
    **denylist**: anything that isn't `GUEST` gets through, which today means `USER` and `ADMIN`.
    It is the gate for every host-capability endpoint in `../routers/game.py`, but it does not
    check course access (see "Writing a course-HOST-only endpoint").
  - `get_refresh_token` reads the `refresh_token` cookie (else 401). Used only by
    `/api/auth/refresh`.
- **`exceptions.py`** — the app's error vocabulary.
  - `BuzzerError(code, message, status_code=400)` is the base class. Subclasses fix the code and
    status: `NotFoundError` (404 `NOT_FOUND`), `ForbiddenError` (403 `FORBIDDEN`),
    `UnauthorizedError` (401 `UNAUTHORIZED`), `ConflictError` (409 `CONFLICT`). T8's image
    pipeline adds `PayloadTooLargeError` (413 `PAYLOAD_TOO_LARGE`), `UnsupportedMediaError`
    (415 `UNSUPPORTED_MEDIA_TYPE`) and `InvalidReferenceError` (422 `INVALID_IMAGE_REFERENCE`);
    these three pass plain status codes, because Starlette 1.x deprecated the 413/422 constant
    names.
  - `register_exception_handlers(app)` installs three handlers:
    1. any `BuzzerError` is logged at WARNING as `app_error` (code, message, URL) and becomes
       `{"error": code, "message": message}` with its status;
    2. a Pydantic `RequestValidationError` is logged at WARNING as `validation_error` and becomes
       422 `{"error": "VALIDATION_ERROR", "detail": [...]}`. Note that the key is `detail`, not
       `message`. This goes through `jsonable_encoder` on purpose; the comment explains why
       skipping it turns validation errors into opaque 500s. It then goes through `_finite`,
       which turns NaN / Infinity floats into text: a client can send those JSON literals, the
       error details echo the offending `input`, and `JSONResponse` refuses to render a
       non-finite float, which used to make a failed validation a 500;
    3. any other exception is logged at ERROR with its traceback (`unhandled_error`) and becomes
       500 `{"error": "INTERNAL_ERROR", "message": "An unexpected error occurred"}`.
- **`logging.py`** — `configure_logging()` sets up `structlog` (ISO timestamps, log level,
  logger name):
  - development (`settings.is_development`): DEBUG level with the colored console renderer;
  - any other `APP_ENV`: INFO level with the JSON renderer, and `uvicorn.access` is silenced to
    WARNING unless stress-test mode (`settings.is_stress_test_mode`) is on.
- **`rate_limit.py`** — the shared `slowapi` `limiter`. Its key function `_rate_limit_key`:
  - development: returns a fresh UUID per request, so **no limit ever trips**;
  - when `STRESS_TEST_KEY` is set and the request's `X-Stress-Key` header matches: also a fresh UUID;
  - any other `APP_ENV`, without a valid stress key: `slowapi.util.get_remote_address`, i.e. `request.client.host`. That is the peer
    address uvicorn sees. Behind a reverse proxy, it is the proxy's IP unless uvicorn is told
    to trust that proxy's forwarded headers (see Gotchas).

  `settings` is imported *inside* `_rate_limit_key` rather than at the top of the module. Leave
  it there: it avoids an import cycle at startup.

  **Environment toggles** (all from `../config.py` `settings`):
  - `is_development` is `APP_ENV == "development"`. `APP_ENV` defaults to `"development"`, and
    `docker-compose.yml` sets it explicitly for the backend container.
  - `is_stress_test_mode` is `bool(STRESS_TEST_KEY)`. `STRESS_TEST_KEY` is an env var and is empty
    by default.

  Limits are applied with decorators in `../routers/auth.py`: `login` 5 per 15 minutes,
  `exchange_temp` 10 per minute, `guest_join` 10 per 15 minutes.
- **`__init__.py`** — empty.

## Walkthrough: life of an authenticated HTTP request

Example: a signed-in `USER` (who is HOST of some courses) calls `GET /api/game/my-courses`.

1. **Startup (once).** Everything in this step runs at module level when `../main.py` is
   imported, not in the `lifespan` hook (that hook only handles Redis and admin bootstrap).
   `main.py` calls `configure_logging()`, sets `app.state.limiter = limiter`, registers
   slowapi's own `RateLimitExceeded` handler, adds `SlowAPIMiddleware`, and calls
   `register_exception_handlers(app)`.
2. **Token extraction.** FastAPI resolves the route's `Depends(require_user)`. That needs
   `get_current_user`, which needs `_token_from_request`. The header wins over the cookie. In
   practice it's always the header: all three frontends send `Authorization: Bearer <token>` from
   `localStorage` (`frontend/*/src/lib/api.ts`).
3. **Decode and load.** `get_current_user` decodes the JWT and loads the `User` row through the
   request's DB session (`Depends(get_db)` from `../database.py`). A missing, invalid or expired
   token, a wrong token type, or a deleted user gives 401.
4. **Role gate.** `require_user` checks the **platform** role only. A GUEST gets 403.
5. **Handler runs.** The router does its work, usually by calling into `../services/`. Any
   **course-level** check ("is this user a HOST of this course?") happens there, not here.
   `my-courses` itself does no per-course check. Instead it filters: an `ADMIN` gets every
   course, and a `USER` gets only the courses where they have a `HOST` row.
6. **Errors.** If anything raises a `BuzzerError` subclass (router or service), the handler from
   `register_exception_handlers` turns it into JSON with the right status. An unexpected
   exception becomes a logged, generic 500.

```mermaid
flowchart TD
    A[HTTP request] --> B{"_token_from_request<br/>Bearer header, then access_token cookie"}
    B -- none --> E401[401 UNAUTHORIZED]
    B -- token --> C{"get_current_user<br/>decode JWT, type access/temp, load User"}
    C -- fails --> E401
    C -- user --> D{"require_admin / require_user<br/>platform role check"}
    D -- wrong role --> E403[403 FORBIDDEN]
    D -- ok --> R[Router handler, then services]
    R -- raises BuzzerError --> H["exception handler<br/>JSON error and code"]
    R -- unexpected exception --> E500[500 INTERNAL_ERROR, logged]
    R -- ok --> OK[2xx response]
```

## Writing a course-HOST-only endpoint

There's no `Depends` for this. Gate the route on platform role, then call the existing service
helper, `assert_host_can_use_course(db, user, course_id)` in `../services/game_service.py`.
It is already used by `create_room`. Don't write a new `UserCourseAccess` query.

```python
@router.post("/courses/{course_id}/thing")
async def do_thing(
    course_id: int,
    user: Annotated[User, Depends(require_user)],      # 401 / 403 for GUEST
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await game_service.assert_host_can_use_course(db, user, course_id)
    ...
```

What the helper does:
- **ADMIN bypasses the HOST check.** It only confirms that the course exists, and raises
  `NotFoundError` (404) if it doesn't.
- **USER** needs a `UserCourseAccess(user_id, course_id, role="HOST")` row, or it raises
  `ForbiddenError` (403). A course that doesn't exist also gives 403 for a USER, so it doesn't
  leak which course IDs exist.
- For game-scoped routes use `assert_host_can_use_game(db, user, game_id)`. It returns 404 if
  the game is missing, for everyone.

Session-scoped routes in `../routers/game.py` use a different test. They check
`user.role != "ADMIN" and session.host_user_id != user.id`, meaning "is this the user who opened
the room", which is not the same as course HOST. Choose the check that matches the resource.

## Note: AI authoring errors and rate limits

`services/ai_authoring/errors.py` defines its own `BuzzerError` subclasses (429, 502, 503, 422) so
this file's classes are unchanged. Its per-user hourly limit is a Redis counter in
`services/ai_authoring/rate_limit.py`, **not** `rate_limit.py` here: this directory's slowapi key
returns a fresh UUID in development, so it would never limit.

## How it fits in

- **Parent:** `backend/app/` (`../main.py` wires the logging, limiter and exception handlers at
  startup).
- **Consumers:** `../routers/` (see `../routers/CLAUDE.md`) imports the `require_*`
  dependencies and raises the exceptions. `../services/game_service.py` raises
  `NotFoundError`/`ForbiddenError`/`ConflictError` directly (see `../services/CLAUDE.md`).
- **Depends on:** `../services/auth_service.py` (`decode_token`, `get_user_by_id`),
  `../database.py` (`get_db`), `../models/user.py` (`User`), `../config.py` (`settings`).
- **Not used by:** `../websocket/`. Socket connections authenticate through their own
  `authenticate_socket` in `../websocket/middleware.py`, and socket errors are sent as an
  `error` event rather than an HTTP response.

## Gotchas

- **Only platform roles are enforced here (`ADMIN` / `USER` / `GUEST`).** Course-level roles
  (`UserCourseAccess.role == "HOST"` / `"PLAYER"`) are checked in `../services/game_service.py`
  (the `assert_host_can_use_*` helpers). `../routers/game.py` also filters by course role inline
  in its list queries. There is **no `require_course_host` dependency**. Any new course-scoped
  endpoint (for example T4, moving course/roster/game management into the host app, or T8,
  uploading and managing images; both are described in `instructions.md` at the repo root) must call the helper explicitly (see "Writing a course-HOST-only endpoint").
  `require_user` alone lets any non-guest through.
- **A token without `sub` gives a 500, not a 401.** `get_current_user` reads `payload["sub"]`
  directly. Our own tokens always include it, so this only happens with a forged token or one
  signed with the right key some other way. It is still a hole in the "auth failures are 401"
  contract.
- **`temp` tokens count as full authentication.** `get_current_user` accepts `token_type`
  `"temp"` as well as `"access"`. A temp token is the 15-minute token from the OAuth callback,
  meant only for `POST /api/auth/exchange-temp`. In practice it can call any `require_user`
  endpoint until it expires. **This looks unintended rather than required.** `exchange_temp`
  decodes the token itself and checks `token_type == "temp"`, so it doesn't rely on
  `get_current_user` accepting temp tokens. No issue tracks it yet. Treat it as a known quirk,
  don't build anything that depends on it, and fix it (in both copies, see next bullet) on its
  own `fix/` branch if the team decides to.
- **The `access_token` cookie fallback is effectively dead.** Nothing in the backend sets an
  `access_token` cookie. `../routers/auth.py` only sets `refresh_token` (httponly, scoped to
  `path="/api/auth"`). Don't assume cookie-based auth works for, say, `<img src>` requests.
  For T8, image URLs fetched by the browser won't carry the Bearer header, so image endpoints
  need either public access or a different auth design.
- **The auth logic is duplicated for sockets.** `../websocket/middleware.py`'s
  `authenticate_socket` repeats the decode, type check and load against `auth.token`, and raises
  `ValueError` instead of `UnauthorizedError`. If you change token rules (new type, new claim),
  change both copies.
- **These exception handlers only cover FastAPI routes.** Inside a Socket.io handler, a
  `BuzzerError` is just an exception. The gateway catches exceptions per call and emits
  `error` with `str(exc)` to the offending socket.
- **Rate-limit errors are shaped differently.** A rate-limited request is answered by slowapi's
  default `RateLimitExceeded` handler (registered in `../main.py`), not by
  `register_exception_handlers`. Clients get a 429 shaped like
  `{"error": "Rate limit exceeded: 5 per 15 minute"}`, with no `message` key.
- **Clients see four error-body shapes, not one:**

  | Source | Status | Body |
  |---|---|---|
  | `BuzzerError` subclasses | 401 / 403 / 404 / 409 | `{"error", "message"}` |
  | Pydantic validation | 422 | `{"error": "VALIDATION_ERROR", "detail": [...]}` |
  | Starlette/FastAPI `HTTPException` (unknown route 404, wrong method 405), handled by FastAPI's default handler, which this app doesn't override | 404 / 405 | `{"detail": "..."}` |
  | slowapi rate limit | 429 | `{"error": "Rate limit exceeded: ..."}` |

  The frontends' `api.ts` clients read `detail` for their error text, so for most `BuzzerError`s
  a user just sees `HTTP <status>`.
- **Behind a proxy, the per-IP limit may be per-proxy.** The key is `request.client.host`. The
  only uvicorn command in the repo (`docker-compose.yml`) passes no `--forwarded-allow-ips`.
  Uvicorn trusts `X-Forwarded-For` only from `127.0.0.1` by default, so a reverse proxy on
  another container IP would make every client share one limit bucket. Check how production is
  deployed before relying on per-client limits.
- **Rate limits are off in development** (one random key per request). The integration tests in
  `tests/integration/` run against the Docker stack, and `docker-compose.yml` sets
  `APP_ENV=development`, so **no test can trigger a 429** without changing that environment.
