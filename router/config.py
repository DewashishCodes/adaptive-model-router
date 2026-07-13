import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# Headers we must not copy from the client's request to the upstream one. Hop-by-hop
# headers plus the ones httpx recomputes. `host` in particular will point at the proxy
# and upstream will reject it.
_STRIPPED_REQUEST_HEADERS = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "upgrade",
    "accept-encoding",
}

# Same idea in reverse: these describe the upstream connection, not the payload, so
# relaying them to the client corrupts the response framing.
_STRIPPED_RESPONSE_HEADERS = {
    "content-length",
    "content-encoding",
    "connection",
    "keep-alive",
    "transfer-encoding",
}


@dataclass(frozen=True)
class Tier:
    name: str
    model: str
    thinking_budget: int | None = None


@dataclass(frozen=True)
class RoutingConfig:
    tiers: dict[str, Tier]
    buckets: dict[str, str]  # bucket name -> tier name
    order: list[str]  # tier names, cheapest first
    hysteresis_enabled: bool = True
    hysteresis_sticky_turns: int = 6
    hysteresis_ttl_seconds: int = 1800
    low_confidence_threshold: float = 0.5

    def tier_for_bucket(self, bucket: str) -> Tier:
        return self.tiers[self.buckets[bucket]]

    def rank(self, tier_name: str) -> int:
        """Position in the cheap→expensive ordering. Higher means more expensive."""
        return self.order.index(tier_name)

    def tier_of_model(self, model: str) -> str | None:
        """Which configured tier does this model belong to, if any."""
        for tier in self.tiers.values():
            if tier.model == model:
                return tier.name
        return None


@dataclass(frozen=True)
class Settings:
    upstream_base_url: str = "https://api.anthropic.com"
    db_path: str = "router.db"
    routing_config_path: str = "routing.yaml"
    disabled: bool = False
    request_timeout: float = 600.0
    routing: RoutingConfig | None = field(default=None, compare=False)


def load_routing(path: str | Path) -> RoutingConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))

    tiers = {
        name: Tier(
            name=name,
            model=spec["model"],
            thinking_budget=spec.get("thinking_budget"),
        )
        for name, spec in raw["tiers"].items()
    }

    order = raw["order"]
    buckets = raw["buckets"]

    unknown = set(buckets.values()) - set(tiers)
    if unknown:
        raise ValueError(f"routing.yaml maps buckets to undefined tiers: {sorted(unknown)}")
    if set(order) != set(tiers):
        raise ValueError("routing.yaml `order` must list every tier exactly once")

    hysteresis = raw.get("hysteresis", {})
    return RoutingConfig(
        tiers=tiers,
        buckets=buckets,
        order=order,
        hysteresis_enabled=hysteresis.get("enabled", True),
        hysteresis_sticky_turns=hysteresis.get("sticky_turns", 6),
        hysteresis_ttl_seconds=hysteresis.get("ttl_seconds", 1800),
        low_confidence_threshold=raw.get("low_confidence_threshold", 0.5),
    )


def load_settings() -> Settings:
    routing_path = os.getenv("ROUTING_CONFIG", "routing.yaml")
    routing = load_routing(routing_path) if Path(routing_path).exists() else None

    return Settings(
        upstream_base_url=os.getenv("UPSTREAM_BASE_URL", "https://api.anthropic.com").rstrip("/"),
        db_path=os.getenv("ROUTER_DB_PATH", "router.db"),
        routing_config_path=routing_path,
        disabled=os.getenv("ROUTER_DISABLED", "0") == "1",
        routing=routing,
    )


def forward_headers(headers) -> dict[str, str]:
    """Client → upstream. Auth headers pass straight through; we never read or store them."""
    return {k: v for k, v in headers.items() if k.lower() not in _STRIPPED_REQUEST_HEADERS}


def response_headers(headers) -> dict[str, str]:
    """Upstream → client, minus the framing headers Starlette will set itself."""
    return {k: v for k, v in headers.items() if k.lower() not in _STRIPPED_RESPONSE_HEADERS}
