"""Keeps identifiers of people away from the model provider.

``MaskedChat`` and ``MaskedEmbedding`` wrap a provider. Identifiers leave as placeholders such
as ``[EMAIL_1]`` and are put back in the reply, so nothing else in Sentinel changes: citations
are still verified against the real text, and people see real answers.

The table that links placeholders to values lives for one call, in memory.
"""

import json
import re
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from typing import Any

from app.llm.base import ChatModel, ChatResult, EmbeddingModel, Message
from app.privacy.detect import Kind, find

_PLACEHOLDER = re.compile(r"\[(?:EMAIL|IBAN|NIR|CARD|PHONE)_\d+\]")
# Longest text that may still turn out to be a placeholder while a reply is streamed.
_LONGEST = len("[EMAIL_") + 6

NOTICE = (
    "Some values are replaced by placeholders such as [EMAIL_1] or [PHONE_2]. Treat a "
    "placeholder as the value itself: copy it exactly, brackets included, and never explain it."
)


class Masker:
    """Gives each value one placeholder, the same wherever it appears in a conversation."""

    def __init__(self) -> None:
        self._placeholders: dict[tuple[Kind, str], str] = {}
        self._values: dict[str, str] = {}
        self._taken: set[str] = set()
        self._counts: Counter[Kind] = Counter()

    @property
    def used(self) -> bool:
        return bool(self._values)

    def reserve(self, text: str) -> None:
        """Text that already looks like a placeholder must not be mistaken for ours."""
        self._taken.update(_PLACEHOLDER.findall(text))

    def mask(self, text: str) -> str:
        out: list[str] = []
        end = 0
        for match in find(text):
            # Keyed as written: quotes are checked against the source, spacing included.
            key = (match.kind, match.value)
            placeholder = self._placeholders.get(key)
            if placeholder is None:
                placeholder = self._next(match.kind)
                self._placeholders[key] = placeholder
                self._values[placeholder] = match.value
            out += (text[end : match.start], placeholder)
            end = match.end
        return "".join((*out, text[end:]))

    def _next(self, kind: Kind) -> str:
        while True:
            self._counts[kind] += 1
            placeholder = f"[{kind}_{self._counts[kind]}]"
            if placeholder not in self._taken:
                return placeholder

    def restore(self, text: str, *, in_json: bool = False) -> str:
        """Placeholders the model made up are left as they are."""

        def value(match: re.Match[str]) -> str:
            original = self._values.get(match.group())
            if original is None:
                return match.group()
            return json.dumps(original, ensure_ascii=False)[1:-1] if in_json else original

        return _PLACEHOLDER.sub(value, text)


def _mask_messages(messages: Sequence[Message]) -> tuple[list[Message], Masker]:
    masker = Masker()
    for message in messages:
        masker.reserve(message.content)
    masked = [Message(m.role, masker.mask(m.content)) for m in messages]
    if masker.used:
        if masked[0].role == "system":
            masked[0] = Message("system", f"{masked[0].content}\n\n{NOTICE}")
        else:
            masked.insert(0, Message("system", NOTICE))
    return masked, masker


class MaskedChat:
    def __init__(self, inner: ChatModel) -> None:
        self._inner = inner
        self.name = inner.name

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> ChatResult:
        masked, masker = _mask_messages(messages)
        result = await self._inner.complete(
            masked, json_schema=json_schema, temperature=temperature
        )
        return ChatResult(
            content=masker.restore(result.content, in_json=json_schema is not None),
            model=result.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            latency_ms=result.latency_ms,
        )

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        masked, masker = _mask_messages(messages)
        in_json = json_schema is not None
        held = ""
        async for piece in self._inner.stream(
            masked, json_schema=json_schema, temperature=temperature
        ):
            held += piece
            # Hold back an unfinished "[…" in case the rest of a placeholder is on its way.
            cut = held.rfind("[")
            if cut < 0 or "]" in held[cut:] or len(held) - cut > _LONGEST:
                cut = len(held)
            if cut:
                yield masker.restore(held[:cut], in_json=in_json)
                held = held[cut:]
        if held:
            yield masker.restore(held, in_json=in_json)


class MaskedEmbedding:
    """Vectors are computed on masked text. Documents and queries are masked the same way."""

    def __init__(self, inner: EmbeddingModel) -> None:
        self._inner = inner
        self.name = inner.name
        self.dimension = inner.dimension

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        return await self._inner.embed([Masker().mask(t) for t in texts], query=query)
