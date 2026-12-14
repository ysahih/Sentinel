from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.core.config import Settings
from app.core.errors import AppError
from app.llm.base import ChatModel, EmbeddingModel
from app.llm.fake import HashEmbedding
from app.llm.gemini import GEMINI_BASE_URL, GeminiChat, GeminiEmbedding
from app.llm.http import JsonHttpClient
from app.llm.limits import RequestQueue
from app.llm.ollama import OllamaChat, OllamaEmbedding


class ProviderConfigError(AppError):
    code = "provider_config_error"


@dataclass
class Providers:
    chat: ChatModel
    embedder: EmbeddingModel
    closers: list[Callable[[], Awaitable[None]]] = field(default_factory=list)

    async def aclose(self) -> None:
        for close in self.closers:
            await close()


def build_providers(settings: Settings) -> Providers:
    ollama = JsonHttpClient(
        settings.ollama_url,
        timeout_s=settings.llm_timeout_s,
        queue=RequestQueue(settings.llm_max_concurrency, settings.llm_requests_per_minute),
    )
    closers: list[Callable[[], Awaitable[None]]] = [ollama.aclose]

    def gemini_client(requests_per_minute: int) -> JsonHttpClient:
        """One client per quota: Gemini limits each model separately."""
        if settings.gemini_api_key is None:
            raise ProviderConfigError("SENTINEL_GEMINI_API_KEY is required for Gemini providers")
        client = JsonHttpClient(
            GEMINI_BASE_URL,
            headers={"x-goog-api-key": settings.gemini_api_key.get_secret_value()},
            timeout_s=settings.llm_timeout_s,
            queue=RequestQueue(1, requests_per_minute),
        )
        closers.append(client.aclose)
        return client

    embedder: EmbeddingModel
    if settings.embedding_provider == "hash":
        embedder = HashEmbedding(settings.embedding_dim)
    elif settings.embedding_provider == "gemini":
        embedder = GeminiEmbedding(
            gemini_client(settings.gemini_embedding_requests_per_minute),
            settings.embedding_model,
            settings.embedding_dim,
        )
    else:
        embedder = OllamaEmbedding(ollama, settings.embedding_model, settings.embedding_dim)

    chat: ChatModel
    if settings.llm_provider == "gemini":
        chat = GeminiChat(gemini_client(settings.gemini_requests_per_minute), settings.gemini_model)
    else:
        chat = OllamaChat(
            ollama, settings.chat_model, settings.ollama_num_ctx, settings.ollama_num_predict
        )
    return Providers(chat=chat, embedder=embedder, closers=closers)
