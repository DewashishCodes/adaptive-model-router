import pytest

from router.config import RoutingConfig, Tier


@pytest.fixture
def routing() -> RoutingConfig:
    """The shipped routing table, inlined so tests don't depend on routing.yaml's contents."""
    return RoutingConfig(
        tiers={
            "cheap": Tier("cheap", "claude-haiku-4-5-20251001"),
            "mid": Tier("mid", "claude-sonnet-5"),
            "top": Tier("top", "claude-opus-4-8"),
        },
        buckets={"trivial": "cheap", "simple": "cheap", "moderate": "mid", "complex": "top"},
        order=["cheap", "mid", "top"],
        low_confidence_threshold=0.5,
    )


def user(text: str) -> dict:
    return {"role": "user", "content": text}


def tool_result(content: str = "file contents", is_error: bool = False) -> dict:
    block = {"type": "tool_result", "tool_use_id": "tu_1", "content": content}
    if is_error:
        block["is_error"] = True
    return {"role": "user", "content": [block]}
