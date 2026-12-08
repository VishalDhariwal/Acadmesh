from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.config import get_settings
from app.models.academic import CourseUnit, Subtopic, Topic, TopicPrerequisite
from app.models.documents import EmbeddingModel
from app.schemas.retrieval import (
    CitationRead,
    CourseRef,
    RetrievalQueryRequest,
    RetrievalQueryResponse,
    RetrievalScoreBreakdown,
    RetrievalTimingRead,
    RetrievedChunkRead,
    TopicOutlineContext,
    TopicRef,
    UnitRef,
)
from app.services.academic_service import _ensure_course_read_access
from app.services.ml.embeddings import ensure_active_embedding_model, get_embedding_provider
from app.services.ml.reranker import get_reranker_provider
from app.services.retrieval.fts import build_fts_query_plan
from app.services.retrieval.intent import classify_query_intent, get_retrieval_profile
from app.services.retrieval.query_cache import embed_query_cached, rerank_passages_bounded

logger = logging.getLogger(__name__)

_RRF_K = 20.0


@dataclass
class _CandidateRecord:
    chunk_id: UUID
    document_id: UUID
    document_title: str
    attribution_author: str | None
    contributor_name: str | None
    content_type: str
    pedagogical_type: str
    chunk_text: str
    token_count: int
    unit_id: UUID | None
    topic_id: UUID | None
    page_number: int | None
    slide_number: int | None
    lecture_number: int | None
    sequence_number: int
    source_metadata: dict[str, Any]
    vector_score: float | None = None
    vector_rank: int | None = None
    fts_score: float | None = None
    fts_rank: int | None = None
    rrf_score: float = 0.0
    rerank_score: float | None = None
    final_score: float = 0.0
    is_adjacent_expansion: bool = False
    asset_ids: list[str] = field(default_factory=list)


def _format_pgvector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{float(v):.8f}" for v in vec) + "]"


async def _enable_iterative_hnsw_scan(db: AsyncSession) -> None:
    """Enable pgvector 0.8+ relaxed iterative scan inside a savepoint."""
    try:
        async with db.begin_nested():
            await db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    except Exception:
        pass


async def _build_topic_context(
    db: AsyncSession,
    *,
    course_id: UUID,
    topic_id: UUID | None,
    candidates: list[_CandidateRecord],
    unit_map: dict[UUID, CourseUnit],
) -> TopicOutlineContext | None:
    target_topic_id = topic_id
    if target_topic_id is None:
        for cand in candidates:
            if cand.topic_id is not None:
                target_topic_id = cand.topic_id
                break
    if target_topic_id is None:
        return None

    topic = await db.get(Topic, target_topic_id)
    if topic is None or topic.course_id != course_id:
        return None

    subtopics = list(
        await db.scalars(
            select(Subtopic.title)
            .where(Subtopic.topic_id == topic.id)
            .order_by(Subtopic.sequence_order.asc())
        )
    )
    prereq_rows = list(
        await db.scalars(select(TopicPrerequisite).where(TopicPrerequisite.topic_id == topic.id))
    )
    prereq_refs: list[TopicRef] = []
    if prereq_rows:
        prereq_ids = [pr.prerequisite_topic_id for pr in prereq_rows]
        prereq_topics = list(await db.scalars(select(Topic).where(Topic.id.in_(prereq_ids))))
        prereq_refs = [TopicRef(id=pt.id, title=pt.title) for pt in prereq_topics]

    unit_obj = unit_map.get(topic.unit_id) if topic.unit_id else None
    return TopicOutlineContext(
        topic_id=topic.id,
        title=topic.title,
        unit_title=unit_obj.title if unit_obj else None,
        summary_text=topic.summary_text or topic.description,
        subtopics=subtopics,
        prerequisites=prereq_refs,
    )


