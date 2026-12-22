import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.llm.base import ChatResult, Message
from app.llm.factory import build_providers
from app.privacy.masking import NOTICE, MaskedChat, MaskedEmbedding, Masker

EMAIL = "lea@example.com"
PHONE = "06 12 34 56 78"


class Recorder:
    """Stands in for a hosted provider and keeps what it was sent."""

    name = "hosted"

    def __init__(self, reply: str, size: int = 1) -> None:
        self.reply = reply
        self.size = size
        self.seen: list[Message] = []

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> ChatResult:
        self.seen = list(messages)
        return ChatResult(self.reply, self.name, input_tokens=3, output_tokens=2, latency_ms=1.0)

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        self.seen = list(messages)
        for i in range(0, len(self.reply), self.size):
            yield self.reply[i : i + self.size]


MESSAGES = [
    Message("system", "Rules."),
    Message("user", f"{EMAIL} or {PHONE}. Again: {EMAIL}."),
]


async def test_the_provider_never_sees_identifiers() -> None:
    inner = Recorder("Write to [EMAIL_1], not to [EMAIL_9].")
    result = await MaskedChat(inner).complete(MESSAGES)
    sent = "\n".join(m.content for m in inner.seen)
    assert EMAIL not in sent
    assert PHONE not in sent
    assert inner.seen[1].content == "[EMAIL_1] or [PHONE_1]. Again: [EMAIL_1]."
    assert inner.seen[0].content.endswith(NOTICE)
    # A placeholder the model invented stays visible instead of turning into someone's address.
    assert result.content == f"Write to {EMAIL}, not to [EMAIL_9]."
    assert (result.input_tokens, result.output_tokens) == (3, 2)


async def test_messages_without_identifiers_are_unchanged() -> None:
    inner = Recorder("ok")
    messages = [Message("system", "Rules."), Message("user", "Which runbook covers this?")]
    await MaskedChat(inner).complete(messages)
    assert inner.seen == messages


async def test_the_notice_needs_no_system_message() -> None:
    inner = Recorder("ok")
    await MaskedChat(inner).complete([Message("user", EMAIL)])
    assert inner.seen == [Message("system", NOTICE), Message("user", "[EMAIL_1]")]


@pytest.mark.parametrize("size", [1, 2, 3, 7, 50, 500])
async def test_streamed_placeholders_are_restored_wherever_they_are_cut(size: int) -> None:
    reply = json.dumps({"answer": "[S1] says [EMAIL_1] [and [PHONE_1]", "found": True})
    chat = MaskedChat(Recorder(reply, size))
    out = "".join([p async for p in chat.stream(MESSAGES, json_schema={"type": "object"})])
    assert json.loads(out)["answer"] == f"[S1] says {EMAIL} [and {PHONE}"


async def test_streaming_holds_back_only_a_possible_placeholder() -> None:
    chat = MaskedChat(Recorder("plain words first", 1))
    assert len([p async for p in chat.stream(MESSAGES)]) == len("plain words first")


def test_text_that_looks_like_a_placeholder_keeps_its_meaning() -> None:
    masker = Masker()
    text = f"The template says [EMAIL_1]; the person is {EMAIL}."
    masker.reserve(text)
    masked = masker.mask(text)
    assert masked == "The template says [EMAIL_1]; the person is [EMAIL_2]."
    assert masker.restore(masked) == text


def test_values_are_escaped_inside_json() -> None:
    masker = Masker()
    number = "06\u202f12\u202f34\u202f56\u202f78"
    assert json.loads('{"a": "' + masker.restore(masker.mask(number), in_json=True) + '"}') == {
        "a": number
    }


async def test_embeddings_are_computed_on_masked_text() -> None:
    class Embedder:
        name = "e"
        dimension = 2
        seen: Sequence[str] = ()

        async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
            self.seen = texts
            return [[1.0, 0.0] for _ in texts]

    inner = Embedder()
    await MaskedEmbedding(inner).embed([f"a {EMAIL}", f"b {PHONE}"])
    assert inner.seen == ["a [EMAIL_1]", "b [PHONE_1]"]


@pytest.mark.parametrize(
    ("masking", "provider", "masked"),
    [
        ("auto", "ollama", False),
        ("auto", "gemini", True),
        ("always", "ollama", True),
        ("never", "gemini", False),
    ],
)
async def test_masking_follows_the_provider(masking: Any, provider: Any, masked: bool) -> None:
    providers = build_providers(
        Settings(
            _env_file=None,
            privacy_masking=masking,
            llm_provider=provider,
            embedding_provider=provider,
            gemini_api_key=SecretStr("test"),
        )
    )
    assert isinstance(providers.chat, MaskedChat) is masked
    assert isinstance(providers.embedder, MaskedEmbedding) is masked
    await providers.aclose()
