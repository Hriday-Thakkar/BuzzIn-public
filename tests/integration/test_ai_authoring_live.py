"""
One REAL Gemini generation (spends a few cents of Google Cloud credit). Skipped unless
RUN_LIVE_AI=1 and the stack reports provider "vertex":

    docker compose up -d --build        # LLM_PROVIDER=vertex in .env, signed in with gcloud
    RUN_LIVE_AI=1 python -m pytest tests/integration/test_ai_authoring_live.py -q

Generates 3 questions, checks they validate (the import endpoint is the validator) and
that the draft imports as a game.
"""
from __future__ import annotations

import io
import json
import os

import httpx
import pytest

from .test_ai_authoring import SOURCE, auth, bundle_from, generate, options

pytestmark = pytest.mark.skipif(os.environ.get("RUN_LIVE_AI") != "1", reason="set RUN_LIVE_AI=1 to spend real Gemini credit")


def test_live_generation_validates_and_imports(base_url, host_setup):
    t, c = host_setup["token"], host_setup["course_id"]
    cfg = httpx.get(f"{base_url}/api/authoring/config", headers=auth(t), timeout=10.0).json()
    if cfg["provider"] != "vertex":
        pytest.skip(f"stack reports provider {cfg['provider']!r}, not 'vertex'")
    r = generate(base_url, t, c, opts=options(count=3, question_types=["multiple_choice", "true_false", "fill_in_the_blank"], difficulty="easy"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["provider"] == "vertex" and d["produced"] >= 1
    assert d["usage"]["input_tokens"] > 0 and d["usage"]["output_tokens"] > 0
    assert d["usage"]["estimated_cost_usd"] > 0
    for q in d["questions"]:
        assert q["meta"]["source_excerpt"] in " ".join(SOURCE.split())
    imp = httpx.post(
        f"{base_url}/api/game/games/import", params={"course_id": c},
        files={"file": ("ai-quiz.json", io.BytesIO(json.dumps(bundle_from(d)).encode()), "application/json")},
        headers=auth(t), timeout=30.0,
    )
    assert imp.status_code == 201, imp.text
