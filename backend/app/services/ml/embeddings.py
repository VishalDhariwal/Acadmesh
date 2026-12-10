from __future__ import annotations

import hashlib
import logging
import math
import time
from abc import ABC, abstractmethod
from functools import lru_cache
from pathlib import Path

import numpy as np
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


def resolve_model_cache_dir(cache_dir: str | Path | None = None) -> Path:
    """Resolve persistent local directory for cached ONNX/tokenizer model files."""
    settings = get_settings()
    raw = cache_dir or settings.model_cache_dir
    base = (
        Path(raw).expanduser().resolve()
        if raw
        else (Path.home() / ".studyos" / "models").resolve()
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


def export_bge_to_onnx_dir(model_name: str, target_dir: Path) -> tuple[Path, Path]:
    """Export a cached Transformers BGE model to CPU ONNX + tokenizer.json."""
    import torch
    from transformers import AutoModel, AutoTokenizer

    target_dir.mkdir(parents=True, exist_ok=True)
    onnx_path = target_dir / "model.onnx"
    tok_path = target_dir / "tokenizer.json"
    if onnx_path.is_file() and tok_path.is_file():
        return onnx_path, tok_path

    tok = AutoTokenizer.from_pretrained(model_name)
    model = AutoModel.from_pretrained(model_name)
    model.eval()
    if not tok_path.is_file():
        tok.backend_tokenizer.save(str(tok_path))

    sample = tok(
        ["StudyOS ONNX export calibration sentence."],
        padding=True,
        truncation=True,
        max_length=512,
        return_tensors="pt",
    )
    input_names = ["input_ids", "attention_mask"]
    args: tuple = (sample["input_ids"], sample["attention_mask"])
    dynamic_axes = {
        "input_ids": {0: "batch_size", 1: "seq_len"},
        "attention_mask": {0: "batch_size", 1: "seq_len"},
        "last_hidden_state": {0: "batch_size", 1: "seq_len"},
    }
    if "token_type_ids" in sample:
        input_names.append("token_type_ids")
        args = (sample["input_ids"], sample["attention_mask"], sample["token_type_ids"])
        dynamic_axes["token_type_ids"] = {0: "batch_size", 1: "seq_len"}

    class _OnnxExportWrapper(torch.nn.Module):
        def __init__(self, inner: torch.nn.Module) -> None:
            super().__init__()
            self.inner = inner

        def forward(
            self,
            input_ids: torch.Tensor,
            attention_mask: torch.Tensor,
            token_type_ids: torch.Tensor | None = None,
        ) -> torch.Tensor:
            if token_type_ids is not None:
                return self.inner(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                    token_type_ids=token_type_ids,
                ).last_hidden_state
            return self.inner(
                input_ids=input_ids, attention_mask=attention_mask
            ).last_hidden_state

    wrapper = _OnnxExportWrapper(model).eval()
    torch.onnx.export(
        wrapper,
        args,
        str(onnx_path),
        input_names=input_names,
        output_names=["last_hidden_state"],
        dynamic_axes=dynamic_axes,
        opset_version=17,
        dynamo=False,
    )
    return onnx_path, tok_path


class ONNXBGEEmbeddingProvider(EmbeddingProvider):
    """Lightweight CPU ONNX Runtime embedder matching BAAI/bge-small-en-v1.5 (384d, CLS+L2)."""

    inference_runtime = "onnxruntime"

    def __init__(
        self,
        *,
        model_name: str,
        version: str,
        dimension: int,
        normalize: bool = True,
        batch_size: int = 32,
        cache_dir: str | Path | None = None,
        onnx_dir: str | Path | None = None,
    ) -> None:
        self.provider_name = "bge"
        self.model_name = model_name
        self.version = version
        self.dimension = dimension
        self.normalize = normalize
        self.batch_size = batch_size
        self.cache_dir = resolve_model_cache_dir(cache_dir)
        self._explicit_onnx_dir = Path(onnx_dir).expanduser().resolve() if onnx_dir else None
        self._session = None
        self._tokenizer = None
        self._input_names: list[str] = []

    def _model_slug_dir(self) -> Path:
        if self._explicit_onnx_dir is not None:
            return self._explicit_onnx_dir
        safe_slug = self.model_name.replace("/", "--")
        return self.cache_dir / f"{safe_slug}-onnx"

    def is_cached(self) -> bool:
        target = self._model_slug_dir()
        if (target / "model.onnx").is_file() and (target / "tokenizer.json").is_file():
            return True
        try:
            from huggingface_hub import hf_hub_download

            hf_hub_download(self.model_name, "onnx/model.onnx", local_files_only=True)
            hf_hub_download(self.model_name, "tokenizer.json", local_files_only=True)
            return True
        except Exception:
            return False

    def _ensure_model_files(self) -> tuple[Path, Path]:
        target = self._model_slug_dir()
        onnx_path = target / "model.onnx"
        tok_path = target / "tokenizer.json"
        if onnx_path.is_file() and tok_path.is_file():
            return onnx_path, tok_path

        try:
            from huggingface_hub import hf_hub_download

            dl_tok = Path(hf_hub_download(self.model_name, "tokenizer.json", local_files_only=True))
            dl_onnx = Path(
                hf_hub_download(self.model_name, "onnx/model.onnx", local_files_only=True)
            )
            return dl_onnx, dl_tok
        except Exception:
            pass

        target.mkdir(parents=True, exist_ok=True)
        try:
            from huggingface_hub import hf_hub_download

            dl_tok = Path(hf_hub_download(self.model_name, "tokenizer.json"))
            dl_onnx = Path(hf_hub_download(self.model_name, "onnx/model.onnx"))
            if not tok_path.is_file():
                tok_path.write_bytes(dl_tok.read_bytes())
            if not onnx_path.is_file():
                onnx_path.write_bytes(dl_onnx.read_bytes())
            return onnx_path, tok_path
        except Exception as hub_exc:
            logger.info("HF direct ONNX fetch skipped (%s); trying local export", hub_exc)

        return export_bge_to_onnx_dir(self.model_name, target)

    def _load(self) -> None:
        if self._session is not None and self._tokenizer is not None:
            return
        import onnxruntime as ort
        from tokenizers import Tokenizer

        onnx_path, tok_path = self._ensure_model_files()
        tok = Tokenizer.from_file(str(tok_path))
        tok.enable_truncation(max_length=512)
        tok.enable_padding(pad_id=0, pad_token="[PAD]")
        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess = ort.InferenceSession(
            str(onnx_path),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self._tokenizer = tok
        self._session = sess
        self._input_names = [inp.name for inp in sess.get_inputs()]

    def _encode_batch(self, texts: list[str]) -> list[list[float]]:
        self._load()
        assert self._tokenizer is not None and self._session is not None
        encodings = self._tokenizer.encode_batch(texts)
        input_ids = np.asarray([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.asarray([e.attention_mask for e in encodings], dtype=np.int64)
        feeds: dict[str, np.ndarray] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.asarray([e.type_ids for e in encodings], dtype=np.int64)

        outputs = self._session.run(None, feeds)
        token_embeddings = outputs[0]
        cls_vecs = np.asarray(token_embeddings[:, 0, :], dtype=np.float32)
        if self.normalize:
            norms = np.linalg.norm(cls_vecs, axis=1, keepdims=True)
            norms = np.maximum(norms, 1e-12)
            cls_vecs = cls_vecs / norms
        self.dimension = int(cls_vecs.shape[1])
        return cls_vecs.tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        for idx in range(0, len(texts), self.batch_size):
            out.extend(self._encode_batch(texts[idx : idx + self.batch_size]))
        return out

    def embed_query(self, query_text: str) -> list[float]:
        prefixed = (
            f"{BGE_QUERY_INSTRUCTION}{query_text.strip()}"
            if "bge" in self.model_name.lower()
            else query_text.strip()
        )
        return self._encode_batch([prefixed])[0]


def ensure_onnx_model_downloaded(
    *,
    model_name: str | None = None,
    cache_dir: str | Path | None = None,
    onnx_dir: str | Path | None = None,
) -> dict[str, object]:
    """Ensure ONNX model.onnx + tokenizer.json are cached locally with non-empty integrity."""
    settings = get_settings()
    provider = ONNXBGEEmbeddingProvider(
        model_name=model_name or settings.embedding_model_name,
        version=settings.embedding_model_version,
        dimension=int(settings.embedding_dimension),
        normalize=bool(settings.embedding_normalize),
        batch_size=int(settings.embedding_batch_size),
        cache_dir=cache_dir or settings.model_cache_dir,
        onnx_dir=onnx_dir or settings.onnx_model_path,
    )
    already_cached = provider.is_cached()
    onnx_path, tok_path = provider._ensure_model_files()
    onnx_sha = hashlib.sha256(onnx_path.read_bytes()).hexdigest()
    tok_sha = hashlib.sha256(tok_path.read_bytes()).hexdigest()
    return {
        "status": "ready",
        "already_cached": already_cached,
        "model_name": provider.model_name,
        "dimension": provider.dimension,
        "model_dir": str(onnx_path.parent),
        "onnx_size_bytes": onnx_path.stat().st_size,
        "onnx_sha256": onnx_sha,
        "tokenizer_sha256": tok_sha,
    }


def get_embedding_model_status() -> dict[str, object]:
    """Inspect active embedding provider status without forcing a model download."""
    settings = get_settings()
    kind = settings.embedding_provider.strip().lower()
    if kind == "deterministic":
        return {
            "status": "ready",
            "provider": "deterministic",
            "inference_runtime": "hash",
            "model_name": settings.embedding_model_name,
            "dimension": settings.embedding_dimension,
        }
    if kind == "onnx":
        provider = ONNXBGEEmbeddingProvider(
            model_name=settings.embedding_model_name,
            version=settings.embedding_model_version,
            dimension=settings.embedding_dimension,
            normalize=settings.embedding_normalize,
            batch_size=settings.embedding_batch_size,
            cache_dir=settings.model_cache_dir,
            onnx_dir=settings.onnx_model_path,
        )
        return {
            "status": "ready" if provider.is_cached() else "not_downloaded",
            "provider": "bge",
            "inference_runtime": "onnxruntime",
            "model_name": settings.embedding_model_name,
            "dimension": settings.embedding_dimension,
            "cache_dir": str(provider._model_slug_dir()),
        }
    return {
        "status": "ready",
        "provider": kind,
        "inference_runtime": "sentence_transformers",
        "model_name": settings.embedding_model_name,
        "dimension": settings.embedding_dimension,
    }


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
    if provider_kind == "onnx":
        return ONNXBGEEmbeddingProvider(
            model_name=settings.embedding_model_name,
            version=settings.embedding_model_version,
            dimension=settings.embedding_dimension,
            normalize=settings.embedding_normalize,
            batch_size=settings.embedding_batch_size,
            cache_dir=settings.model_cache_dir,
            onnx_dir=settings.onnx_model_path,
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


@lru_cache(maxsize=4)
def _build_cached_onnx_provider(
    model_name: str,
    version: str,
    dimension: int,
    normalize: bool,
    batch_size: int,
    cache_dir: str | None,
    onnx_dir: str | None,
) -> ONNXBGEEmbeddingProvider:
    return ONNXBGEEmbeddingProvider(
        model_name=model_name,
        version=version,
        dimension=dimension,
        normalize=normalize,
        batch_size=batch_size,
        cache_dir=cache_dir,
        onnx_dir=onnx_dir,
    )


def get_desktop_embedding_provider() -> EmbeddingProvider:
    """Resolve CPU-first embedding provider for desktop/local runtime (ONNX before PyTorch)."""
    settings = get_settings()
    provider_kind = settings.embedding_provider.strip().lower()
    if provider_kind in {"deterministic", "onnx"}:
        return get_embedding_provider()

    onnx_provider = _build_cached_onnx_provider(
        settings.embedding_model_name,
        settings.embedding_model_version,
        int(settings.embedding_dimension),
        bool(settings.embedding_normalize),
        int(settings.embedding_batch_size),
        settings.model_cache_dir,
        settings.onnx_model_path,
    )
    if onnx_provider.is_cached():
        return onnx_provider

    # Prefer zero-PyTorch ONNX runtime if onnxruntime + tokenizers are available cleanly
    try:
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401

        return onnx_provider
    except ImportError:
        return get_embedding_provider()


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
