"""
Session hysteresis — resolves the PRD §11 open question ("per-message or session-level?").

The Messages API is stateless, so there is no session id to key on. We synthesize one: a
fingerprint of the system prompt plus the first user message, which is stable for the
lifetime of a conversation and changes when a new task begins.

Why stickiness at all: pure per-message routing flaps. A hard task escalates to `top`, then
the very next tool-result turn drops to `cheap` — mid-reasoning, with the hard context
still live. Stickiness costs a little savings and buys a lot of coherence.
"""

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Optional


def fingerprint(body: dict[str, Any]) -> str:
    system = body.get("system", "")
    if not isinstance(system, str):
        system = json.dumps(system, sort_keys=True)

    first_user = ""
    for message in body.get("messages", []):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            first_user = content if isinstance(content, str) else json.dumps(content, sort_keys=True)
            break

    digest = hashlib.sha256(f"{system}\x00{first_user}".encode("utf-8", "replace"))
    return digest.hexdigest()[:16]


@dataclass
class _Entry:
    tier: str
    turns_left: int
    expires_at: float


class SessionStore:
    """
    In-memory sticky-tier store, TTL'd.

    In-memory is right for Phase 1: it's a single local proxy, and losing state on restart
    just means the next turn re-classifies from scratch — which is a safe default, not a
    bug. Phase 3's multi-user service will need a real backing store.
    """

    def __init__(self, sticky_turns: int = 6, ttl_seconds: int = 1800, clock=time.monotonic):
        self._sticky_turns = sticky_turns
        self._ttl = ttl_seconds
        self._clock = clock
        self._entries: dict[str, _Entry] = {}

    def get(self, key: str) -> Optional[str]:
        """The sticky tier for this conversation, if one is still live."""
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.turns_left <= 0 or self._clock() >= entry.expires_at:
            del self._entries[key]
            return None
        return entry.tier

    def observe(self, key: str, tier: str) -> None:
        """
        Record the tier a turn actually used.

        Escalating refreshes the sticky window; holding at or below the sticky tier just
        burns one turn off it. That gives the intended asymmetry — escalation is easy to
        enter and slow to leave.
        """
        now = self._clock()
        entry = self._entries.get(key)

        if entry is None or entry.tier != tier:
            self._entries[key] = _Entry(tier, self._sticky_turns, now + self._ttl)
            return

        entry.turns_left -= 1
        entry.expires_at = now + self._ttl

    def decay(self, key: str) -> None:
        """Drop the sticky tier for a conversation (used when an override contradicts it)."""
        self._entries.pop(key, None)
