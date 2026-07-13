"""
Routing policy: turn a classification into a concrete model.

Precedence, highest first:
  1. manual override        — the user said so
  2. session hysteresis     — don't flap mid-task
  3. bucket → tier table    — the default
then low-confidence escalation (can only raise), then the ceiling (can only lower, and
always wins).
"""

from dataclasses import dataclass
from typing import Optional

from router.config import RoutingConfig
from router.core.classifier import Classification
from router.core.override import Override
from router.core.pricing import lookup_pricing


@dataclass(frozen=True)
class Decision:
    tier: str
    model: str
    reason: str
    overridden: bool
    thinking_budget: Optional[int] = None


def _ceiling_rank(requested_model: str, config: RoutingConfig) -> Optional[int]:
    """
    The most expensive tier we are allowed to pick.

    The client's chosen model is a ceiling, never a floor (docs/DECISIONS.md D3). If the
    requested model is one of our configured tiers, that tier is the cap. Otherwise fall
    back to comparing input price, so an unrecognized-but-cheap model still can't be
    silently upgraded into an expensive one.
    """
    tier_name = config.tier_of_model(requested_model)
    if tier_name is not None:
        return config.rank(tier_name)

    requested_price = lookup_pricing(requested_model)
    if requested_price is None:
        return None  # Unknown and unpriceable — no basis to cap. Fail open.

    affordable = [
        config.rank(name)
        for name, tier in config.tiers.items()
        if (p := lookup_pricing(tier.model)) is not None
        and p["input"] <= requested_price["input"]
    ]
    return max(affordable) if affordable else None


def decide(
    classification: Classification,
    requested_model: str,
    config: RoutingConfig,
    override: Optional[Override] = None,
    sticky_tier: Optional[str] = None,
) -> Decision:
    reasons: list[str] = []
    overridden = False

    if override is not None and override.tier in config.tiers:
        rank = config.rank(override.tier)
        overridden = True
        reasons.append(f"override:{override.source}")
    else:
        if override is not None:
            reasons.append(f"override-ignored:unknown-tier:{override.tier}")

        rank = config.rank(config.buckets[classification.bucket.value])
        reasons.append(f"bucket:{classification.bucket.value}")

        # Uncertainty is resolved upward, never downward (PRD §9, trust risk).
        if classification.confidence < config.low_confidence_threshold:
            escalated = min(rank + 1, len(config.order) - 1)
            if escalated != rank:
                reasons.append(f"low-confidence:{classification.confidence:.2f}")
                rank = escalated

        # Don't flap mid-task: an escalated conversation stays escalated.
        if config.hysteresis_enabled and sticky_tier in config.tiers:
            sticky_rank = config.rank(sticky_tier)
            if sticky_rank > rank:
                reasons.append(f"sticky:{sticky_tier}")
                rank = sticky_rank

    # The ceiling is applied last and always wins — including over an explicit override.
    # The router exists to lower bills; it must never be the reason one goes up.
    ceiling = _ceiling_rank(requested_model, config)
    if ceiling is not None and rank > ceiling:
        reasons.append("capped-at-requested-model")
        rank = ceiling

    tier = config.tiers[config.order[rank]]
    return Decision(
        tier=tier.name,
        model=tier.model,
        reason=" ".join(reasons),
        overridden=overridden,
        thinking_budget=tier.thinking_budget,
    )
