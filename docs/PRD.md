# PRD: Adaptive Model Router for Agentic AI Tools

**Author:** Dewa
**Status:** Draft v1
**Date:** July 13, 2026

> Transcribed from `model-router-prd.pdf`. This file is the in-repo source of truth.

---

## 1. Problem Statement

Agentic coding tools (Claude Code, Cursor, and similar) send every request in a session to a
single, statically-chosen model. A user working on a complex task who sets their session to a
top-tier model pays top-tier rates for every subsequent turn — including mechanical ones like
reading a file, applying a diff, or confirming "yes, go ahead." Conversely, users who default to a
cheaper model miss out on reasoning quality when a task genuinely needs it.

This is a validated, quantified problem: on Anthropic's own Claude Code repo, multiple duplicate
feature requests ask for automatic model routing, and one report cites a user measuring over 90% of
tokens going to the most expensive model with zero routing occurring. A small ecosystem of hooks and
plugins already exists as stopgap fixes, confirming demand — but these live inside a single tool's
config and break if that tool ships native routing.

## 2. Goal

Build a **provider/tool-agnostic proxy** that sits between any agentic client and the underlying
model API, classifies each incoming request by task complexity, and routes it to the most
cost-effective model/effort tier capable of doing the job — without the user noticing anything
except a lower bill and comparable output quality.

## 3. Non-Goals (v1)

- Not building a new agent framework or IDE
- Not training a custom foundation model
- Not supporting every possible provider on day one (start with 2: Anthropic + 1 via OpenRouter)
- Not solving multi-agent orchestration — routing is per-request, not per-agent

## 4. Target Users

- Individual developers on usage-capped or pay-as-you-go plans who feel cost pain directly
- Small teams/startups running agentic coding tools at scale where token spend is a visible line item
- Later: engineering leads who want spend governance (budgets, audit logs) across a team

## 5. Core User Stories

1. As a developer, I want my agentic tool to automatically use a cheaper model for trivial turns so
   I stop overpaying for simple operations.
2. As a developer, I want complex requests to still get routed to the strongest model, so I don't
   sacrifice quality for savings.
3. As a developer, I want to override the router's choice instantly if I disagree, without breaking
   my workflow.
4. As a team lead, I want visibility into how much routing saved us and where routing decisions went
   wrong.

## 6. Product Architecture

```
Client (Claude Code / Cursor / custom agent)
  → Router Proxy (drop-in API-compatible endpoint)
      → Classifier (heuristics → cheap model call)
          → Routing Policy (tier + effort decision)
              → Provider API call (Anthropic / OpenRouter / etc.)
  → Response returned to client unchanged
```

The proxy mimics the Anthropic (or OpenAI-compatible) API shape so integration is a one-line
base-URL change in the client's config — no client-side plugin required.

## 7. Feature Scope by Phase

### Phase 1 — Heuristic Router (MVP)

- Rule-based classifier: message length, keywords, turn position, prior-turn type (tool-result-only
  vs. reasoning)
- Static routing table: tier per classification bucket
- Manual override syntax (e.g., prefix character to force a tier)
- Decision logging (every request: classification, tier chosen, override yes/no)

### Phase 2 — Learned Classifier

- Lightweight model call (cheapest tier) scores complexity 0–1 before routing
- Confidence-aware escalation: low confidence → default to a higher tier rather than risk a bad
  outcome
- Per-user override and outcome tracking (did they re-run on a higher tier after a failure?)

### Phase 3 — Feedback Loop & Personalization

- Per-user/per-team routing model that adapts based on historical override and success/failure
  signals
- Dashboard: cost saved vs. baseline, success rate vs. baseline, override rate over time

### Phase 4 — Team Governance (monetization layer)

- Budgets and spend caps per project/team
- Audit log / compliance export
- Multi-provider support beyond the initial two

## 8. Success Metrics

| Metric | Target (v1) |
|---|---|
| Cost reduction vs. no-routing baseline | ≥30% |
| Task success rate vs. no-routing baseline | No measurable drop |
| Added latency per request from classification | <250ms |
| Manual override rate | <15% (signal that trust is building) |

## 9. Risks

- **Platform risk:** Anthropic or other vendors ship native routing, which could obsolete a thin
  wrapper. *Mitigation:* differentiate via cross-tool/cross-provider support and the personalization
  feedback loop, which native single-vendor routing is less likely to prioritize.
- **Trust risk:** a bad routing decision on a complex task costs more in wasted iteration than it
  saves. *Mitigation:* confidence-aware escalation defaults up when uncertain.
- **Latency risk:** classifier overhead could offset savings on short tasks. *Mitigation:*
  heuristic-only fast path for obviously trivial requests, skip the model-call classifier entirely.
- **Adoption risk:** developers may not trust an automated router with real work. *Mitigation:*
  transparent logging and instant override from day one.

## 10. Validation Plan (before scaling)

Run the heuristic router (Phase 1) against real personal usage first — instrument cost saved and
task success rate on an existing agentic workflow. Use these numbers as the first case study for
design-partner outreach before investing in the learned classifier.

## 11. Open Questions

- Should routing decisions happen per-message or with session-level hysteresis (avoid rapid
  tier-flipping mid-task)?
- What's the pricing model — usage-based margin on savings, flat subscription, or team seat pricing?
- How much of the value is the classifier vs. the feedback/personalization loop — which should be
  marketed as the core IP?
