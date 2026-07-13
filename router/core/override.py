"""
Manual override — PRD user story 3: "override the router's choice instantly, without
breaking my workflow."

Two ways in: a prefix on the message, or an X-Router-Tier header for clients that don't
type prose. The prefix is stripped from the forwarded body so the model never sees it.
"""

import copy
from dataclasses import dataclass
from typing import Any, Optional

# Longest first — "!!" must win before "!" gets a chance to match.
PREFIXES: list[tuple[str, str]] = [
    ("!!", "top"),
    ("!", "mid"),
    ("~", "cheap"),
]

HEADER = "x-router-tier"


@dataclass(frozen=True)
class Override:
    tier: str
    source: str  # "prefix" | "header"


def from_header(headers) -> Optional[Override]:
    value = headers.get(HEADER)
    return Override(tier=value.strip().lower(), source="header") if value else None


def _split_prefix(text: str) -> Optional[tuple[str, str]]:
    stripped = text.lstrip()
    for prefix, tier in PREFIXES:
        if stripped.startswith(prefix):
            return tier, stripped[len(prefix):].lstrip()
    return None


def from_body(body: dict[str, Any]) -> tuple[Optional[Override], dict[str, Any]]:
    """
    Look for a tier prefix on the last user message.

    Returns the override (if any) and the body to forward — with the prefix removed. The
    body is only copied when there is something to change, so the common no-override path
    stays free.
    """
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        return None, body

    last = messages[-1]
    if not isinstance(last, dict) or last.get("role") != "user":
        return None, body

    content = last.get("content")

    if isinstance(content, str):
        found = _split_prefix(content)
        if not found:
            return None, body
        tier, cleaned = found
        new_body = copy.deepcopy(body)
        new_body["messages"][-1]["content"] = cleaned
        return Override(tier=tier, source="prefix"), new_body

    if isinstance(content, list):
        # Only the first text block can carry the prefix — that's where a human types.
        for index, block in enumerate(content):
            if isinstance(block, dict) and block.get("type") == "text":
                found = _split_prefix(block.get("text", ""))
                if not found:
                    return None, body
                tier, cleaned = found
                new_body = copy.deepcopy(body)
                new_body["messages"][-1]["content"][index]["text"] = cleaned
                return Override(tier=tier, source="prefix"), new_body
            break

    return None, body


def detect(headers, body: dict[str, Any]) -> tuple[Optional[Override], dict[str, Any]]:
    """Header wins over prefix — it's the more explicit, machine-set signal."""
    header_override = from_header(headers)
    prefix_override, cleaned_body = from_body(body)

    # Strip the prefix regardless of which override we honor: it is UI, not content, and
    # must never reach the model.
    return (header_override or prefix_override), cleaned_body
