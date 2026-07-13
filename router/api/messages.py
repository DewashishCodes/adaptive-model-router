import logging

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse

from router.config import forward_headers, response_headers

log = logging.getLogger("router.messages")

router = APIRouter()


@router.post("/v1/messages")
async def messages(request: Request) -> Response:
    body = await request.body()
    headers = forward_headers(request.headers)
    upstream = request.app.state.upstream

    # Streaming is decided by the client, not by us.
    streaming = b'"stream":true' in body.replace(b" ", b"")

    if streaming:
        resp = await upstream.open_stream("/v1/messages", headers, body)
        return StreamingResponse(
            _relay(resp),
            status_code=resp.status_code,
            headers=response_headers(resp.headers),
            media_type=resp.headers.get("content-type"),
        )

    resp = await upstream.send("/v1/messages", headers, body)
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=response_headers(resp.headers),
        media_type=resp.headers.get("content-type"),
    )


@router.post("/v1/messages/count_tokens")
async def count_tokens(request: Request) -> Response:
    """Pure passthrough. No routing, no logging — the client is just asking upstream a question."""
    body = await request.body()
    resp = await request.app.state.upstream.send(
        "/v1/messages/count_tokens", forward_headers(request.headers), body
    )
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=response_headers(resp.headers),
        media_type=resp.headers.get("content-type"),
    )


async def _relay(resp):
    """
    Relay upstream SSE chunks to the client verbatim.

    We never re-serialize events. Clients parse SSE strictly and rewriting frames breaks
    them in subtle ways (event ordering, ping frames, partial JSON deltas).
    """
    try:
        async for chunk in resp.aiter_bytes():
            yield chunk
    finally:
        await resp.aclose()
