from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.documents import (
    Document,
    DocumentAsset,
    DocumentChunk,
    DocumentProcessingJob,
    DocumentVersion,
)
from app.services.ingestion.chunker import build_semantic_chunks
from app.services.ingestion.extractors import ExtractedDocument, extract_document
from app.services.ingestion.structurer import structure_sections
from app.services.ml.embeddings import ensure_active_embedding_model, get_embedding_provider
from app.services.storage.base import get_storage_backend

logger = logging.getLogger(__name__)


async def _update_job_stage(
    db: AsyncSession,
    job: DocumentProcessingJob,
    stage: str,
) -> None:
    job.status = stage
    job.heartbeat_at = datetime.now(UTC)
    await db.commit()


async def run_ingestion_job(db: AsyncSession, job_id: UUID) -> DocumentProcessingJob:
    """Execute Stages 2-6 of the ingestion pipeline for a claimed DocumentProcessingJob."""
    job = await db.get(DocumentProcessingJob, job_id)
    if job is None:
        raise ValueError(f"Job {job_id} not found")

    doc = await db.get(Document, job.document_id)
    version = await db.get(DocumentVersion, job.document_version_id)
    if doc is None or version is None:
        raise ValueError(f"Document or version missing for job {job_id}")

    t_start = time.perf_counter()
    current_stage = "extracting"

    try:
        # Stage 2: Content Extraction (PDF / PPTX / DOCX / TXT + selective OCR + image assets)
        await _update_job_stage(db, job, "extracting")
        storage = get_storage_backend(version.storage_backend)
        raw_bytes = await storage.get_bytes(db, storage_key=version.storage_key)

        t_ext = time.perf_counter()
        extracted: ExtractedDocument = await asyncio.to_thread(
            extract_document, doc.file_extension, raw_bytes
        )
        extract_ms = round((time.perf_counter() - t_ext) * 1000, 1)

        if not extracted.sections:
            raise ValueError("Document yielded zero extractable sections")

        # Stage 3: Academic Structure Identification
        current_stage = "structuring"
        await _update_job_stage(db, job, "structuring")
        embedder = get_embedding_provider()
        model_row = await ensure_active_embedding_model(db, embedder)

        t_struct = time.perf_counter()
        annotations = await structure_sections(
            db,
            course_id=doc.course_id,
            sections=extracted.sections,
            doc_unit_id=doc.unit_id,
            doc_topic_id=doc.topic_id,
            doc_content_type=doc.content_type,
            embedder=embedder,
        )
        struct_ms = round((time.perf_counter() - t_struct) * 1000, 1)

        # Stage 4: Semantic & Structural Chunking
        current_stage = "chunking"
        await _update_job_stage(db, job, "chunking")
        semantic_chunks = build_semantic_chunks(extracted.sections, annotations)
        if not semantic_chunks:
            raise ValueError("Chunker produced zero semantic chunks")

        # Stage 5: Embedding Generation (with chunk_hash dedup reuse)
        current_stage = "embedding"
        await _update_job_stage(db, job, "embedding")
        t_emb = time.perf_counter()

        candidate_hashes = list({c.chunk_hash for c in semantic_chunks})
        existing_rows = (
            await db.execute(
                select(DocumentChunk.chunk_hash, DocumentChunk.embedding).where(
                    DocumentChunk.document_id == doc.id,
                    DocumentChunk.embedding_model_id == model_row.id,
                    DocumentChunk.chunk_hash.in_(candidate_hashes),
                )
            )
        ).all()
        cached_vectors: dict[str, list[float]] = {
            h: list(vec) for h, vec in existing_rows if vec is not None
        }

        missing_texts: list[str] = []
        missing_hashes: list[str] = []
        seen_missing: set[str] = set()
        for chunk in semantic_chunks:
            if chunk.chunk_hash not in cached_vectors and chunk.chunk_hash not in seen_missing:
                seen_missing.add(chunk.chunk_hash)
                missing_hashes.append(chunk.chunk_hash)
                missing_texts.append(chunk.chunk_text)

        if missing_texts:
            new_vectors = await asyncio.to_thread(embedder.embed_documents, missing_texts)
            for ch_hash, vec in zip(missing_hashes, new_vectors, strict=True):
                cached_vectors[ch_hash] = vec

        embed_ms = round((time.perf_counter() - t_emb) * 1000, 1)

        # Stage 6: Atomic Database Indexing (Assets + Chunks + Deactivate old chunks)
        current_stage = "indexing"
        await _update_job_stage(db, job, "indexing")

        # Store visual assets and map sha256 -> DocumentAsset.id
        existing_assets = list(
            await db.scalars(
                select(DocumentAsset).where(
                    DocumentAsset.document_version_id == version.id,
                )
            )
        )
        asset_id_by_hash: dict[str, UUID] = {a.sha256_hash: a.id for a in existing_assets}
        for asset in extracted.assets:
            if asset.sha256_hash in asset_id_by_hash:
                continue
            ext = "jpg" if "jpeg" in asset.mime_type else "png"
            asset_key = (
                f"assets/{doc.course_id}/{doc.id}/{version.id}/{asset.sha256_hash[:16]}.{ext}"
            )
            await storage.put(
                db,
                storage_key=asset_key,
                data=asset.image_bytes,
                mime_type=asset.mime_type,
            )
            asset_row = DocumentAsset(
                document_id=doc.id,
                document_version_id=version.id,
                asset_type=asset.asset_type,
                page_number=asset.page_number,
                slide_number=asset.slide_number,
                caption_text=asset.caption_text,
                ocr_text=asset.ocr_text,
                width=asset.width,
                height=asset.height,
                storage_backend=storage.backend_name,
                storage_key=asset_key,
                sha256_hash=asset.sha256_hash,
            )
            db.add(asset_row)
            await db.flush()
            asset_id_by_hash[asset.sha256_hash] = asset_row.id

        # Deactivate prior active chunks for this document atomically before inserting new ones
        await db.execute(
            update(DocumentChunk)
            .where(DocumentChunk.document_id == doc.id, DocumentChunk.is_active.is_(True))
            .values(is_active=False)
        )

        for chunk in semantic_chunks:
            vec = cached_vectors[chunk.chunk_hash]
            linked_asset_ids = [
                str(asset_id_by_hash[h]) for h in chunk.asset_hashes if h in asset_id_by_hash
            ]
            db.add(
                DocumentChunk(
                    document_id=doc.id,
                    document_version_id=version.id,
                    course_id=doc.course_id,
                    unit_id=chunk.unit_id,
                    topic_id=chunk.topic_id,
                    subtopic_id=chunk.subtopic_id,
                    embedding_model_id=model_row.id,
                    chunk_text=chunk.chunk_text,
                    chunk_hash=chunk.chunk_hash,
                    token_count=chunk.token_count,
                    embedding=vec,
                    content_type=doc.content_type,
                    pedagogical_type=chunk.pedagogical_type,
                    page_number=chunk.page_number,
                    slide_number=chunk.slide_number,
                    lecture_number=chunk.lecture_number,
                    sequence_number=chunk.sequence_number,
                    source_metadata={
                        "heading_path": chunk.heading_path,
                        "asset_ids": linked_asset_ids,
                        "confidence": chunk.confidence,
                        "match_method": chunk.match_method,
                    },
                    is_active=True,
                )
            )

        total_ms = round((time.perf_counter() - t_start) * 1000, 1)
        job.status = "completed"
        job.error_stage = None
        job.error_message = None
        job.locked_by = None
        job.locked_at = None
        job.completed_at = datetime.now(UTC)
        job.heartbeat_at = datetime.now(UTC)
        job.metrics_json = {
            "extractor": extracted.extractor_name,
            "page_count": extracted.page_count,
            "slide_count": extracted.slide_count,
            "ocr_pages_count": extracted.ocr_pages_count,
            "assets_extracted": len(extracted.assets),
            "sections_extracted": len(extracted.sections),
            "chunks_indexed": len(semantic_chunks),
            "embeddings_computed": len(missing_texts),
            "embeddings_reused": len(semantic_chunks) - len(missing_texts),
            "embedding_provider": model_row.provider,
            "embedding_model": model_row.model_name,
            "embedding_version": model_row.version,
            "embedding_dimension": model_row.dimension,
            "normalize_embeddings": model_row.normalize_embeddings,
            "chunking_config": model_row.chunking_config_json,
            "pipeline_version": model_row.pipeline_version,
            "extract_ms": extract_ms,
            "structure_ms": struct_ms,
            "embed_ms": embed_ms,
            "total_ms": total_ms,
        }
        await db.commit()
        await db.refresh(job)
        return job

    except Exception as exc:
        logger.exception("Ingestion job %s failed at stage '%s'", job_id, current_stage)
        await db.rollback()
        failed_job = await db.get(DocumentProcessingJob, job_id)
        if failed_job is not None:
            failed_job.status = "failed"
            failed_job.error_stage = current_stage
            failed_job.error_message = str(exc)[:2000]
            failed_job.locked_by = None
            failed_job.locked_at = None
            failed_job.heartbeat_at = datetime.now(UTC)
            await db.commit()
            await db.refresh(failed_job)
            return failed_job
        raise
