"""Token usage -> estimated USD. An estimate only: it uses the AI_COST_PER_M_* settings
(thinking tokens bill at the output rate and are counted in `output_tokens`)."""

from __future__ import annotations

from ...config import Settings, settings as default_settings


def estimate_cost_usd(
    input_tokens: int, output_tokens: int, cfg: Settings | None = None
) -> float:
    cfg = cfg or default_settings
    cost = (
        max(input_tokens, 0) * cfg.AI_COST_PER_M_INPUT_USD
        + max(output_tokens, 0) * cfg.AI_COST_PER_M_OUTPUT_USD
    ) / 1_000_000
    return round(cost, 6)
