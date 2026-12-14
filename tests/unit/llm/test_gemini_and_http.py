import json

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.llm.base import LLMError, Message, ProviderError
from app.llm.factory import ProviderConfigError, build_providers
from app.llm.gemini import GeminiChat, GeminiEmbedding
from app.llm.http import JsonHttpClient
from app.llm.ollama import OllamaChat


async def _no_sleep(_: float) -> None:
    return None


async def test_gemini_payload_and_parsing() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"a":'}, {"text": " 1}"}]}}],
                "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 4},
            },
        )

    chat = GeminiChat(JsonHttpClient("http://g", transport=httpx.MockTransport(handler)), "flash")
    result = await chat.complete(
        [Message("system", "rules"), Message("user", "q"), Message("assistant", "a")],
        json_schema={"type": "object"},
    )
    assert result.content == '{"a": 1}'
    assert (result.input_tokens, result.output_tokens, result.model) == (30, 4, "gemini/flash")
    body = seen["body"]
    assert isinstance(body, dict)
    assert seen["path"] == "/models/flash:generateContent"
    assert body["systemInstruction"] == {"parts": [{"text": "rules"}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model"]
    assert body["generationConfig"]["responseJsonSchema"] == {"type": "object"}
    assert body["generationConfig"]["responseMimeType"] == "application/json"


async def test_gemini_blocked_prompt_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})

    chat = GeminiChat(JsonHttpClient("http://g", transport=httpx.MockTransport(handler)), "m")
    with pytest.raises(LLMError, match="SAFETY"):
        await chat.complete([Message("user", "q")])


async def test_gemini_stream_parses_sse() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["alt"] == "sse"
        chunks = [
            {"candidates": [{"content": {"parts": [{"text": "Hel"}]}}]},
            {"candidates": [{"content": {"parts": [{"text": "lo"}]}}]},
            {"candidates": []},
        ]
        body = "".join(f"data: {json.dumps(c)}\r\n\r\n" for c in chunks)
        return httpx.Response(200, text=body)

    chat = GeminiChat(JsonHttpClient("http://g", transport=httpx.MockTransport(handler)), "m")
    assert [p async for p in chat.stream([Message("user", "q")])] == ["Hel", "lo"]


async def test_ollama_stream_and_retry_before_first_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.llm.limits.asyncio.sleep", _no_sleep)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, text="loading model")
        lines = [{"message": {"content": "a"}}, {"message": {"content": "b"}}, {"done": True}]
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))

    chat = OllamaChat(JsonHttpClient("http://o", transport=httpx.MockTransport(handler)), "m")
    assert [p async for p in chat.stream([Message("user", "q")], json_schema={})] == ["a", "b"]
    assert calls == 2


async def test_ollama_stream_error_event() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps({"error": "model not found"}))

    chat = OllamaChat(JsonHttpClient("http://o", transport=httpx.MockTransport(handler)), "m")
    with pytest.raises(LLMError, match="model not found"):
        _ = [p async for p in chat.stream([Message("user", "q")])]


async def test_stream_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.llm.limits.asyncio.sleep", _no_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = JsonHttpClient("http://o", transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError):
        _ = [line async for line in client.stream_lines("/x", {})]


async def test_factory_gemini_requires_key() -> None:
    with pytest.raises(ProviderConfigError, match="GEMINI_API_KEY"):
        build_providers(Settings(_env_file=None, llm_provider="gemini"))
    providers = build_providers(Settings(llm_provider="gemini", gemini_api_key=SecretStr("k")))
    assert providers.chat.name == "gemini/gemini-3.5-flash-lite"
    await providers.aclose()


def test_gemini_key_not_in_repr() -> None:
    assert "topsecret" not in repr(Settings(gemini_api_key=SecretStr("topsecret")))


async def test_gemini_embedding_batches_truncates_and_normalises() -> None:
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(
            {"path": request.url.path, "n": len(body["requests"]), "req": body["requests"][0]}
        )
        return httpx.Response(
            200, json={"embeddings": [{"values": [3.0, 4.0]}] * len(body["requests"])}
        )

    client = JsonHttpClient("https://g/v1beta", transport=httpx.MockTransport(handler))
    embedder = GeminiEmbedding(client, "gemini-embedding-001", 2)
    vectors = await embedder.embed([f"t{i}" for i in range(150)])
    assert [c["n"] for c in calls] == [100, 50]
    assert calls[0]["path"] == "/v1beta/models/gemini-embedding-001:batchEmbedContents"
    assert calls[0]["req"] == {
        "model": "models/gemini-embedding-001",
        "content": {"parts": [{"text": "t0"}]},
        "taskType": "RETRIEVAL_DOCUMENT",
        "outputDimensionality": 2,
    }
    assert vectors[0] == [0.6, 0.8]
    assert len(vectors) == 150
    assert await embedder.embed([]) == []
    await embedder.embed(["q"], query=True)
    assert calls[-1]["req"]["taskType"] == "RETRIEVAL_QUERY"  # type: ignore[index]


async def test_gemini_embedding_rejects_wrong_size() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [{"values": [1.0, 0.0, 0.0]}]})

    client = JsonHttpClient("https://g", transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError, match="unexpected number or size"):
        await GeminiEmbedding(client, "m", 2).embed(["x"])


async def test_factory_builds_gemini_embeddings() -> None:
    settings = Settings(
        _env_file=None,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        gemini_api_key=SecretStr("k"),
    )
    providers = build_providers(settings)
    assert providers.embedder.name == "gemini/gemini-embedding-001"
    await providers.aclose()
    with pytest.raises(ProviderConfigError):
        build_providers(Settings(_env_file=None, embedding_provider="gemini"))
