from __future__ import annotations

import math
import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import CourseUnit, Subtopic, Topic
from app.services.ingestion.extractors import ExtractedSection
from app.services.ml.embeddings import EmbeddingProvider

_UNIT_NUM_RE = re.compile(r"\b(?:unit|module)\s*[-:#]?\s*(\d+)\b", re.IGNORECASE)
_PYQ_RE = re.compile(
    r"\b(?:pyq|previous\s+year|mid[\s-]?sem|end[\s-]?sem|q\.\s*\d+|marks\s*[:=\[])\b",
    re.IGNORECASE,
)
_ALGO_RE = re.compile(
    r"\b(?:algorithm|pseudocode|procedure|time\s+complexity|space\s+complexity|step\s*1\b)\b",
    re.IGNORECASE,
)
_DERIV_RE = re.compile(
    r"\b(?:proof|derive|derivation|hence\s+proved|q\.e\.d\.?|substituting)\b",
    re.IGNORECASE,
)
_FORMULA_RE = re.compile(
    r"\b(?:formula|theorem|lemma|equation|identity)\b|[=∑∫→∈∀∃δλ]",
    re.IGNORECASE,
)
_NUMERICAL_RE = re.compile(
    r"\b(?:numerical|example\s*\d*|solved\s+example|problem\s*\d*|calculate|minimize\s+the)\b",
    re.IGNORECASE,
)
_DEF_RE = re.compile(r"\b(?:definition|is\s+defined\s+as|refers\s+to)\b", re.IGNORECASE)
_OUTLINE_RE = re.compile(
    r"\b(?:syllabus|course\s+outcomes?|course\s+objectives?|text\s*books?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class HierarchyUnitNode:
    id: UUID
    unit_number: int | None
    title: str


@dataclass(frozen=True)
class HierarchyTopicNode:
    id: UUID
    unit_id: UUID | None
    title: str
    description: str | None = None
    title_embedding: list[float] | None = None


@dataclass(frozen=True)
class HierarchySubtopicNode:
    id: UUID
    topic_id: UUID
    title: str


@dataclass(frozen=True)
class StructuredAnnotation:
    unit_id: UUID | None
    topic_id: UUID | None
    subtopic_id: UUID | None
    pedagogical_type: str
    confidence: float
    match_method: str


def detect_pedagogical_type(section: ExtractedSection, doc_content_type: str) -> str:
    """Classify section pedagogical intent using content-type and lexical rules."""
    combined = f"{section.title}\n{section.text}"
    if doc_content_type == "pyq" or _PYQ_RE.search(combined):
        return "pyq"
    if doc_content_type == "syllabus" or _OUTLINE_RE.search(combined):
        return "outline"
    if doc_content_type == "solved_examples" or _NUMERICAL_RE.search(combined):
        return "numerical_example"
    if _ALGO_RE.search(combined):
        return "algorithm"
    if _DERIV_RE.search(combined):
        return "derivation"
    if _FORMULA_RE.search(combined):
        return "formula"
    if _DEF_RE.search(combined):
        return "definition"
    return "concept"


def _cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def structure_sections_in_memory(
    *,
    sections: list[ExtractedSection],
    units: list[HierarchyUnitNode],
    topics: list[HierarchyTopicNode],
    subtopics: list[HierarchySubtopicNode],
    doc_unit_id: UUID | None,
    doc_topic_id: UUID | None,
    doc_content_type: str,
    embedder: EmbeddingProvider,
) -> list[StructuredAnnotation]:
    """Match extracted sections against an in-memory unit/topic/subtopic hierarchy."""
    if not sections:
        return []

    unit_by_number = {u.unit_number: u for u in units if u.unit_number is not None}
    topic_by_id = {t.id: t for t in topics}

    resolved_topic_embeddings: dict[UUID, list[float]] = {}
    topics_needing_embed = [
        t
        for t in topics
        if t.title_embedding is None or len(t.title_embedding) != embedder.dimension
    ]
    if topics_needing_embed:
        titles_for_embed = [
            f"{t.title}. {t.description}" if t.description else t.title
            for t in topics_needing_embed
        ]
        title_vecs = embedder.embed_documents(titles_for_embed)
        for topic_obj, vec in zip(topics_needing_embed, title_vecs, strict=True):
            resolved_topic_embeddings[topic_obj.id] = vec

    for t in topics:
        if t.id not in resolved_topic_embeddings and t.title_embedding is not None:
            resolved_topic_embeddings[t.id] = list(t.title_embedding)

    section_queries = [f"{s.heading_path or s.title}. {s.text[:240]}" for s in sections]
    section_vecs = embedder.embed_documents(section_queries) if topics else [[] for _ in sections]

    annotations: list[StructuredAnnotation] = []
    for sec, sec_vec in zip(sections, section_vecs, strict=True):
        ped_type = detect_pedagogical_type(sec, doc_content_type)
        matched_unit_id = doc_unit_id
        matched_topic_id = doc_topic_id
        matched_subtopic_id: UUID | None = None
        confidence = 0.5
        method = "document_default"

        combined_header = f"{sec.heading_path} {sec.title} {sec.text[:200]}"
        unit_match = _UNIT_NUM_RE.search(combined_header)
        if unit_match:
            try:
                u_num = int(unit_match.group(1))
                if u_num in unit_by_number:
                    matched_unit_id = unit_by_number[u_num].id
                    confidence = 0.85
                    method = "unit_regex"
            except ValueError:
                pass

        lowered_sec = f"{sec.title}\n{sec.text[:400]}".lower()
        exact_topic_hit: HierarchyTopicNode | None = None
        for t in topics:
            if len(t.title) >= 4 and t.title.lower() in lowered_sec:
                exact_topic_hit = t
                break

        if exact_topic_hit is not None:
            matched_topic_id = exact_topic_hit.id
            if exact_topic_hit.unit_id:
                matched_unit_id = exact_topic_hit.unit_id
            confidence = 0.92
            method = "topic_title_match"
        elif topics and sec_vec:
            best_score = -1.0
            best_topic: HierarchyTopicNode | None = None
            for t in topics:
                t_emb = resolved_topic_embeddings.get(t.id)
                if t_emb is not None:
                    score = _cosine_sim(sec_vec, t_emb)
                    if score > best_score:
                        best_score = score
                        best_topic = t
            if best_topic is not None and best_score >= 0.58:
                matched_topic_id = best_topic.id
                if best_topic.unit_id and matched_unit_id is None:
                    matched_unit_id = best_topic.unit_id
                confidence = round(float(best_score), 3)
                method = "semantic_embedding"

        if matched_topic_id is not None:
            for st in subtopics:
                if st.topic_id == matched_topic_id and st.title.lower() in lowered_sec:
                    matched_subtopic_id = st.id
                    break
            if matched_unit_id is None and matched_topic_id in topic_by_id:
                matched_unit_id = topic_by_id[matched_topic_id].unit_id

        annotations.append(
            StructuredAnnotation(
                unit_id=matched_unit_id,
                topic_id=matched_topic_id,
                subtopic_id=matched_subtopic_id,
                pedagogical_type=ped_type,
                confidence=confidence,
                match_method=method,
            )
        )

    return annotations


async def structure_sections(
    db: AsyncSession,
    *,
    course_id: UUID,
    sections: list[ExtractedSection],
    doc_unit_id: UUID | None,
    doc_topic_id: UUID | None,
    doc_content_type: str,
    embedder: EmbeddingProvider,
) -> list[StructuredAnnotation]:
    """Identify unit, topic, subtopic, and pedagogical_type for each extracted section."""
    if not sections:
        return []

    units = list(await db.scalars(select(CourseUnit).where(CourseUnit.course_id == course_id)))
    topics = list(await db.scalars(select(Topic).where(Topic.course_id == course_id)))
    topic_ids = [t.id for t in topics]
    subtopics = (
        list(await db.scalars(select(Subtopic).where(Subtopic.topic_id.in_(topic_ids))))
        if topic_ids
        else []
    )

    topics_needing_embed = [
        t
        for t in topics
        if t.title_embedding is None or len(t.title_embedding) != embedder.dimension
    ]
    if topics_needing_embed:
        titles_for_embed = [
            f"{t.title}. {t.description}" if t.description else t.title
            for t in topics_needing_embed
        ]
        title_vecs = embedder.embed_documents(titles_for_embed)
        for topic_obj, vec in zip(topics_needing_embed, title_vecs, strict=True):
            topic_obj.title_embedding = vec
        await db.flush()

    return structure_sections_in_memory(
        sections=sections,
        units=[
            HierarchyUnitNode(id=u.id, unit_number=u.unit_number, title=u.title) for u in units
        ],
        topics=[
            HierarchyTopicNode(
                id=t.id,
                unit_id=t.unit_id,
                title=t.title,
                description=t.description,
                title_embedding=list(t.title_embedding) if t.title_embedding is not None else None,
            )
            for t in topics
        ],
        subtopics=[
            HierarchySubtopicNode(id=st.id, topic_id=st.topic_id, title=st.title)
            for st in subtopics
        ],
        doc_unit_id=doc_unit_id,
        doc_topic_id=doc_topic_id,
        doc_content_type=doc_content_type,
        embedder=embedder,
    )
