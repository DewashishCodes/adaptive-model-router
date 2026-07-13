"""
Observe an SSE stream to recover the usage block, without altering a single byte of it.

Anthropic splits usage across two events:
  message_start  → usage.input_tokens   (the whole prompt, known up front)
  message_delta  → usage.output_tokens  (the running total, final value on the last one)

We read those and stay out of the way. See docs/DECISIONS.md D6 for why this observes
rather than re-serializes.
"""

import json

from router.core.cost import Usage


class UsageCapture:
    """
    Feed it raw stream chunks; read `.usage` when the stream ends.

    Chunk boundaries do not respect line boundaries, so it buffers a partial trailing
    line between feeds. It must never raise — a malformed or truncated stream costs us a
    log row, not the user's response.
    """

    def __init__(self) -> None:
        self._buffer = b""
        self.input_tokens = 0
        self.output_tokens = 0

    @property
    def usage(self) -> Usage:
        return Usage(input_tokens=self.input_tokens, output_tokens=self.output_tokens)

    def feed(self, chunk: bytes) -> None:
        self._buffer += chunk
        # Keep the trailing fragment: it is an incomplete line until the next chunk lands.
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            if line.startswith(b"data:"):
                self._consume(line[5:].strip())

    def _consume(self, payload: bytes) -> None:
        try:
            event = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(event, dict):
            return

        kind = event.get("type")
        if kind == "message_start":
            usage = (event.get("message") or {}).get("usage") or {}
            self.input_tokens = usage.get("input_tokens", 0) or 0
            self.output_tokens = usage.get("output_tokens", 0) or 0
        elif kind == "message_delta":
            usage = event.get("usage") or {}
            # message_delta carries the running total, so the last one wins.
            self.output_tokens = usage.get("output_tokens", self.output_tokens) or self.output_tokens
            if "input_tokens" in usage:
                self.input_tokens = usage["input_tokens"] or self.input_tokens
