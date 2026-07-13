# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

---

## What this is

An **adaptive model router**: a proxy that sits between an agentic client (Claude Code, Cursor) and
the model API, classifies each request by task complexity, and routes it to the cheapest model tier
that can still do the job. The client sees an ordinary Anthropic Messages API — integration is a
one-line `ANTHROPIC_BASE_URL` change, no plugin.

Full product spec in `docs/PRD.md`. Architectural choices and their rationale in `docs/DECISIONS.md`
— **read that before changing routing behavior**, it exists to stop settled decisions being re-argued.

Component map:

- `router/api/` — HTTP surface. Thin: parse, delegate, stream. No routing logic here.
- `router/core/` — the brain. Pure functions, no I/O: classifier, policy, override, session, pricing, cost.
- `router/services/` — everything with I/O: upstream HTTP, SQLite decision log.
- `router/cli/` — the savings report.
- `routing.yaml` — tier definitions and the bucket→tier table. **Config, not code.**

---

## Commands

```bash
uvicorn router.main:app --reload --port 8080   # dev proxy
python -m pytest tests/ -v                     # all tests (no credentials needed)
python -m pytest tests/test_classifier.py -v   # single file
python -m router.cli.report                    # savings / override / latency report
```

Tests mock upstream at the service boundary (`httpx.MockTransport`) — **no test may require a real
API key or hit the network.**

---

## Architecture

### Request path

```
POST /v1/messages
  → override.parse()        strip !!/!/~ prefix, or read X-Router-Tier   (forced tier?)
  → classifier.classify()   pure heuristics → bucket + confidence
  → policy.decide()         bucket + override + sticky tier → chosen model
  → upstream.forward()      rewrite ONLY the `model` field, forward headers
  → response relayed to client unchanged
  → logstore.record()       one row: decision + usage + actual vs. baseline cost
```

`POST /v1/messages/count_tokens` is pure passthrough — no routing, no logging.

### Why streaming is passthrough-only

Claude Code streams, so SSE correctness is not optional. We relay upstream chunks **byte for byte**
and only *observe* the terminal `message_delta` event to extract the `usage` block for cost logging.
We never re-serialize events. Clients parse SSE strictly and rewriting frames is a rich source of
subtle breakage — event ordering, ping frames, partial JSON deltas.

### Classification

`classifier.classify()` is a pure function over the request body. The highest-signal heuristic is
**last-turn shape**: if the final message contains only `tool_result` blocks, it's the mechanical
"here's the file you asked for" turn — the single biggest cheap-tier win, and most of the volume in a
real session. Other signals: message length, escalator/de-escalator keywords, conversation depth, and
explicit complexity markers (`thinking` enabled, large `tools` array).

When signals conflict, confidence drops — and **low confidence escalates the tier upward, never
downward.** Uncertainty is always resolved in favor of quality (PRD §9, trust risk).

---

## Key constraints

These are not preferences. Breaking one is a bug.

- **Never store credentials.** Client auth headers (`x-api-key`, `authorization`) are forwarded
  upstream and never persisted, logged, or inspected.
- **Never mutate the response.** The client must receive exactly what the provider sent.
- **Fail open.** Any router-internal error forwards the request unmodified on the originally
  requested model. A bug in a cost optimization must never break someone's coding session.
- **The requested model is a ceiling, never a floor.** The router may only route *down*. It must
  never silently upgrade a request and *raise* the bill.
- **Routing config lives in `routing.yaml`, not in code.** Retuning the routing table must not
  require a code change.

---

## Build phases

- **Phase 1 (current):** heuristic classifier, static routing table, manual override, SQLite decision
  log, savings report. Exit criterion is the PRD §8 numbers from a real dogfood session.
- **Phase 2:** learned classifier (cheap-tier model call scores complexity 0–1). The heuristic fast
  path **stays** and short-circuits obviously-trivial requests, so the <250ms latency target holds.
- **Phase 3:** feedback loop / personalization, dashboard. Migrate SQLite → ClickHouse if volume needs it.
- **Phase 4:** governance — budgets, audit export, more providers.

---

## Known issues

*(none yet — carry forward here as they appear)*
