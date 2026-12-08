from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from uuid import UUID

from app.core.config import DEFAULT_CHUNKING_CONFIG
from app.core.config import get_chunking_config as get_chunking_config
from app.services.ingestion.extractors import ExtractedSection
from app.services.ingestion.structurer import StructuredAnnotation

SOFT_TARGET_TOKENS = DEFAULT_CHUNKING_CONFIG["soft_target_tokens"]
MAX_SLIDE_TOKENS = DEFAULT_CHUNKING_CONFIG["max_slide_tokens"]
HARD_MAX_TOKENS = DEFAULT_CHUNKING_CONFIG["hard_max_tokens"]
OVERLAP_WORDS = DEFAULT_CHUNKING_CONFIG["overlap_words"]


def estimate_tokens(text_value: str) -> int:
    """Fast token estimate (~1.33 tokens per whitespace word)."""
    words = len(text_value.split())
    return max(1, (words * 4 + 2) // 3)


def compute_chunk_hash(text_value: str) -> str:
    """Canonical SHA-256 hash of normalized chunk text for embedding deduplication."""
    normalized = re.sub(r"\s+", " ", text_value.strip())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass
class SemanticChunk:
    chunk_text: str
    chunk_hash: str
    token_count: int
    unit_id: UUID | None
    topic_id: UUID | None
    subtopic_id: UUID | None
    pedagogical_type: str
    page_number: int | None
    slide_number: int | None
    lecture_number: int | None
    sequence_number: int
    heading_path: str
    asset_hashes: list[str]
    confidence: float
    match_method: str


def _split_oversized_text(text_value: str, *, max_tokens: int, overlap_words: int) -> list[str]:
    """Split oversized prose along sentence/paragraph boundaries with bounded overlap."""
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text_value) if p.strip()]
    pieces: list[str] = []
    current: list[str] = []
    current_tokens = 0

    for para in paragraphs:
        p_tokens = estimate_tokens(para)
        if p_tokens > max_tokens:
            if current:
                pieces.append("\n\n".join(current))
                current.clear()
                current_tokens = 0
            # Sentence-level fallback split for dense long paragraphs
            sentences = re.split(r"(?<=[.!?])\s+", para)
            sent_buf: list[str] = []
            sent_toks = 0
            for sent in sentences:
                s_tok = estimate_tokens(sent)
                if sent_buf and sent_toks + s_tok > max_tokens:
                    joined = " ".join(sent_buf)
                    pieces.append(joined)
                    tail = joined.split()[-overlap_words:] if overlap_words else []
                    sent_buf = [" ".join(tail), sent] if tail else [sent]
                    sent_toks = estimate_tokens(" ".join(sent_buf))
                else:
                    sent_buf.append(sent)
                    sent_toks += s_tok
            if sent_buf:
                pieces.append(" ".join(sent_buf))
            continue

        if current and current_tokens + p_tokens > max_tokens:
            joined = "\n\n".join(current)
            pieces.append(joined)
            tail = joined.split()[-overlap_words:] if overlap_words else []
            current = [" ".join(tail), para] if tail else [para]
            current_tokens = estimate_tokens("\n\n".join(current))
        else:
            current.append(para)
            current_tokens += p_tokens

    if current:
        pieces.append("\n\n".join(current))
    return pieces


