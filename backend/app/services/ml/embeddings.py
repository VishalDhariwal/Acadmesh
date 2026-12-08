from __future__ import annotations

import hashlib
import logging
import math
import time
from abc import ABC, abstractmethod
from functools import lru_cache

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_chunking_config, get_settings
from app.models.documents import EmbeddingModel

logger = logging.getLogger(__name__)

BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


class EmbeddingProvider(ABC):
    """Abstract embedding provider decoupling ingestion/retrieval from specific models."""

    provider_name: str
    model_name: str
    version: str
    dimension: int
    normalize: bool = True

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Generate normalized dense vectors for document chunks."""

    @abstractmethod
    def embed_query(self, query_text: str) -> list[float]:
        """Generate a normalized query vector (with model-specific query prefix if applicable)."""


class BGEEmbeddingProvider(EmbeddingProvider):
    """Local SentenceTransformer provider (defaults to BAAI/bge-base-en-v1.5)."""

    def __init__(
        self,
        *,
        model_name: str,
        version: str,
        dimension: int,
        normalize: bool = True,
        batch_size: int = 32,
        max_retries: int = 3,
    ) -> None:
        self.provider_name = "bge"
        self.model_name = model_name
        self.version = version
        self.dimension = dimension
        self.normalize = normalize
        self.batch_size = batch_size
        self.max_retries = max_retries
        self._model = None

    def _get_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            logger.info("Loading local embedding model: %s", self.model_name)
            self._model = SentenceTransformer(self.model_name)
            if hasattr(self._model, "get_embedding_dimension"):
                detected_dim = self._model.get_embedding_dimension()
            else:
                detected_dim = self._model.get_sentence_embedding_dimension()
            if detected_dim:
                self.dimension = int(detected_dim)
        return self._model

    def _encode_batch_with_retry(self, texts: list[str]) -> list[list[float]]:
        model = self._get_model()
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                vectors = model.encode(
                    texts,
                    batch_size=self.batch_size,
                    normalize_embeddings=self.normalize,
                    show_progress_bar=False,
                )
                return [vec.tolist() for vec in vectors]
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "Embedding batch attempt %d/%d failed: %s",
                    attempt,
                    self.max_retries,
                    exc,
                )
                if attempt < self.max_retries:
                    time.sleep(0.5 * attempt)
        raise RuntimeError(
            f"Embedding generation failed after {self.max_retries} attempts"
        ) from last_exc

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        results: list[list[float]] = []
        for idx in range(0, len(texts), self.batch_size):
            batch = texts[idx : idx + self.batch_size]
            results.extend(self._encode_batch_with_retry(batch))
        return results

    def embed_query(self, query_text: str) -> list[float]:
        prefixed = (
            f"{BGE_QUERY_INSTRUCTION}{query_text.strip()}"
            if "bge" in self.model_name.lower()
            else query_text.strip()
        )
        return self._encode_batch_with_retry([prefixed])[0]


class DeterministicEmbeddingProvider(EmbeddingProvider):
    """Lightweight deterministic n-gram hash embedder for fast offline CI/unit tests."""

    def __init__(
        self, *, model_name: str, version: str, dimension: int, normalize: bool = True
    ) -> None:
        self.provider_name = "deterministic"
        self.model_name = model_name
        self.version = version
        self.dimension = dimension
        self.normalize = normalize

    def _embed_one(self, text_value: str) -> list[float]:
        vec = [0.0] * self.dimension
        tokens = [tok.strip(".,:;!?()[]{}\"'").lower() for tok in text_value.split()]
        tokens = [t for t in tokens if t]
        if not tokens:
            vec[0] = 1.0
            return vec
        # Add unigram + bigram features for decent lexical cosine separation in tests
        features = list(tokens) + [f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)]
        for feat in features:
            digest = hashlib.sha256(feat.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, query_text: str) -> list[float]:
        return self._embed_one(query_text)


@lru_cache(maxsize=1)
def get_embedding_provider() -> EmbeddingProvider:
    settings = get_settings()
    provider_kind = settings.embedding_provider.strip().lower()
    if provider_kind == "deterministic":
        return DeterministicEmbeddingProvider(
            model_name=settings.embedding_model_name,
            version=settings.embedding_model_version,
            dimension=settings.embedding_dimension,
            normalize=settings.embedding_normalize,
        )
    if provider_kind == "bge":
        return BGEEmbeddingProvider(
            model_name=settings.embedding_model_name,
            version=settings.embedding_model_version,
            dimension=settings.embedding_dimension,
            normalize=settings.embedding_normalize,
            batch_size=settings.embedding_batch_size,
            max_retries=settings.embedding_max_retries,
        )
    raise ValueError(f"Unsupported embedding provider '{provider_kind}'")


async def ensure_active_embedding_model(
    db: AsyncSession, provider: EmbeddingProvider
) -> EmbeddingModel:
    """Ensure the configured embedding model is registered, active, and HNSW-indexed."""
    settings = get_settings()
    chunk_cfg = get_chunking_config()
    normalize = getattr(provider, "normalize", settings.embedding_normalize)

    row = await db.scalar(
        select(EmbeddingModel).where(
            EmbeddingModel.provider == provider.provider_name,
            EmbeddingModel.model_name == provider.model_name,
            EmbeddingModel.version == provider.version,
        )
    )
    if row is None:
        await db.execute(update(EmbeddingModel).values(is_active=False))
        row = EmbeddingModel(
            provider=provider.provider_name,
            model_name=provider.model_name,
            version=provider.version,
            dimension=provider.dimension,
            distance_metric="cosine",
            normalize_embeddings=normalize,
            chunking_config_json=chunk_cfg,
            pipeline_version=settings.pipeline_version,
            is_active=True,
        )
        db.add(row)
        await db.flush()
    else:
        if not row.is_active:
            await db.execute(update(EmbeddingModel).values(is_active=False))
            row.is_active = True
        row.normalize_embeddings = normalize
        row.chunking_config_json = chunk_cfg
        row.pipeline_version = settings.pipeline_version
        await db.flush()

    short_id = str(row.id).replace("-", "")[:12]
    dim = int(row.dimension)
    index_name = f"ix_chunks_hnsw_{short_id}_{dim}"
    await db.execute(
        text(
            f"""
            CREATE INDEX IF NOT EXISTS {index_name}
            ON document_chunks
            USING hnsw ((embedding::vector({dim})) vector_cosine_ops)
            WITH (m = 16, ef_construction = 64)
            WHERE embedding_model_id = '{row.id}' AND is_active = TRUE
            """
        )
    )
    await db.commit()
    await db.refresh(row)
    return row
