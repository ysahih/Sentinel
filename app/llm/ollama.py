import json
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

from app.llm.base import ChatResult, LLMError, Message
from app.llm.http import JsonHttpClient


def _chat_payload(
    model: str,
    messages: Sequence[Message],
    json_schema: dict[str, Any] | None,
    temperature: float,
    stream: bool,
    num_ctx: int,
    num_predict: int,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": m.role, "content": m.content} for m in messages],
        "stream": stream,
        "options": {"temperature": temperature, "num_ctx": num_ctx, "num_predict": num_predict},
    }
    if json_schema is not None:
        payload["format"] = json_schema
    return payload


class OllamaChat:
    def __init__(
        self, client: JsonHttpClient, model: str, num_ctx: int = 8192, num_predict: int = 2048
    ) -> None:
        """``num_predict`` bounds a reply: under a JSON grammar a model can otherwise keep
        emitting tokens until the request times out."""
        self._client = client
        self._model = model
        self._num_ctx = num_ctx
        self._num_predict = num_predict
        self.name = f"ollama/{model}"

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> ChatResult:
        started = time.perf_counter()
        body = await self._client.post(
            "/api/chat",
            _chat_payload(
                self._model,
                messages,
                json_schema,
                temperature,
                False,
                self._num_ctx,
                self._num_predict,
            ),
        )
        return ChatResult(
            content=body["message"]["content"],
            model=self.name,
            input_tokens=int(body.get("prompt_eval_count", 0)),
            output_tokens=int(body.get("eval_count", 0)),
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        payload = _chat_payload(
            self._model, messages, json_schema, temperature, True, self._num_ctx, self._num_predict
        )
        async for line in self._client.stream_lines("/api/chat", payload):
            event = json.loads(line)
            if "error" in event:
                raise LLMError(f"ollama stream error: {event['error']}")
            piece = event.get("message", {}).get("content", "")
            if piece:
                yield piece


class OllamaEmbedding:
    def __init__(self, client: JsonHttpClient, model: str, dimension: int) -> None:
        self._client = client
        self._model = model
        self.name = f"ollama/{model}"
        self.dimension = dimension

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        if not texts:
            return []
        body = await self._client.post("/api/embed", {"model": self._model, "input": list(texts)})
        vectors: list[list[float]] = body["embeddings"]
        if any(len(v) != self.dimension for v in vectors):
            raise LLMError(f"{self.name} returned vectors not of dimension {self.dimension}")
        return vectors
