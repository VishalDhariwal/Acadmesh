from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from functools import lru_cache

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class RerankerProvider(ABC):
    """Abstract cross-encoder reranker interface."""

    model_name: str

    @abstractmethod
    def score(self, query: str, passages: list[str]) -> list[float]:
        """Return relevance scores aligned 1:1 with input passages."""


class CrossEncoderRerankerProvider(RerankerProvider):
    """Lazy-loaded sentence-transformers CrossEncoder reranker."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None

    def _get_model(self):
        if self._model is None:
            from sentence_transformers import CrossEncoder

            logger.info("Loading local cross-encoder reranker: %s", self.model_name)
            self._model = CrossEncoder(self.model_name)
        return self._model

    def score(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        model = self._get_model()
        pairs = [(query, p) for p in passages]
        scores = model.predict(pairs, show_progress_bar=False)
        return [float(s) for s in scores]


@lru_cache(maxsize=1)
def get_reranker_provider() -> RerankerProvider:
    settings = get_settings()
    return CrossEncoderRerankerProvider(model_name=settings.reranker_model_name)
