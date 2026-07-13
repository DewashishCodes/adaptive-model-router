# Architectural Decisions

One entry per choice that would otherwise get re-litigated. Newest last.

---

## D1 — Standalone repo, not a TokenWatch module

TokenWatch's roadmap lists "model router" as its own Phase 3 item. We build it standalone anyway.

**Why:** the PRD's whole positioning is *tool- and provider-agnostic*. Living inside a cost-analytics
SaaS couples the router's adoption to that product's adoption and quietly kills the "works with any
client, any provider" pitch. The router should be adoptable by someone who has never heard of
TokenWatch.

**Consequence:** the pricing table is *copied* from `tokenwatch/sdk/tokenwatch/pricing.py`, not
imported. Duplication is the correct trade here; a shared package would recreate the coupling.

---

## D2 — Anthropic Messages API shape first

**Why:** it makes Claude Code a one-line integration (`ANTHROPIC_BASE_URL`), which is the only way to
execute the PRD's §10 validation plan — dogfood against real personal usage and produce the cost-saved
case study. An OpenAI-compatible surface is broader but can't be dogfooded as directly.

**Consequence:** the internal request model is Anthropic-shaped for now. Phase 4's multi-provider work
introduces a normalizing adapter layer; we deliberately do not build that abstraction yet.

---

## D3 — The requested model is a ceiling, never a floor

The router may only route *down* from what the client asked for. It will never silently upgrade a
Sonnet request to Opus.

**Why:** trust. A router that can raise your bill is a router nobody enables. Downgrades cost money
only when they're wrong; upgrades cost money every single time they fire.

---

## D4 — Fail open, always

Any router-internal error (classifier exception, malformed config, missing pricing row) forwards the
request unmodified on the client's original model.

**Why:** the router sits in the critical path of the user's editor. A bug in a cost optimization must
never be able to break someone's coding session. The worst acceptable outcome of a router failure is
that the user pays what they would have paid without us.

---

## D5 — Session hysteresis is on by default

Routing decisions are per-request, but a conversation fingerprint (hash of system prompt + first user
message) carries a sticky tier for N turns.

**Why:** this answers PRD §11's first open question. Pure per-message routing flaps: a hard task
escalates to `top`, then the very next mechanical tool-result turn drops to `cheap` — mid-reasoning,
with the hard context still live. Stickiness costs a little savings and buys a lot of coherence.

**Consequence:** it's a config flag (`hysteresis.enabled`), so the decision log can settle the question
with data rather than argument.

---

## D6 — Streaming is byte-for-byte passthrough

We relay upstream SSE chunks unmodified and only *observe* the terminal `message_delta` to capture the
usage block for cost logging.

**Why:** clients parse SSE strictly, and re-serializing events is a rich source of subtle breakage
(event ordering, ping frames, partial JSON deltas). Observing is safe; rewriting is not.