async def retrieve_course_material(
    db: AsyncSession,
    *,
    user: CurrentUser,
    payload: RetrievalQueryRequest,
    allow_unverified: bool = False,
) -> RetrievalQueryResponse:
    """Execute hybrid pgvector + PostgreSQL FTS retrieval with strict course/citation scoping."""
    t_total_start = time.perf_counter()
    settings = get_settings()

    # 1. Verify course read access before touching any chunks
    course, _ = await _ensure_course_read_access(db, payload.course_id, user)

    # 2. Classify intent & select retrieval strategy profile
    detected_intent, intent_confidence = classify_query_intent(payload.query, payload.intent)
    profile = get_retrieval_profile(detected_intent)
    fts_plan = build_fts_query_plan(payload.query)

    # Load active embedding model record (dimension-agnostic)
    embedder = get_embedding_provider()
    active_model = await db.scalar(
        select(EmbeddingModel).where(
            EmbeddingModel.provider == embedder.provider_name,
            EmbeddingModel.model_name == embedder.model_name,
            EmbeddingModel.version == embedder.version,
        )
    )
    if active_model is None:
        active_model = await ensure_active_embedding_model(db, embedder)

    dim = int(active_model.dimension)
    candidate_limit = max(payload.top_k * 4, 25)

    # Load course unit/topic lookup maps for context & citations
    units = list(await db.scalars(select(CourseUnit).where(CourseUnit.course_id == course.id)))
    unit_map = {u.id: u for u in units}
    topics = list(await db.scalars(select(Topic).where(Topic.course_id == course.id)))
    topic_map = {t.id: t for t in topics}

    hinted_unit_id: UUID | None = None
    if payload.unit_id is None and fts_plan.unit_number_hint is not None:
        for u in units:
            if u.unit_number == fts_plan.unit_number_hint:
                hinted_unit_id = u.id
                break

    # Build mandatory permission + verification WHERE clause
    filter_clauses = [
        "dc.course_id = :course_id",
        "dc.is_active = TRUE",
        "dc.embedding_model_id = :embedding_model_id",
        "d.is_deleted = FALSE",
        "d.visibility = 'shared_course'",
    ]
    base_params: dict[str, Any] = {
        "course_id": str(course.id),
        "embedding_model_id": str(active_model.id),
        "candidate_limit": candidate_limit,
    }
    if not (allow_unverified and user.is_admin):
        filter_clauses.append("d.verification_status = 'approved'")

    if payload.unit_id is not None:
        filter_clauses.append("dc.unit_id = :unit_id")
        base_params["unit_id"] = str(payload.unit_id)
    if payload.topic_id is not None:
        filter_clauses.append("dc.topic_id = :topic_id")
        base_params["topic_id"] = str(payload.topic_id)
    if payload.content_types:
        filter_clauses.append("dc.content_type = ANY(:content_types)")
        base_params["content_types"] = list(payload.content_types)

    where_sql = " AND ".join(filter_clauses)

    candidates: dict[UUID, _CandidateRecord] = {}

    def _upsert_candidate(row: Any) -> _CandidateRecord:
        cid = UUID(str(row.chunk_id))
        existing = candidates.get(cid)
        if existing is not None:
            return existing
        meta = dict(row.source_metadata or {})
        rec = _CandidateRecord(
            chunk_id=cid,
            document_id=UUID(str(row.document_id)),
            document_title=str(row.document_title),
            attribution_author=row.attribution_author,
            contributor_name=getattr(row, "contributor_name", None) or row.attribution_author,
            content_type=str(row.content_type),
            pedagogical_type=str(row.pedagogical_type),
            chunk_text=str(row.chunk_text),
            token_count=int(row.token_count),
            unit_id=UUID(str(row.unit_id)) if row.unit_id else None,
            topic_id=UUID(str(row.topic_id)) if row.topic_id else None,
            page_number=row.page_number,
            slide_number=row.slide_number,
            lecture_number=row.lecture_number,
            sequence_number=int(row.sequence_number),
            source_metadata=meta,
            asset_ids=[str(a) for a in meta.get("asset_ids", [])],
        )
        candidates[cid] = rec
        return rec

    embed_ms = 0.0
    vector_ms = 0.0
    fts_ms = 0.0
    rerank_ms = 0.0
    cache_hit = False

    # 3. Semantic Vector Search (pgvector)
    if payload.mode in {"hybrid", "vector_only"}:
        t_emb = time.perf_counter()
        query_vec, cache_hit = await embed_query_cached(embedder, payload.query)
        embed_ms = round((time.perf_counter() - t_emb) * 1000, 2)

        t_vec = time.perf_counter()
        await _enable_iterative_hnsw_scan(db)
        vec_sql = text(
            f"""
            SELECT
                dc.id AS chunk_id,
                dc.document_id,
                d.title AS document_title,
                d.attribution_author,
                COALESCE(d.instructor_name, d.attribution_author) AS contributor_name,
                dc.content_type,
                dc.pedagogical_type,
                dc.chunk_text,
                dc.token_count,
                dc.unit_id,
                dc.topic_id,
                dc.page_number,
                dc.slide_number,
                dc.lecture_number,
                dc.sequence_number,
                dc.source_metadata,
                1.0 - (dc.embedding::vector({dim}) <=> CAST(:qvec AS vector({dim}))) AS vector_score
            FROM document_chunks dc
            JOIN documents d ON d.id = dc.document_id
            WHERE {where_sql}
            ORDER BY (dc.embedding::vector({dim}) <=> CAST(:qvec AS vector({dim}))) ASC
            LIMIT :candidate_limit
            """
        )
        vec_rows = (
            await db.execute(vec_sql, {**base_params, "qvec": _format_pgvector_literal(query_vec)})
        ).all()
        vector_ms = round((time.perf_counter() - t_vec) * 1000, 2)

        for rank_idx, row in enumerate(vec_rows, start=1):
            rec = _upsert_candidate(row)
            rec.vector_rank = rank_idx
            rec.vector_score = round(float(row.vector_score), 4)

    # 4. Keyword Full-Text Search (PostgreSQL tsvector GIN)
    if payload.mode in {"hybrid", "fts_only"} and fts_plan.or_websearch_query:
        t_fts = time.perf_counter()
        fts_sql = text(
            f"""
            WITH q AS (
                SELECT
                    websearch_to_tsquery('english', :and_query) AS and_tsq,
                    websearch_to_tsquery('english', :or_query) AS or_tsq
            )
            SELECT
                dc.id AS chunk_id,
                dc.document_id,
                d.title AS document_title,
                d.attribution_author,
                COALESCE(d.instructor_name, d.attribution_author) AS contributor_name,
                dc.content_type,
                dc.pedagogical_type,
                dc.chunk_text,
                dc.token_count,
                dc.unit_id,
                dc.topic_id,
                dc.page_number,
                dc.slide_number,
                dc.lecture_number,
                dc.sequence_number,
                dc.source_metadata,
                (
                    ts_rank_cd(dc.search_vector, q.or_tsq, 32)
                    + CASE
                        WHEN q.and_tsq IS NOT NULL AND dc.search_vector @@ q.and_tsq
                        THEN 0.5 * ts_rank_cd(dc.search_vector, q.and_tsq, 32)
                        ELSE 0.0
                    END
                ) AS fts_score
            FROM document_chunks dc
            JOIN documents d ON d.id = dc.document_id
            CROSS JOIN q
            WHERE {where_sql}
              AND dc.search_vector @@ q.or_tsq
            ORDER BY fts_score DESC
            LIMIT :candidate_limit
            """
        )
        fts_rows = (
            await db.execute(
                fts_sql,
                {
                    **base_params,
                    "and_query": fts_plan.and_websearch_query,
                    "or_query": fts_plan.or_websearch_query,
                },
            )
        ).all()
        fts_ms = round((time.perf_counter() - t_fts) * 1000, 2)

        for rank_idx, row in enumerate(fts_rows, start=1):
            rec = _upsert_candidate(row)
            rec.fts_rank = rank_idx
            rec.fts_score = round(float(row.fts_score), 4)

    # 5. Merge via RRF + Semantic/Lexical Calibration + Intent Boosts + Unit Hint Boost
    lowered_query = payload.query.lower()
    focused_lower = [t.lower() for t in fts_plan.focused_terms]
    identifier_tokens = [
        t.lower() for t in fts_plan.focused_terms if "_" in t or any(ch.isdigit() for ch in t)
    ]
    for rec in candidates.values():
        rrf = 0.0
        if rec.vector_rank is not None:
            rrf += profile.vector_weight / (_RRF_K + rec.vector_rank)
        if rec.fts_rank is not None:
            rrf += profile.fts_weight / (_RRF_K + rec.fts_rank)
        if rec.vector_score is not None:
            rrf += 0.025 * max(0.0, rec.vector_score)

        lowered_chunk = rec.chunk_text.lower()
        if focused_lower:
            exact_hits = sum(
                1
                for tok in focused_lower
                if re.search(rf"(?<![a-z0-9_]){re.escape(tok)}(?![a-z0-9_])", lowered_chunk)
            )
            rrf += 0.018 * (exact_hits / len(focused_lower))
        if identifier_tokens:
            id_hits = sum(1 for tok in identifier_tokens if tok in lowered_chunk)
            if id_hits:
                rrf += 0.025 * (id_hits / len(identifier_tokens))

        # Scale pedagogical and content boosts relative to RRF rank signals so they
        # break ties toward the right material type without overriding topic relevance.
        rrf += 0.35 * (
            profile.pedagogical_boosts.get(rec.pedagogical_type, 0.0)
            + profile.content_type_boosts.get(rec.content_type, 0.0)
        )

        if hinted_unit_id is not None and rec.unit_id == hinted_unit_id:
            rrf += 0.028
        if rec.topic_id and rec.topic_id in topic_map:
            if topic_map[rec.topic_id].title.lower() in lowered_query:
                rrf += 0.012

        rec.rrf_score = round(rrf, 6)
        rec.final_score = rec.rrf_score

    ranked = sorted(candidates.values(), key=lambda c: c.final_score, reverse=True)

    # 6. Optional Cross-Encoder Reranking
    should_rerank = payload.rerank if payload.rerank is not None else settings.reranker_enabled
    reranked = False
    if should_rerank and ranked:
        t_rr = time.perf_counter()
        rerank_pool = ranked[:15]
        reranker = get_reranker_provider()
        scores = await rerank_passages_bounded(
            reranker, payload.query, [c.chunk_text for c in rerank_pool]
        )
        for rec, ce_score in zip(rerank_pool, scores, strict=True):
            rec.rerank_score = round(float(ce_score), 4)
            rec.final_score = round(rec.rrf_score + 0.02 * _sigmoid(ce_score), 6)
        reranked = True
        rerank_ms = round((time.perf_counter() - t_rr) * 1000, 2)
        ranked = sorted(rerank_pool, key=lambda c: c.final_score, reverse=True) + ranked[15:]

    # 7. Select Top-K + Optional Adjacent Sequence Expansion within Char Budget
    selected = ranked[: payload.top_k]
    final_items: list[_CandidateRecord] = []
    seen_ids: set[UUID] = set()
    used_chars = 0
    truncated_by_budget = False

    for rec in selected:
        if rec.chunk_id not in seen_ids:
            if final_items and used_chars + len(rec.chunk_text) > payload.max_chars:
                truncated_by_budget = True
                break
            seen_ids.add(rec.chunk_id)
            final_items.append(rec)
            used_chars += len(rec.chunk_text)

    if (
        payload.include_adjacent
        and profile.expand_adjacent
        and final_items
        and not truncated_by_budget
    ):
        top_anchor = final_items[0]
        adj_rows = (
            await db.execute(
                text(
                    f"""
                    SELECT
                        dc.id AS chunk_id,
                        dc.document_id,
                        d.title AS document_title,
                        d.attribution_author,
                        COALESCE(d.instructor_name, d.attribution_author) AS contributor_name,
                        dc.content_type,
                        dc.pedagogical_type,
                        dc.chunk_text,
                        dc.token_count,
                        dc.unit_id,
                        dc.topic_id,
                        dc.page_number,
                        dc.slide_number,
                        dc.lecture_number,
                        dc.sequence_number,
                        dc.source_metadata
                    FROM document_chunks dc
                    JOIN documents d ON d.id = dc.document_id
                    WHERE {where_sql}
                      AND dc.document_id = :anchor_doc_id
                      AND dc.sequence_number IN (:prev_seq, :next_seq)
                    ORDER BY dc.sequence_number ASC
                    """
                ),
                {
                    **base_params,
                    "anchor_doc_id": str(top_anchor.document_id),
                    "prev_seq": top_anchor.sequence_number - 1,
                    "next_seq": top_anchor.sequence_number + 1,
                },
            )
        ).all()

        for row in adj_rows:
            cid = UUID(str(row.chunk_id))
            if cid in seen_ids:
                continue
            txt = str(row.chunk_text)
            if used_chars + len(txt) > payload.max_chars:
                truncated_by_budget = True
                break
            meta = dict(row.source_metadata or {})
            seen_ids.add(cid)
            final_items.append(
                _CandidateRecord(
                    chunk_id=cid,
                    document_id=UUID(str(row.document_id)),
                    document_title=str(row.document_title),
                    attribution_author=row.attribution_author,
                    contributor_name=(
                        getattr(row, "contributor_name", None) or row.attribution_author
                    ),
                    content_type=str(row.content_type),
                    pedagogical_type=str(row.pedagogical_type),
                    chunk_text=txt,
                    token_count=int(row.token_count),
                    unit_id=UUID(str(row.unit_id)) if row.unit_id else None,
                    topic_id=UUID(str(row.topic_id)) if row.topic_id else None,
                    page_number=row.page_number,
                    slide_number=row.slide_number,
                    lecture_number=row.lecture_number,
                    sequence_number=int(row.sequence_number),
                    source_metadata=meta,
                    rrf_score=top_anchor.rrf_score,
                    final_score=top_anchor.final_score,
                    is_adjacent_expansion=True,
                    asset_ids=[str(a) for a in meta.get("asset_ids", [])],
                )
            )
            used_chars += len(txt)

    # 8. Build Topic Context & Strict Citations
    topic_context = None
    if profile.include_topic_outline or profile.include_prerequisites:
        topic_context = await _build_topic_context(
            db,
            course_id=course.id,
            topic_id=payload.topic_id,
            candidates=final_items,
            unit_map=unit_map,
        )

    course_ref = CourseRef(id=course.id, code=course.code, title=course.title)
    results: list[RetrievedChunkRead] = []
    for rec in final_items:
        unit_obj = unit_map.get(rec.unit_id) if rec.unit_id else None
        topic_obj = topic_map.get(rec.topic_id) if rec.topic_id else None
        results.append(
            RetrievedChunkRead(
                chunk_id=rec.chunk_id,
                text=rec.chunk_text,
                pedagogical_type=rec.pedagogical_type,
                token_count=rec.token_count,
                knowledge_source="shared",
                is_adjacent_expansion=rec.is_adjacent_expansion,
                citation=CitationRead(
                    chunk_id=rec.chunk_id,
                    document_id=rec.document_id,
                    document_title=rec.document_title,
                    content_type=rec.content_type,
                    attribution_author=rec.attribution_author,
                    course=course_ref,
                    unit=(
                        UnitRef(
                            id=unit_obj.id,
                            unit_number=unit_obj.unit_number,
                            title=unit_obj.title,
                        )
                        if unit_obj
                        else None
                    ),
                    topic=(TopicRef(id=topic_obj.id, title=topic_obj.title) if topic_obj else None),
                    page_number=rec.page_number,
                    slide_number=rec.slide_number,
                    lecture_number=rec.lecture_number,
                    heading_path=rec.source_metadata.get("heading_path"),
                    asset_ids=rec.asset_ids,
                    knowledge_source="shared",
                    source_origin="shared_university_library",
                    contributor_name=rec.contributor_name or rec.attribution_author,
                ),
                scores=RetrievalScoreBreakdown(
                    vector_score=rec.vector_score,
                    vector_rank=rec.vector_rank,
                    fts_score=rec.fts_score,
                    fts_rank=rec.fts_rank,
                    rrf_score=rec.rrf_score,
                    rerank_score=rec.rerank_score,
                    final_score=rec.final_score,
                ),
            )
        )

    total_ms = round((time.perf_counter() - t_total_start) * 1000, 2)
    return RetrievalQueryResponse(
        course_id=course.id,
        query=payload.query,
        detected_intent=detected_intent,
        intent_confidence=intent_confidence,
        mode=payload.mode,
        source="shared",
        sources_searched=["shared"],
        reranked=reranked,
        truncated_by_budget=truncated_by_budget,
        total_returned=len(results),
        topic_context=topic_context,
        results=results,
        timing=RetrievalTimingRead(
            embed_ms=embed_ms,
            vector_ms=vector_ms,
            fts_ms=fts_ms,
            rerank_ms=rerank_ms,
            total_ms=total_ms,
            cache_hit=cache_hit,
        ),
    )


def _sigmoid(x: float) -> float:
    import math

    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)
