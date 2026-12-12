import asyncio
import json
import time

import httpx
import pytest

from app.core.config import Settings
from app.llm.base import LLMError, Message, ProviderError, RateLimitedError
from app.llm.factory import build_providers
from app.llm.fake import HashEmbedding, ScriptedChat
from app.llm.http import JsonHttpClient
from app.llm.limits import RequestQueue, with_retries
from app.llm.ollama import OllamaChat, OllamaEmbedding


def _client(handler: httpx.MockTransport) -> JsonHttpClient:
    return JsonHttpClient("http://ollama", transport=handler)


async def _no_sleep(_: float) -> None:
    return None


async def test_ollama_chat_sends_schema_and_parses_usage() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"message": {"content": '{"a": 1}'}, "prompt_eval_count": 12, "eval_count": 5},
        )

    chat = OllamaChat(_client(httpx.MockTransport(handler)), "qwen", num_ctx=16384, num_predict=512)
    result = await chat.complete([Message("user", "hi")], json_schema={"type": "object"})
    assert result.content == '{"a": 1}'
    assert (result.input_tokens, result.output_tokens) == (12, 5)
    assert result.model == "ollama/qwen"
    assert seen["format"] == {"type": "object"}
    assert seen["stream"] is False
    assert seen["messages"] == [{"role": "user", "content": "hi"}]
    assert seen["options"] == {"temperature": 0.0, "num_ctx": 16384, "num_predict": 512}


async def test_ollama_embed_checks_dimension() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        n = len(json.loads(request.content)["input"])
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3]] * n})

    client = _client(httpx.MockTransport(handler))
    assert await OllamaEmbedding(client, "bge-m3", 3).embed(["a", "b"]) == [[0.1, 0.2, 0.3]] * 2
    assert await OllamaEmbedding(client, "bge-m3", 3).embed([]) == []
    with pytest.raises(LLMError, match="dimension"):
        await OllamaEmbedding(client, "bge-m3", 4).embed(["a"])


async def test_ollama_retries_transient_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.llm.limits.asyncio.sleep", _no_sleep)
    statuses = iter([429, 503, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        code = next(statuses)
        if code == 200:
            return httpx.Response(200, json={"message": {"content": "ok"}})
        return httpx.Response(code, headers={"retry-after": "1"}, text="busy")

    chat = OllamaChat(_client(httpx.MockTransport(handler)), "m")
    assert (await chat.complete([Message("user", "x")])).content == "ok"


async def test_ollama_client_errors_are_not_retried() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, text="bad model")

    with pytest.raises(LLMError, match="rejected 400"):
        await OllamaChat(_client(httpx.MockTransport(handler)), "m").complete([])
    assert calls == 1


async def test_ollama_unreachable_becomes_provider_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.llm.limits.asyncio.sleep", _no_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ProviderError, match="unreachable"):
        await OllamaChat(_client(httpx.MockTransport(handler)), "m").complete([])


async def test_with_retries_honours_retry_after_and_gives_up() -> None:
    delays: list[float] = []

    async def record(delay: float) -> None:
        delays.append(delay)

    async def always_limited() -> None:
        raise RateLimitedError("slow down", retry_after=5)

    with pytest.raises(RateLimitedError):
        await with_retries(always_limited, attempts=3, base_delay=1, sleep=record)
    assert len(delays) == 2
    assert all(5 <= d <= 5.5 for d in delays)


async def test_request_queue_spaces_requests() -> None:
    queue = RequestQueue(max_concurrency=4, requests_per_minute=1200)  # 50 ms interval

    async def work() -> float:
        return time.monotonic()

    stamps = sorted(await asyncio.gather(*(queue.run(work) for _ in range(3))))
    assert stamps[2] - stamps[0] >= 0.09


async def test_hash_embedding_is_deterministic_and_lexical() -> None:
    emb = HashEmbedding(64)
    a, b, c = await emb.embed(["pool exhaustion", "pool exhaustion", "certificat expiré"])
    assert a == b
    assert abs(sum(x * x for x in a) - 1) < 1e-9
    assert sum(x * y for x, y in zip(a, b, strict=True)) > sum(
        x * y for x, y in zip(a, c, strict=True)
    )


async def test_scripted_chat_responder() -> None:
    chat = ScriptedChat(responder=lambda messages, schema: messages[-1].content.upper())
    assert (await chat.complete([Message("user", "hi")])).content == "HI"
    with pytest.raises(AssertionError):
        await ScriptedChat().complete([])


async def test_factory_builds_configured_providers() -> None:
    providers = build_providers(Settings(embedding_provider="hash", embedding_dim=8))
    assert providers.embedder.name == "fake/hash"
    assert providers.chat.name == "ollama/qwen2.5:7b-instruct"
    await providers.aclose()
    providers = build_providers(Settings())
    assert providers.embedder.name == "ollama/bge-m3"
    await providers.aclose()
