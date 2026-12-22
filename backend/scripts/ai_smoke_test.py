"""
Live smoke test for AI quiz authoring (spec D11).

Run inside the backend container:

    docker compose exec backend python scripts/ai_smoke_test.py

It uses the configured provider code path to generate 3 tiny questions from a short
built-in paragraph and prints ONLY non-secret facts: provider, model, location,
whether the gcloud credentials folder is mounted and non-empty (yes/no), the number of
valid questions, token usage, estimated cost and PASS/FAIL with a one-line reason.
It never prints the project id, credentials or the prompt.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.services.ai_authoring.cost import estimate_cost_usd  # noqa: E402
from app.services.ai_authoring.pipeline import run_generation  # noqa: E402
from app.services.ai_authoring.provider import (  # noqa: E402
    AIProviderError,
    build_provider,
    effective_provider_name,
)
from app.services.ai_authoring.schemas import GenerationOptions  # noqa: E402

GCLOUD_DIR = Path("/root/.config/gcloud")
PARAGRAPH = (
    "The Great Barrier Reef is the world's largest coral reef system. It stretches for "
    "about 2,300 kilometres along the coast of Queensland, Australia. The reef is made "
    "of more than 2,900 individual reefs and was named a World Heritage Site in 1981. "
    "Rising ocean temperatures cause coral bleaching, which threatens the reef's survival."
)
REMEDY = {
    "auth": (
        "run `gcloud auth application-default login` on the host, set GCLOUD_CONFIG_DIR "
        "in .env, and check that the Vertex AI API is enabled with billing active"
    ),
    "quota": "wait a minute and retry, or check the Vertex AI quota for your project",
    "timeout": "retry; check network access to Google Cloud",
    "upstream": "retry later; check the Vertex AI service status",
    "unknown": "check the backend logs for the error class, and your Vertex AI access",
}


def _creds_mounted() -> bool:
    try:
        return GCLOUD_DIR.is_dir() and any(GCLOUD_DIR.iterdir())
    except OSError:
        return False


async def main() -> int:
    name, warning = effective_provider_name(settings)
    wanted = (settings.LLM_PROVIDER or "mock").strip().lower()
    print(f"provider:        {name}")
    print(f"model:           {settings.LLM_MODEL if name == 'vertex' else 'mock'}")
    print(f"location:        {settings.GOOGLE_CLOUD_LOCATION}")
    print(f"gcloud mounted:  {'yes' if _creds_mounted() else 'no'}")

    if wanted == "vertex" and name != "vertex":
        print("valid questions: 0")
        print(
            "PASS/FAIL:       FAIL: LLM_PROVIDER=vertex but GOOGLE_CLOUD_PROJECT is empty"
        )
        print(
            "remedy:          set GOOGLE_CLOUD_PROJECT in .env and restart the backend"
        )
        return 1
    if warning:
        print(f"note:            {warning}")

    provider = build_provider(settings)
    options = GenerationOptions(
        count=3,
        setting="classroom",
        question_types=["multiple_choice", "true_false", "fill_in_the_blank"],
        difficulty="easy",
        grading_mode="ACCURACY",
    )
    try:
        outcome = await run_generation(
            provider,
            options=options,
            count=3,
            source=PARAGRAPH,
            timeout_seconds=settings.AI_REQUEST_TIMEOUT_SECONDS + 2,
        )
    except AIProviderError as exc:
        print("valid questions: 0")
        print(
            f"PASS/FAIL:       FAIL: provider error ({exc.kind}, {exc.cause_class or 'n/a'}, HTTP {exc.upstream_status or 'n/a'})"
        )
        print(f"remedy:          {REMEDY.get(exc.kind, REMEDY['unknown'])}")
        return 1

    n = len(outcome.accepted)
    cost = (
        0.0
        if name == "mock"
        else estimate_cost_usd(outcome.input_tokens, outcome.output_tokens, settings)
    )
    print(f"valid questions: {n}")
    print(f"input tokens:    {outcome.input_tokens}")
    print(f"output tokens:   {outcome.output_tokens}")
    print(f"est. cost (USD): {cost:.6f}")
    if n == 3:
        suffix = " (mock: no Gemini call was made)" if name == "mock" else ""
        print(f"PASS/FAIL:       PASS: 3 valid, grounded questions{suffix}")
        return 0
    print(f"PASS/FAIL:       FAIL: only {n} of 3 questions passed validation")
    print(
        "remedy:          retry once; if it persists check LLM_MODEL and the backend logs"
    )
    return 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    raise SystemExit(asyncio.run(main()))
