from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

QueryIntent = Literal[
    "learn_concept",
    "learn_formula",
    "learn_derivation",
    "learn_algorithm",
    "solve_numerical",
    "find_example",
    "revise_topic",
    "find_prerequisites",
    "find_pyqs",
    "search_course_material",
]


KnowledgeSource = Literal["shared", "local", "both"]
SourceOrigin = Literal["shared_university_library", "personal_local_knowledge"]


class CourseRef(BaseModel):
    id: UUID
    code: str
    title: str


class UnitRef(BaseModel):
    id: UUID
    unit_number: int | None
    title: str


class TopicRef(BaseModel):
    id: UUID
    title: str


class CitationRead(BaseModel):
    chunk_id: UUID
    document_id: UUID
    document_title: str
    content_type: str
    attribution_author: str | None = None
    course: CourseRef
    unit: UnitRef | None = None
    topic: TopicRef | None = None
    page_number: int | None = None
    slide_number: int | None = None
    lecture_number: int | None = None
    heading_path: str | None = None
    asset_ids: list[str] = []
    knowledge_source: Literal["shared", "local"] = "shared"
    source_origin: SourceOrigin = "shared_university_library"
    contributor_name: str | None = None
    local_course_id: str | None = None


class RetrievalScoreBreakdown(BaseModel):
    vector_score: float | None = None
    vector_rank: int | None = None
    fts_score: float | None = None
    fts_rank: int | None = None
    rrf_score: float
    rerank_score: float | None = None
    final_score: float


class RetrievedChunkRead(BaseModel):
    chunk_id: UUID
    text: str
    pedagogical_type: str
    token_count: int
    knowledge_source: Literal["shared", "local"] = "shared"
    is_adjacent_expansion: bool = False
    citation: CitationRead
    scores: RetrievalScoreBreakdown


class TopicOutlineContext(BaseModel):
    topic_id: UUID
    title: str
    unit_title: str | None = None
    summary_text: str | None = None
    subtopics: list[str] = []
    prerequisites: list[TopicRef] = []


class RetrievalTimingRead(BaseModel):
    embed_ms: float
    vector_ms: float
    fts_ms: float
    rerank_ms: float
    total_ms: float
    cache_hit: bool


class RetrievalQueryRequest(BaseModel):
    course_id: UUID
    query: str = Field(min_length=2, max_length=500)
    intent: QueryIntent | None = None
    unit_id: UUID | None = None
    topic_id: UUID | None = None
    content_types: list[str] | None = None
    top_k: int = Field(default=6, ge=1, le=20)
    max_chars: int = Field(default=10000, ge=500, le=30000)
    rerank: bool | None = None
    include_adjacent: bool = True
    mode: Literal["hybrid", "vector_only", "fts_only"] = "hybrid"
    source: KnowledgeSource = "shared"
    local_gateway_url: str | None = Field(default=None, max_length=512)
    local_course_code: str | None = Field(default=None, max_length=64)


class RetrievalQueryResponse(BaseModel):
    course_id: UUID
    query: str
    detected_intent: str
    intent_confidence: float
    mode: str
    source: KnowledgeSource = "shared"
    sources_searched: list[Literal["shared", "local"]] = Field(default_factory=lambda: ["shared"])
    reranked: bool
    truncated_by_budget: bool
    total_returned: int
    topic_context: TopicOutlineContext | None = None
    results: list[RetrievedChunkRead]
    timing: RetrievalTimingRead
