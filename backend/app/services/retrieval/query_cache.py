from __future__ import annotations

import asyncio
import threading
import time
import weakref
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from app.services.ml.embeddings import EmbeddingProvider
from app.services.ml.reranker import RerankerProvider


class QueryEmbeddingCache:
    """Thread-safe bounded LRU + TTL cache for hot student query embeddings."""

    def __init__(self, *, max_size: int = 1024, ttl_seconds: float = 600.0) -> None:
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._store: OrderedDict[tuple[str, str, str], tuple[float, list[float]]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def normalize_query(query: str) -> str:
        return " ".join(query.strip().lower().split())

    def get(self, *, model_name: str, version: str, query: str) -> list[float] | None:
        key = (model_name, version, self.normalize_query(query))
        now = time.monotonic()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                self.misses += 1
                return None
            expires_at, vec = item
            if expires_at <= now:
                del self._store[key]
                self.misses += 1
                return None
            self._store.move_to_end(key)
            self.hits += 1
            return vec

    def set(self, *, model_name: str, version: str, query: str, vector: list[float]) -> None:
        key = (model_name, version, self.normalize_query(query))
        expires_at = time.monotonic() + self.ttl_seconds
        with self._lock:
            self._store[key] = (expires_at, vector)
            self._store.move_to_end(key)
            while len(self._store) > self.max_size:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self.hits = 0
            self.misses = 0


_query_cache = QueryEmbeddingCache()
_inference_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="studyos-inf")
_loop_semaphores: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def get_query_embedding_cache() -> QueryEmbeddingCache:
    return _query_cache


def _get_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _loop_semaphores.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(8)
        _loop_semaphores[loop] = sem
    return sem


async def embed_query_cached(embedder: EmbeddingProvider, query: str) -> tuple[list[float], bool]:
    """Return (vector, cache_hit) using bounded inference pool and LRU+TTL cache."""
    cached = _query_cache.get(model_name=embedder.model_name, version=embedder.version, query=query)
    if cached is not None:
        return cached, True

    loop = asyncio.get_running_loop()
    async with _get_semaphore():
        # Re-check cache after acquiring semaphore in case another request populated it
        cached_again = _query_cache.get(
            model_name=embedder.model_name, version=embedder.version, query=query
        )
        if cached_again is not None:
            return cached_again, True
        vec = await loop.run_in_executor(_inference_executor, embedder.embed_query, query)
        _query_cache.set(
            model_name=embedder.model_name,
            version=embedder.version,
            query=query,
            vector=vec,
        )
        return vec, False


async def rerank_passages_bounded(
    reranker: RerankerProvider, query: str, passages: list[str]
) -> list[float]:
    """Run synchronous cross-encoder scoring inside the bounded inference executor."""
    loop = asyncio.get_running_loop()
    async with _get_semaphore():
        return await loop.run_in_executor(_inference_executor, reranker.score, query, passages)