def build_semantic_chunks(
    sections: list[ExtractedSection],
    annotations: list[StructuredAnnotation],
) -> list[SemanticChunk]:
    """Convert structured document sections into boundary-aware semantic chunks."""
    chunks: list[SemanticChunk] = []
    seq = 1

    # Group consecutive small prose sections sharing heading_path + page + topic + pedagogical_type
    idx = 0
    total = len(sections)
    while idx < total:
        sec = sections[idx]
        ann = annotations[idx]
        is_slide = sec.slide_number is not None

        if is_slide:
            tok_count = estimate_tokens(sec.text)
            if tok_count <= MAX_SLIDE_TOKENS:
                parts = [sec.text]
            else:
                parts = _split_oversized_text(
                    sec.text, max_tokens=MAX_SLIDE_TOKENS, overlap_words=0
                )
                parts = [p if p.startswith(sec.title) else f"{sec.title}\n\n{p}" for p in parts]
            for part in parts:
                chunks.append(
                    SemanticChunk(
                        chunk_text=part,
                        chunk_hash=compute_chunk_hash(part),
                        token_count=estimate_tokens(part),
                        unit_id=ann.unit_id,
                        topic_id=ann.topic_id,
                        subtopic_id=ann.subtopic_id,
                        pedagogical_type=ann.pedagogical_type,
                        page_number=None,
                        slide_number=sec.slide_number,
                        lecture_number=sec.lecture_number,
                        sequence_number=seq,
                        heading_path=sec.heading_path,
                        asset_hashes=list(sec.asset_hashes),
                        confidence=ann.confidence,
                        match_method=ann.match_method,
                    )
                )
                seq += 1
            idx += 1
            continue

        # Keep tables, derivations, and numerical examples structurally intact up to HARD_MAX_TOKENS
        if sec.is_table or ann.pedagogical_type in {"derivation", "numerical_example", "pyq"}:
            tok_count = estimate_tokens(sec.text)
            parts = (
                [sec.text]
                if tok_count <= HARD_MAX_TOKENS
                else _split_oversized_text(
                    sec.text, max_tokens=HARD_MAX_TOKENS, overlap_words=OVERLAP_WORDS
                )
            )
            for part in parts:
                chunks.append(
                    SemanticChunk(
                        chunk_text=part,
                        chunk_hash=compute_chunk_hash(part),
                        token_count=estimate_tokens(part),
                        unit_id=ann.unit_id,
                        topic_id=ann.topic_id,
                        subtopic_id=ann.subtopic_id,
                        pedagogical_type=ann.pedagogical_type,
                        page_number=sec.page_number,
                        slide_number=None,
                        lecture_number=sec.lecture_number,
                        sequence_number=seq,
                        heading_path=sec.heading_path,
                        asset_hashes=list(sec.asset_hashes),
                        confidence=ann.confidence,
                        match_method=ann.match_method,
                    )
                )
                seq += 1
            idx += 1
            continue

        # Coalesce adjacent short prose sections sharing same heading and page
        buf_texts = [sec.text]
        buf_tokens = estimate_tokens(sec.text)
        buf_assets = list(sec.asset_hashes)
        j = idx + 1
        while j < total:
            nxt = sections[j]
            nxt_ann = annotations[j]
            if (
                nxt.slide_number is not None
                or nxt.is_table
                or nxt.heading_path != sec.heading_path
                or nxt.page_number != sec.page_number
                or nxt_ann.topic_id != ann.topic_id
                or nxt_ann.pedagogical_type != ann.pedagogical_type
            ):
                break
            nxt_tokens = estimate_tokens(nxt.text)
            if buf_tokens + nxt_tokens > SOFT_TARGET_TOKENS:
                break
            buf_texts.append(nxt.text)
            buf_tokens += nxt_tokens
            for ah in nxt.asset_hashes:
                if ah not in buf_assets:
                    buf_assets.append(ah)
            j += 1

        combined = "\n\n".join(buf_texts)
        parts = (
            [combined]
            if estimate_tokens(combined) <= MAX_SLIDE_TOKENS
            else _split_oversized_text(
                combined, max_tokens=SOFT_TARGET_TOKENS, overlap_words=OVERLAP_WORDS
            )
        )
        for part in parts:
            chunks.append(
                SemanticChunk(
                    chunk_text=part,
                    chunk_hash=compute_chunk_hash(part),
                    token_count=estimate_tokens(part),
                    unit_id=ann.unit_id,
                    topic_id=ann.topic_id,
                    subtopic_id=ann.subtopic_id,
                    pedagogical_type=ann.pedagogical_type,
                    page_number=sec.page_number,
                    slide_number=None,
                    lecture_number=sec.lecture_number,
                    sequence_number=seq,
                    heading_path=sec.heading_path,
                    asset_hashes=buf_assets,
                    confidence=ann.confidence,
                    match_method=ann.match_method,
                )
            )
            seq += 1
        idx = j

    return chunks
