import httpx


class Upstream:
    """
    Thin HTTP passthrough to the provider.

    Everything here is deliberately dumb: it forwards a body and relays a response. It
    makes no routing decisions and inspects no credentials. The client's auth headers
    travel through untouched and are never persisted.
    """

    def __init__(self, base_url: str, timeout: float = 600.0, transport: httpx.AsyncBaseTransport | None = None):
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=timeout, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    def _url(self, path: str) -> str:
        return f"{self._base_url}{path}"

    async def send(self, path: str, headers: dict[str, str], body: bytes) -> httpx.Response:
        """Buffered request/response. Used for non-streaming calls."""
        return await self._client.post(self._url(path), headers=headers, content=body)

    async def open_stream(self, path: str, headers: dict[str, str], body: bytes) -> httpx.Response:
        """
        Start a streaming request and return the response with its body unread, so the
        caller can relay chunks as they arrive.

        The caller owns the response and MUST `aclose()` it.
        """
        request = self._client.build_request("POST", self._url(path), headers=headers, content=body)
        return await self._client.send(request, stream=True)
