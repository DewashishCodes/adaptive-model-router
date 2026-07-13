# Adaptive Model Router

A provider/tool-agnostic proxy that sits between an agentic client (Claude Code, Cursor, custom
agents) and the model API. It classifies each request by task complexity and routes it to the
cheapest model tier that can still do the job.

Agentic coding tools pin a whole session to one model. If you pick a top-tier model for a hard
task, you then pay top-tier rates for every mechanical turn after it — reading a file, applying a
diff, saying "yes, go ahead." This proxy fixes that without the client knowing anything happened.

## Quick start

```bash
python -m venv venv
venv\Scripts\activate          # Windows
pip install -r requirements.txt
cp .env.example .env

uvicorn router.main:app --reload --port 8080
```

Point your client at it — one line, no plugin:

```bash
export ANTHROPIC_BASE_URL=http://localhost:8080
export ANTHROPIC_API_KEY=sk-ant-...
claude
```

## What it does per request

```
client → classify (heuristics) → policy (tier + ceiling) → upstream → client (unchanged)
                                        ↓
                                  SQLite decision log
```

Then see what it saved you:

```bash
python -m router.cli.report
```

## Manual override

Prefix any message to force a tier. The prefix is stripped before the model sees it.

| Prefix | Forces |
|---|---|
| `~`  | cheap tier |
| `!`  | mid tier |
| `!!` | top tier |

Or set the `X-Router-Tier` header. Or kill routing entirely with `ROUTER_DISABLED=1`.

## Status

Phase 1 (heuristic router). See `docs/PRD.md` for the full roadmap and `CLAUDE.md` for architecture.
