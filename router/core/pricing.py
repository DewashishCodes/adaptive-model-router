"""
Model pricing table.

Ported from tokenwatch/sdk/tokenwatch/pricing.py (see docs/DECISIONS.md D1 — copied, not
imported, on purpose).

!! These rates are the input to every savings number this project reports. Verify them
   against the provider's public pricing page before quoting a case study. A wrong rate
   here does not break routing, it silently corrupts the report.
"""

from typing import Optional

# Cost in USD per 1,000,000 tokens.
MODEL_PRICING: dict[str, dict[str, float]] = {
    # Anthropic
    "claude-opus-4-8": {"input": 15.00, "output": 75.00},
    "claude-opus-4-6": {"input": 15.00, "output": 75.00},
    "claude-sonnet-5": {"input": 3.00, "output": 15.00},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00},
    "claude-haiku-4-5": {"input": 0.80, "output": 4.00},
    # OpenAI (via OpenRouter — Phase 4)
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "o3": {"input": 10.00, "output": 40.00},
    "o4-mini": {"input": 1.10, "output": 4.40},
    # Google
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},
    "gemini-2.5-flash": {"input": 0.075, "output": 0.30},
}


def lookup_pricing(model: str) -> Optional[dict[str, float]]:
    """Exact match first, then longest-prefix match so versioned model IDs still resolve."""
    if model in MODEL_PRICING:
        return MODEL_PRICING[model]
    best_key = max(
        (key for key in MODEL_PRICING if model.startswith(key)),
        key=len,
        default=None,
    )
    return MODEL_PRICING[best_key] if best_key else None


def calculate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """
    Cost in USD, rounded to 8 dp.

    Returns 0.0 for an unknown model. That is deliberate — an unpriced model must not
    crash a request. It shows up in the report as a zero-cost row, which is a visible
    signal that the pricing table needs a new entry.
    """
    pricing = lookup_pricing(model)
    if not pricing:
        return 0.0
    cost = (
        input_tokens / 1_000_000 * pricing["input"]
        + output_tokens / 1_000_000 * pricing["output"]
    )
    return round(cost, 8)
