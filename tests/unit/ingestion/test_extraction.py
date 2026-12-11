import json
from collections.abc import Sequence
from datetime import date
from typing import Any

from pydantic import BaseModel

from app.ingestion.extraction import extract_fields
from app.llm.base import ChatResult, Message, ProviderError
from app.llm.fake import ScriptedChat


class Fields(BaseModel):
    ref: str
    when: date
    level: int


VALID = json.dumps({"ref": "X-1", "when": "2026-01-02", "level": 3})


async def test_valid_first_answer() -> None:
    chat = ScriptedChat([VALID])
    result = await extract_fields(chat, Fields, document_text="doc", instructions="Be careful.")
    assert result.status == "ok"
    assert result.data == {"ref": "X-1", "when": "2026-01-02", "level": 3}
    assert result.attempts == 1
    system, user = chat.calls[0]
    assert "untrusted data" in system.content
    assert "Be careful." in system.content
    assert "<document>\ndoc\n</document>" in user.content
    assert '"ref"' in user.content


async def test_invalid_answer_is_retried_with_feedback() -> None:
    chat = ScriptedChat(['{"ref": "X-1", "when": "yesterday"}', VALID])
    result = await extract_fields(chat, Fields, document_text="doc")
    assert result.status == "ok"
    assert result.attempts == 2
    feedback = chat.calls[1][-1].content
    assert "when" in feedback
    assert "level" in feedback


async def test_gives_up_after_max_attempts() -> None:
    chat = ScriptedChat(["not json"] * 3)
    result = await extract_fields(chat, Fields, document_text="doc", max_attempts=3)
    assert result.status == "failed"
    assert result.data is None
    assert result.attempts == 3
    assert result.error


async def test_provider_error_reported() -> None:
    class Broken:
        name = "broken"

        async def complete(
            self,
            messages: Sequence[Message],
            *,
            json_schema: dict[str, Any] | None = None,
            temperature: float = 0.0,
        ) -> ChatResult:
            raise ProviderError("down")

    result = await extract_fields(Broken(), Fields, document_text="doc")
    assert result.status == "failed"
    assert result.error == "provider error: down"


async def test_document_truncated() -> None:
    chat = ScriptedChat([VALID])
    await extract_fields(chat, Fields, document_text="a" * 50 + "TAIL", max_chars=50)
    assert "TAIL" not in chat.calls[0][1].content
