import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Optional

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse

from router.config import forward_headers, response_headers
from router.core import cost as cost_mod
from router.core import override as override_mod
from router.core import policy as policy_mod
from router.core import session as session_mod
from router.core.classifier import classify
from router.core.sse import UsageCapture
from router.services.logstore import DecisionRow

log = logging.getLogger("router.messages")

router = APIRouter()


@dataclass
class Plan:
    """The outcome of routing: what to send upstream, and what to log about it."""
    body: bytes
    requested_model: str
    chosen_model: str
    fingerprint: str = ""
    tier: str = ""
    bucket: Optional[str] = None
    confidence: Optional[float] = None
    overridden: bool = False
    reason: str = ""
    signals: str = ""
    classify_ms: float = 0.0


def _passthrough(raw: bytes, requested_model: str = "", reason: str = "") -> Plan:
    return Plan(
        body=raw,
        requested_model=requested_model,
        chosen_model=requested_model,
        tier="passthrough",
        reason=reason,
    )


def _plan(raw: bytes, headers, state) -> Plan:
    """
    Decide where this request goes.

    Wrapped in a blanket except by design (docs/DECISIONS.md D4): this proxy sits in the
    critical path of someone's editor, and a bug in a cost optimization must never be able
    to break their session. Any failure here forwards the request untouched, which costs
    them exactly what they would have paid without us.
    """
    settings = state.settings
    if settings.disabled or settings.routing is None:
        try:
            model = json.loads(raw).get("model", "")
        except ValueError:
            model = ""
        return _passthrough(raw, model, "routing-disabled")

    started = time.perf_counter()
    try:
        body: dict[str, Any] = json.loads(raw)
        requested_model = body.get("model", "")

        found_override, body = override_mod.detect(headers, body)
        classification = classify(body)
        key = session_mod.fingerprint(body)

        decision = policy_mod.decide(
            classification=classification,
            requested_model=requested_model,
            config=settings.routing,
            override=found_override,
            sticky_tier=state.sessions.get(key),
        )
        state.sessions.observe(key, decision.tier)

        body["model"] = decision.model
        elapsed = (time.perf_counter() - started) * 1000

        log.info(
            "%s → %s (%s) [%s]",
            requested_model or "?", decision.model, decision.tier, decision.reason,
        )

        return Plan(
            body=json.dumps(body).encode(),
            requested_model=requested_model,
            chosen_model=decision.model,
            fingerprint=key,
            tier=decision.tier,
            bucket=classification.bucket.value,
            confidence=classification.confidence,
            overridden=decision.overridden,
            reason=decision.reason,
            signals=",".join(classification.signals),
            classify_ms=elapsed,
        )
    except Exception:
        log.exception("routing failed — forwarding request unmodified")
        return _passthrough(raw, reason="fail-open")


def _record(state, plan: Plan, usage: cost_mod.Usage, upstream_ms: float,
            status_code: int, streamed: bool, error: Optional[str] = None) -> None:
    report = cost_mod.compute(plan.requested_model, plan.chosen_model, usage)
    state.logstore.record(DecisionRow(
        fingerprint=plan.fingerprint,
        requested_model=plan.requested_model,
        chosen_model=plan.chosen_model,
        tier=plan.tier,
        bucket=plan.bucket,
        confidence=plan.confidence,
        overridden=plan.overridden,
        reason=plan.reason,
        signals=plan.signals,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        actual_cost=report.actual,
        baseline_cost=report.baseline,
        saved=report.saved,
        classify_ms=plan.classify_ms,
        upstream_ms=upstream_ms,
        streamed=streamed,
        status_code=status_code,
        error=error,
    ))


@router.post("/v1/messages")
async def messages(request: Request) -> Response:
    raw = await request.body()
    state = request.app.state
    plan = _plan(raw, request.headers, state)
    headers = forward_headers(request.headers)

    # Whether to stream is the client's call, never ours.
    streaming = b'"stream":true' in raw.replace(b" ", b"")
    started = time.perf_counter()

    if not streaming:
        resp = await state.upstream.send("/v1/messages", headers, plan.body)
        upstream_ms = (time.perf_counter() - started) * 1000

        usage = cost_mod.Usage()
        error = None
        try:
            payload = resp.json()
            usage = cost_mod.usage_from_response(payload)
            if resp.status_code >= 400:
                error = str(payload.get("error", {}).get("type", resp.status_code))
        except ValueError:
            error = None if resp.status_code < 400 else f"http-{resp.status_code}"

        _record(state, plan, usage, upstream_ms, resp.status_code, streamed=False, error=error)

        return Response(
            content=resp.content,
            status_code=resp.status_code,
            headers=response_headers(resp.headers),
            media_type=resp.headers.get("content-type"),
        )

    resp = await state.upstream.open_stream("/v1/messages", headers, plan.body)
    return StreamingResponse(
        _relay(resp, state, plan, started),
        status_code=resp.status_code,
        headers=response_headers(resp.headers),
        media_type=resp.headers.get("content-type"),
    )


@router.post("/v1/messages/count_tokens")
async def count_tokens(request: Request) -> Response:
    """Pure passthrough. No routing, no logging — the client is just asking upstream a question."""
    raw = await request.body()
    resp = await request.app.state.upstream.send(
        "/v1/messages/count_tokens", forward_headers(request.headers), raw
    )
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=response_headers(resp.headers),
        media_type=resp.headers.get("content-type"),
    )


async def _relay(resp, state, plan: Plan, started: float):
    """
    Relay upstream SSE chunks to the client verbatim, observing usage on the way past.

    We never re-serialize events. Clients parse SSE strictly and rewriting frames breaks
    them in subtle ways — event ordering, ping frames, partial JSON deltas.
    """
    capture = UsageCapture()
    error = None
    try:
        async for chunk in resp.aiter_bytes():
            capture.feed(chunk)
            yield chunk
    except Exception as exc:
        error = f"stream-aborted: {type(exc).__name__}"
        raise
    finally:
        await resp.aclose()
        _record(
            state, plan, capture.usage,
            (time.perf_counter() - started) * 1000,
            resp.status_code, streamed=True, error=error,
        )
