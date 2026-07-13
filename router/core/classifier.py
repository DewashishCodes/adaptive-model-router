"""
Heuristic complexity classifier.

Pure functions over the request body — no I/O, no model call, no network. That is what
keeps it inside the PRD's <250ms latency budget with room to spare, and it is why the
Phase 2 learned classifier will keep this module as its fast path rather than replace it.
"""

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Bucket(str, Enum):
    TRIVIAL = "trivial"
    SIMPLE = "simple"
    MODERATE = "moderate"
    COMPLEX = "complex"


@dataclass(frozen=True)
class Classification:
    bucket: Bucket
    confidence: float  # 0..1. Low confidence escalates the tier — never lowers it.
    signals: list[str] = field(default_factory=list)


# Words that mean "this needs real reasoning".
ESCALATORS = {
    "refactor", "architect", "architecture", "design", "debug", "why", "race",
    "deadlock", "concurrency", "optimize", "redesign", "investigate", "root cause",
    "trade-off", "tradeoff", "security", "vulnerability", "algorithm", "migrate",
    "schema", "performance", "leak", "corrupt", "flaky", "intermittent",
}

# Words that mean "just do the mechanical thing".
DE_ESCALATORS = {
    "yes", "y", "ok", "okay", "sure", "continue", "go ahead", "proceed", "run it",
    "lgtm", "looks good", "next", "again", "retry", "thanks", "done", "commit",
    "rename", "typo", "format", "lint",
}

_WORD = re.compile(r"[a-z][a-z-]*")

# A short turn is a nudge; a long one is a specification.
_TRIVIAL_CHARS = 24
_SHORT_CHARS = 120
_LONG_CHARS = 600


def _text_of(message: dict[str, Any]) -> str:
    """Flatten a message's content to plain text, ignoring non-text blocks."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = [
        block.get("text", "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    return "\n".join(parts)


def _blocks(message: dict[str, Any]) -> list[dict[str, Any]]:
    content = message.get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def is_tool_result_only(message: dict[str, Any]) -> bool:
    """
    The mechanical turn: the client is handing back a tool result and nothing else.

    This is the single highest-value signal in the whole classifier. In a real agentic
    session these turns are most of the volume — "here is the file you asked to read",
    "the command exited 0" — and they almost never need a frontier model to continue.
    """
    blocks = _blocks(message)
    if not blocks:
        return False
    return all(b.get("type") == "tool_result" for b in blocks)


def classify(body: dict[str, Any]) -> Classification:
    messages = [m for m in body.get("messages", []) if isinstance(m, dict)]
    signals: list[str] = []

    if not messages:
        return Classification(Bucket.MODERATE, 0.3, ["no-messages"])

    last = messages[-1]
    text = _text_of(last).strip()
    words = set(_WORD.findall(text.lower()))
    lowered = text.lower()

    # --- Hard overrides: explicit markers that the client itself thinks this is hard. ---
    thinking = body.get("thinking")
    if isinstance(thinking, dict) and thinking.get("type") == "enabled":
        return Classification(Bucket.COMPLEX, 1.0, ["thinking-enabled"])

    # --- Highest-signal heuristic: the mechanical tool-result turn. ---
    if is_tool_result_only(last):
        signals.append("tool-result-only")
        # A tool result that carried an error is the start of a debugging problem,
        # not the continuation of a mechanical one. Do not send that to the cheap tier.
        if any(b.get("is_error") for b in _blocks(last)):
            signals.append("tool-error")
            return Classification(Bucket.MODERATE, 0.7, signals)
        return Classification(Bucket.TRIVIAL, 0.9, signals)

    # --- Keyword signals. ---
    hits = ESCALATORS & words
    # De-escalators only count as a phrase-level match: "yes" as a bare turn is a
    # confirmation, but "yes" inside a paragraph means nothing.
    is_confirmation = lowered in DE_ESCALATORS or (
        len(text) <= _TRIVIAL_CHARS and any(lowered.startswith(d) for d in DE_ESCALATORS)
    )

    if hits:
        signals.append(f"escalators:{','.join(sorted(hits))}")
    if is_confirmation:
        signals.append("confirmation")

    # --- Structural signals. ---
    depth = len(messages)
    is_first_turn = depth <= 1
    if is_first_turn:
        signals.append("first-turn")
    signals.append(f"len:{len(text)}")

    # --- Resolve. ---
    # A bare confirmation is trivial regardless of anything else, unless it is somehow
    # also carrying escalator words — in which case it is not really a confirmation.
    if is_confirmation and not hits:
        return Classification(Bucket.TRIVIAL, 0.9, signals)

    if hits:
        # Several hard-topic words co-occurring is a strong signal on its own — "why does
        # the worker deadlock" is a hard question at any length. One word could be an
        # offhand mention; two rarely are.
        if len(hits) >= 2:
            return Classification(Bucket.COMPLEX, 0.8, signals)
        # A single escalator plus a substantial prompt is the clearest "hard task" shape.
        if len(text) >= _SHORT_CHARS or is_first_turn:
            return Classification(Bucket.COMPLEX, 0.85, signals)
        # A single escalator in a terse turn — could be "debug this" (hard) or an offhand
        # mention. Genuinely ambiguous, so say so and let the policy escalate.
        return Classification(Bucket.MODERATE, 0.45, signals)

    if len(text) >= _LONG_CHARS:
        signals.append("long-prompt")
        return Classification(Bucket.COMPLEX, 0.7, signals)

    if is_first_turn:
        # Opening a task with no escalator words. It sets up whatever comes next, so it
        # carries more weight than a mid-conversation turn of the same length.
        return Classification(Bucket.MODERATE, 0.6, signals)

    if len(text) <= _SHORT_CHARS:
        return Classification(Bucket.SIMPLE, 0.65, signals)

    return Classification(Bucket.MODERATE, 0.6, signals)
