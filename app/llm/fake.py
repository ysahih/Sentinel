"""Deterministic providers for tests, CI and offline evaluation runs."""

import hashlib
import math
import re
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from app.llm.base import ChatResult, Message

_TOKEN = re.compile(r"\w+", re.UNICODE)


class HashEmbedding:
    """Bag-of-words feature hashing: texts sharing words get similar vectors."""

    def __init__(self, dimension: int) -> None:
        self.name = "fake/hash"
        self.dimension = dimension

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        for token in _TOKEN.findall(text.lower()):
            digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimension
            vec[index] += 1.0 if digest[4] % 2 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


Responder = Callable[[Sequence[Message], dict[str, Any] | None], str]


class ScriptedChat:
    """Returns queued replies in order, or computes them with a responder function."""

    def __init__(self, replies: Sequence[str] = (), responder: Responder | None = None) -> None:
        self.name = "fake/scripted"
        self._replies = list(replies)
        self._responder = responder
        self.calls: list[list[Message]] = []

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> ChatResult:
        self.calls.append(list(messages))
        if self._replies:
            content = self._replies.pop(0)
        elif self._responder is not None:
            content = self._responder(messages, json_schema)
        else:
            raise AssertionError("ScriptedChat has no reply left")
        return ChatResult(content=content, model=self.name)

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        result = await self.complete(messages, json_schema=json_schema, temperature=temperature)
        for start in range(0, len(result.content), 7):
            yield result.content[start : start + 7]
