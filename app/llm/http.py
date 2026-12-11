from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx

from app.llm.base import LLMError, ProviderError, RateLimitedError
from app.llm.limits import RequestQueue, with_retries


def raise_for_status(response: httpx.Response, body: str) -> None:
    if response.status_code == 429:
        retry_after = response.headers.get("retry-after")
        raise RateLimitedError(
            "rate limited", float(retry_after) if retry_after and retry_after.isdigit() else None
        )
    if response.status_code >= 500:
        raise ProviderError(f"provider error {response.status_code}: {body[:200]}")
    if response.status_code >= 400:
        raise LLMError(f"request rejected {response.status_code}: {body[:200]}")


class JsonHttpClient:
    """JSON-over-HTTP client with a request queue, retries and line streaming."""

    def __init__(
        self,
        base_url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout_s: float = 120.0,
        queue: RequestQueue | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url, headers=dict(headers or {}), timeout=timeout_s, transport=transport
        )
        self._queue = queue or RequestQueue(max_concurrency=2)

    async def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        async def call() -> dict[str, Any]:
            try:
                response = await self._http.post(path, json=payload)
            except httpx.TransportError as exc:
                raise ProviderError(f"provider unreachable: {exc}") from exc
            raise_for_status(response, response.text)
            body: dict[str, Any] = response.json()
            return body

        return await with_retries(lambda: self._queue.run(call))

    async def stream_lines(self, path: str, payload: dict[str, Any]) -> AsyncIterator[str]:
        """Yield non-empty response lines. Retries apply only until the stream has opened."""

        async def open_stream() -> httpx.Response:
            request = self._http.build_request("POST", path, json=payload)
            try:
                response = await self._http.send(request, stream=True)
            except httpx.TransportError as exc:
                raise ProviderError(f"provider unreachable: {exc}") from exc
            if response.status_code >= 400:
                body = (await response.aread()).decode(errors="replace")
                await response.aclose()
                raise_for_status(response, body)
            return response

        async with self._queue.slot():
            response = await with_retries(open_stream)
            try:
                async for line in response.aiter_lines():
                    if line.strip():
                        yield line
            except httpx.TransportError as exc:
                raise ProviderError(f"stream interrupted: {exc}") from exc
            finally:
                await response.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()
