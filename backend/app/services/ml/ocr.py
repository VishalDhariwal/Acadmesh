from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from functools import lru_cache

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class OCRProvider(ABC):
    """Abstract OCR provider so RapidOCR / PaddleOCR can be swapped cleanly."""

    @abstractmethod
    def extract_text(self, image_bytes: bytes) -> str:
        """Extract recognized text lines from raw image bytes (PNG/JPEG)."""


class NoOpOCRProvider(OCRProvider):
    """Disabled OCR provider."""

    def extract_text(self, image_bytes: bytes) -> str:
        del image_bytes
        return ""


class RapidOCRProvider(OCRProvider):
    """Lightweight ONNX-backed PaddleOCR model provider (lazy initialized)."""

    def __init__(self) -> None:
        self._engine = None

    def _get_engine(self):
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
        return self._engine

    def extract_text(self, image_bytes: bytes) -> str:
        if not image_bytes:
            return ""
        try:
            engine = self._get_engine()
            result, _ = engine(image_bytes)
            if not result:
                return ""
            lines = [str(item[1]).strip() for item in result if len(item) >= 2 and item[1]]
            return "\n".join(lines).strip()
        except Exception as exc:
            logger.warning("OCR extraction failed on image (%d bytes): %s", len(image_bytes), exc)
            return ""


@lru_cache(maxsize=1)
def get_ocr_provider() -> OCRProvider:
    settings = get_settings()
    if not settings.ocr_enabled:
        return NoOpOCRProvider()
    return RapidOCRProvider()
