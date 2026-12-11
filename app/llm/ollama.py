import time
from collections.abc import Sequence
from typing import Any

import httpx

from app.llm.base import ChatResult, LLMError, Message, ProviderError, RateLimitedError
from app.llm.limits import RequestQueue, with_retries


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code == 429:
        retry_after = response.headers.get("retry-after")
        raise RateLimitedError(
            "rate limited", float(retry_after) if retry_after and retry_after.isdigit() else None
        )
    if response.status_code >= 500:
        raise ProviderError(f"provider error {response.status_code}: {response.text[:200]}")
    if response.status_code >= 400:
        raise LLMError(f"request rejected {response.status_code}: {response.text[:200]}")


class OllamaClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float = 120.0,
        queue: RequestQueue | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout_s, transport=transport)
        self._queue = queue or RequestQueue(max_concurrency=2)

    async def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        async def call() -> dict[str, Any]:
            try:
                response = await self._http.post(path, json=payload)
            except httpx.TransportError as exc:
                raise ProviderError(f"ollama unreachable: {exc}") from exc
            _raise_for_status(response)
            body: dict[str, Any] = response.json()
            return body

        return await with_retries(lambda: self._queue.run(call))

    async def aclose(self) -> None:
        await self._http.aclose()


class OllamaChat:
    def __init__(self, client: OllamaClient, model: str) -> None:
        self._client = client
        self.name = f"ollama/{model}"
        self._model = model

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> ChatResult:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": False,
            "options": {"temperature": temperature},
        }
        if json_schema is not None:
            payload["format"] = json_schema
        started = time.perf_counter()
        body = await self._client.post("/api/chat", payload)
        return ChatResult(
            content=body["message"]["content"],
            model=self.name,
            input_tokens=int(body.get("prompt_eval_count", 0)),
            output_tokens=int(body.get("eval_count", 0)),
            latency_ms=(time.perf_counter() - started) * 1000,
        )


class OllamaEmbedding:
    def __init__(self, client: OllamaClient, model: str, dimension: int) -> None:
        self._client = client
        self._model = model
        self.name = f"ollama/{model}"
        self.dimension = dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        body = await self._client.post("/api/embed", {"model": self._model, "input": list(texts)})
        vectors: list[list[float]] = body["embeddings"]
        if any(len(v) != self.dimension for v in vectors):
            raise LLMError(f"{self.name} returned vectors not of dimension {self.dimension}")
        return vectors
