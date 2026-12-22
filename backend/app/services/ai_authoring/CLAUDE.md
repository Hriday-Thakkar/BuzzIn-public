# backend/app/services/ai_authoring/

## Purpose

AI quiz authoring (spec: `docs/plans/ai-quiz-authoring.md`). Turns source text into a **draft** quiz
in the game import format using a provider, validates and grounds every question, and returns it for
human review. It never creates a Game and never touches MySQL; saving goes through the existing
import endpoints.

## Contents

- **`schemas.py`** — `GenerationOptions`; `RawQuestion`/`RawDraft`, the **flat** shape Gemini is asked
  for (no field has a default, so Vertex accepts it as `response_schema`); the HTTP models.
- **`provider.py`** — `ProviderRequest`/`ProviderResult`, the `Provider` protocol, `AIProviderError`
  (a kind + HTTP status + exception class name; never an upstream message), `effective_provider_name`
  (`vertex` only when asked for AND `GOOGLE_CLOUD_PROJECT` is set, else `mock`), `get_provider`,
  `log_startup_status` (called from `main.py`).
- **`mock_provider.py`** — deterministic, free. Markers in the SOURCE text: `[[MOCK:MALFORMED]]`,
  `[[MOCK:BAD_EXCERPT]]`, `[[MOCK:SLOW]]`, `[[MOCK:ERROR]]`.
- **`vertex_provider.py`** — Gemini via `google-genai`: `genai.Client(vertexai=True, project,
  location)`, no API key, Application Default Credentials. Lazy SDK import, injectable client, no
  retries, timeout in ms on `HttpOptions` plus `asyncio.wait_for`, token usage incl. thinking tokens,
  truncated-JSON salvage, `classify_exception`.
- **`prompt.py`** — system text + options + the source inside `<source_document>` tags; `neutralise`
  stops text from opening or closing a delimiter tag.
- **`pipeline.py`** — `build_question` (flat -> import format, drop-vs-clamp rules, integer
  multi_select split, deterministic option shuffle), `QuestionCreate` validation, excerpt grounding,
  de-duplication (prompt similarity, plus same-type/same-excerpt rewordings), quality drops
  (fill-in answer visible in its own prompt, formula/symbol answers, classroom numeric target not
  in its excerpt), per-type minimums (`GenerationOptions.min_per_type`: slots stay reserved for a
  type below its minimum, repair rounds ask only for the missing types, held-back questions backfill
  if a minimum cannot be met and `build_notes` says so), `run_generation` (max 3 provider calls, asks only for the missing count),
  `build_notes`.
- **`extraction.py`** — `.txt`/`.md` (strict UTF-8), `.pdf` (`pypdf`), `.pptx` and `.docx` (stdlib `zipfile` +
  `xml.etree`; DOCTYPE/ENTITY refused, bounded unzip, slide count uses `AI_MAX_PDF_PAGES`) to clean text with limits.
- **`rate_limit.py`**, **`source_store.py`**, **`cost.py`**, **`errors.py`**, **`service.py`**
  (limits, semaphore, per-user in-flight cap, response assembly).

## How it fits in

`routers/ai_authoring.py` calls `service.generate_draft` / `regenerate_question`. Validation is
`schemas.admin.QuestionCreate`, the same validator `game_service.import_game_bundle` uses. Redis comes
from `redis_client.get_redis`. Tests: `tests/unit/test_ai_authoring_*.py` (no network, fake Vertex
client) and `tests/integration/test_ai_authoring*.py` (mock stack; the live test needs `RUN_LIVE_AI=1`).

## Gotchas

- **Never log source text, prompts, answers, the project id or credentials.** Logs carry ids, counts,
  token usage and exception class names only.
- **`Settings()` reads `.env`.** Unit tests build `Settings(_env_file=None, ...)`; `.env` here sets
  `LLM_PROVIDER=vertex`.
- **Points must make `is_correct` reachable** (`calculate_score`): the correct multiple_choice /
  true_false option gets exactly `points_value`, multi_select shares are integers summing to it.
- **A COMPLETENESS question has no answer key**; the builder ignores the model's correct-answer fields.
- **Grounding proves the excerpt exists in the source, not that it supports the answer.** The human
  review step is mandatory by design.
- **In-flight set and semaphore are per process.** Fine for one uvicorn worker; use Redis for more.
