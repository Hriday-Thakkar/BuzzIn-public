# backend/

## Purpose

The backend service: the `app/` Python package plus everything needed to build, configure,
migrate and lint it. The code itself lives in `app/`; this level is about **how it runs**.

## Contents

- **`app/`** (see `app/CLAUDE.md`): the FastAPI + Socket.io application. One ASGI app
  (`app.main:asgi_app`) serves the REST API under `/api` and the realtime game over `/socket.io`.
  MySQL is the durable record and Redis the live game. Its children are `routers/`, `services/`,
  `websocket/`, `models/`, `schemas/` and `common/`, each with its own `CLAUDE.md`, plus
  `migrations/` (Alembic).
- **`Dockerfile`**: `python:3.12-slim`, plus `gcc`, `default-libmysqlclient-dev` and `pkg-config`
  for the asyncmy and cryptography builds; installs `requirements.txt` and copies the source to
  `/app`. It has **no `CMD`**: `docker-compose.yml` supplies the command.
- **`requirements.txt`**: one list for runtime and tooling. Notes:
  - `bcrypt<4.0` is pinned on purpose: passlib 1.7 breaks with bcrypt 4 (the comment explains why);
  - `gunicorn` and `locust` are installed but **nothing in the repo uses them**;
  - `pytest`, `pytest-asyncio` and `httpx` ship in the runtime image too.
- **`alembic.ini`**: `script_location = app/migrations`, with `sqlalchemy.url` left empty;
  `app/migrations/env.py` fills it from the `DATABASE_URL` environment variable.
- **`scripts/generate_keys.py`**: generates an RS256 key pair and prints the base64 values to paste
  into `.env` as `JWT_PRIVATE_KEY` / `JWT_PUBLIC_KEY`.

## How to run

Run from the repo root. Docker commands need the stack up (`docker compose up`). Host commands
need the repo's virtual environment with `.env` loaded (see the README's first-time setup).

```bash
# Docker: the backend container, mounted at /app (./backend), with --reload
docker compose up --build                                   # after changing requirements.txt
docker compose exec backend alembic upgrade head            # apply migrations
docker compose run --rm backend alembic upgrade head        # same, on a fresh database
docker compose exec backend alembic revision --autogenerate -m "describe change"
docker compose exec backend python scripts/generate_keys.py

# Host: lint exactly as CI does (pinned version, no config file)
pip install "ruff==0.15.21"
ruff check backend/ scripts/ && ruff format --check backend/ scripts/

# Host: tests (the stack must be running; they talk to localhost:8000)
python -m pytest tests/integration/ -q            # add --fast for the timer-expiry cases
PYTHONPATH=backend python -m pytest tests/unit -q # unit tests import `app` directly
```

## AI authoring: two ways to run

```bash
# Real Gemini (needs `gcloud auth application-default login`, GCLOUD_CONFIG_DIR and GOOGLE_CLOUD_PROJECT in .env, LLM_PROVIDER=vertex)
docker compose up -d --build
docker compose exec backend python scripts/ai_smoke_test.py
# Free mock AI (what the integration tests use)
docker compose -f docker-compose.yml -f docker-compose.mock.yml up -d --build
```

`requirements.txt` gained `google-genai` and `pypdf`; `scripts/ai_smoke_test.py` prints only
non-secret facts. The backend container also mounts the gcloud folder read-only at
`/root/.config/gcloud`.

## How it fits in

- **Compose service `backend`:** built from this directory, run as
  `uvicorn app.main:asgi_app --reload --host 0.0.0.0 --port 8000` with `APP_ENV=development`,
  `.env` as its environment, and `./backend` mounted at `/app`. It starts once the `mysql` and
  `redis` services are healthy. nginx (`nginx/`) puts it and the three frontend builds on one origin
  at `localhost:8080`.
- **Tests** live at the repo root in `tests/`, not here: `tests/integration/` drives the live stack
  over HTTP and Socket.io; `tests/unit/` imports `app` in-process.
- **CI** (`.gitlab-ci.yml`) checks this directory only with ruff (plus the frontend type-check,
  SAST and secret detection). It does **not** run any tests.

## Gotchas

- **Migrations are manual.** Nothing runs `alembic upgrade head` at startup. On a fresh database
  the backend stays up and `bootstrap_admin` keeps retrying until the schema exists. A downgrade can
  destroy data (e.g. dropping a table); read the migration first.
- **Tests run from the host, not inside the container.** `tests/` isn't mounted into the backend
  container, and `pytest-cov` isn't installed, so `pytest --cov=app` inside the container fails.
- **Unit tests need `PYTHONPATH=backend`.** Without it, every test in `tests/unit/` errors with
  `ModuleNotFoundError: No module named 'app'` (checked: 10 errors without it, 10 passes with it).
- **CI runs no tests**, so a green pipeline says nothing about behaviour. Run the integration suite
  by hand before opening an MR.
- **The ruff version matters.** There is no ruff config, so the defaults of whatever version you run
  apply; CI pins 0.15.21, and a newer ruff reports dozens of errors on code CI accepts.
- **Compose runs in development mode:** `--reload`, the Swagger UI at `/api/docs`, the dev-only
  `netid` login shortcut, and no rate limits (so no test can trigger a 429). See
  `app/common/CLAUDE.md`.
- **Unset JWT keys mean per-process keys.** Without `JWT_PRIVATE_KEY`/`JWT_PUBLIC_KEY`, each process
  generates its own pair and every restart invalidates all tokens. Run `scripts/generate_keys.py`
  once and put the output in `.env`.
- **Changing `requirements.txt` needs a rebuild** (`docker compose up --build`); the source mount
  doesn't cover installed packages.
