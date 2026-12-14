"""Google Gemini (free tier) over the public REST API."""

import json
import math
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

from app.llm.base import ChatResult, LLMError, Message
from app.llm.http import JsonHttpClient

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


def _payload(
    messages: Sequence[Message], json_schema: dict[str, Any] | None, temperature: float
) -> dict[str, Any]:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    contents = [
        {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
        for m in messages
        if m.role != "system"
    ]
    config: dict[str, Any] = {"temperature": temperature}
    if json_schema is not None:
        config["responseMimeType"] = "application/json"
        config["responseJsonSchema"] = json_schema
    payload: dict[str, Any] = {"contents": contents, "generationConfig": config}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    return payload


def _text(body: dict[str, Any]) -> str:
    candidates = body.get("candidates") or []
    if not candidates:
        feedback = body.get("promptFeedback", {})
        if feedback.get("blockReason"):
            raise LLMError(f"gemini blocked the prompt: {feedback['blockReason']}")
        return ""
    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts)


class GeminiChat:
    def __init__(self, client: JsonHttpClient, model: str) -> None:
        self._client = client
        self._model = model
        self.name = f"gemini/{model}"

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> ChatResult:
        started = time.perf_counter()
        body = await self._client.post(
            f"/models/{self._model}:generateContent", _payload(messages, json_schema, temperature)
        )
        usage = body.get("usageMetadata", {})
        return ChatResult(
            content=_text(body),
            model=self.name,
            input_tokens=int(usage.get("promptTokenCount", 0)),
            output_tokens=int(usage.get("candidatesTokenCount", 0)),
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        path = f"/models/{self._model}:streamGenerateContent?alt=sse"
        async for line in self._client.stream_lines(
            path, _payload(messages, json_schema, temperature)
        ):
            if line.startswith("data:"):
                piece = _text(json.loads(line[5:].strip()))
                if piece:
                    yield piece


class GeminiEmbedding:
    """``gemini-embedding-001`` truncated to the index dimension (Matryoshka embeddings).

    Truncated vectors are not unit length, so they are normalised here, as Google advises for
    any dimension below 3,072.
    """

    BATCH = 100  # the API's limit per batchEmbedContents call

    def __init__(self, client: JsonHttpClient, model: str, dimension: int) -> None:
        self._client = client
        self._model = model
        self.name = f"gemini/{model}"
        self.dimension = dimension

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        task = "RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT"
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.BATCH):
            batch = texts[start : start + self.BATCH]
            body = await self._client.post(
                f"/models/{self._model}:batchEmbedContents",
                {
                    "requests": [
                        {
                            "model": f"models/{self._model}",
                            "content": {"parts": [{"text": text}]},
                            "taskType": task,
                            "outputDimensionality": self.dimension,
                        }
                        for text in batch
                    ]
                },
            )
            values = [item["values"] for item in body.get("embeddings", [])]
            if len(values) != len(batch) or any(len(v) != self.dimension for v in values):
                raise LLMError(f"{self.name} returned an unexpected number or size of vectors")
            vectors.extend(_unit(v) for v in values)
        return vectors


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else vector
