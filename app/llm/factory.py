from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.core.config import Settings
from app.llm.base import ChatModel, EmbeddingModel
from app.llm.fake import HashEmbedding
from app.llm.limits import RequestQueue
from app.llm.ollama import OllamaChat, OllamaClient, OllamaEmbedding


@dataclass
class Providers:
    chat: ChatModel
    embedder: EmbeddingModel
    closers: list[Callable[[], Awaitable[None]]] = field(default_factory=list)

    async def aclose(self) -> None:
        for close in self.closers:
            await close()


def build_providers(settings: Settings) -> Providers:
    ollama = OllamaClient(
        settings.ollama_url,
        timeout_s=settings.llm_timeout_s,
        queue=RequestQueue(settings.llm_max_concurrency, settings.llm_requests_per_minute),
    )
    embedder: EmbeddingModel
    if settings.embedding_provider == "hash":
        embedder = HashEmbedding(settings.embedding_dim)
    else:
        embedder = OllamaEmbedding(ollama, settings.embedding_model, settings.embedding_dim)
    chat = OllamaChat(ollama, settings.chat_model)
    return Providers(chat=chat, embedder=embedder, closers=[ollama.aclose])
