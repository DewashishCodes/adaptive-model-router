from dataclasses import dataclass
from typing import Any

from router.core.pricing import calculate_cost


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class CostReport:
    actual: float  # what the routed model cost
    baseline: float  # what the client's requested model would have cost
    saved: float  # baseline - actual. Negative means routing lost money.


def usage_from_response(payload: dict[str, Any]) -> Usage:
    """Pull the usage block out of a non-streaming /v1/messages response."""
    usage = payload.get("usage") or {}
    return Usage(
        input_tokens=usage.get("input_tokens", 0) or 0,
        output_tokens=usage.get("output_tokens", 0) or 0,
    )


def compute(requested_model: str, chosen_model: str, usage: Usage) -> CostReport:
    """
    Price the same token counts twice: once on the model we used, once on the model the
    client asked for. The difference is the entire case study.

    Using the observed token counts for the baseline is an approximation — a stronger model
    might have produced a different number of output tokens. It is the only baseline
    available without double-billing every request, and it is the honest one to report,
    so keep this assumption visible when the numbers get quoted.
    """
    actual = calculate_cost(chosen_model, usage.input_tokens, usage.output_tokens)
    baseline = calculate_cost(requested_model, usage.input_tokens, usage.output_tokens)
    return CostReport(actual=actual, baseline=baseline, saved=round(baseline - actual, 8))
