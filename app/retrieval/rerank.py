"""Optional cross-encoder reranking (install with ``uv sync --extra rerank``)."""

import asyncio
from collections.abc import Sequence
from typing import Any

from app.core.errors import ProviderUnavailableError


class RerankerUnavailableError(ProviderUnavailableError):
    code = "reranker_unavailable"


class CrossEncoderReranker:
    def __init__(self, model_name: str, *, max_length: int = 512) -> None:
        self.name = f"cross-encoder/{model_name}"
        self._model_name = model_name
        self._max_length = max_length
        self._model: Any = None
        self._lock = asyncio.Lock()

    async def _load(self) -> Any:
        async with self._lock:
            if self._model is None:
                try:
                    from sentence_transformers import CrossEncoder
                except ImportError as exc:
                    raise RerankerUnavailableError(
                        "reranking needs the 'rerank' extra: uv sync --extra rerank"
                    ) from exc
                self._model = await asyncio.to_thread(
                    CrossEncoder, self._model_name, max_length=self._max_length
                )
        return self._model

    async def score(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        model = await self._load()
        scores = await asyncio.to_thread(model.predict, [(query, p) for p in passages])
        return [float(s) for s in scores]
