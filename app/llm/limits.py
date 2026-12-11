import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from app.llm.base import ProviderError, RateLimitedError

logger = logging.getLogger(__name__)


class RequestQueue:
    """Bounds concurrency and spaces requests to respect a requests-per-minute quota."""

    def __init__(self, max_concurrency: int, requests_per_minute: int | None = None) -> None:
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._interval = 60.0 / requests_per_minute if requests_per_minute else 0.0
        self._lock = asyncio.Lock()
        self._next_slot = 0.0

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        async with self._semaphore:
            if self._interval:
                async with self._lock:
                    wait = self._next_slot - time.monotonic()
                    self._next_slot = max(self._next_slot, time.monotonic()) + self._interval
                if wait > 0:
                    await asyncio.sleep(wait)
            yield

    async def run[T](self, call: Callable[[], Awaitable[T]]) -> T:
        async with self.slot():
            return await call()


async def with_retries[T](
    call: Callable[[], Awaitable[T]],
    *,
    attempts: int = 4,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> T:
    """Retry rate-limit and transient errors with exponential backoff and jitter."""
    for attempt in range(1, attempts + 1):
        try:
            return await call()
        except (RateLimitedError, ProviderError) as exc:
            if attempt == attempts:
                raise
            delay = min(max_delay, base_delay * 2 ** (attempt - 1))
            if isinstance(exc, RateLimitedError) and exc.retry_after is not None:
                delay = min(max_delay, max(delay, exc.retry_after))
            delay *= 1 + random.random() * 0.1  # noqa: S311 - jitter, not crypto
            logger.warning(
                "llm call failed, retrying",
                extra={"attempt": attempt, "delay_s": round(delay, 2), "error": str(exc)},
            )
            await (sleep or asyncio.sleep)(delay)
    raise AssertionError("unreachable")
