from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.documents import DocumentContentType
from app.schemas.retrieval import RetrievedChunkRead


class LocalCourseCreate(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=2, max_length=255)
    university_name: str | None = Field(default=None, max_length=255)
    program_name: str | None = Field(default=None, max_length=255)
    academic_year_label: str | None = Field(default=None, max_length=64)
    semester_number: int | None = Field(default=None, ge=1, le=16)
    semester_label: str | None = Field(default=None, max_length=64)
    academic_session: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=2000)


class LocalCourseRead(BaseModel):
    id: UUID
    code: str
    title: str
    university_name: str | None = None
    program_name: str | None = None
    academic_year_label: str | None = None
    semester_number: int | None = None
    semester_label: str | None = None
    academic_session: str | None = None
    description: str | None = None
    document_count: int = 0
    note_count: int = 0
    chunk_count: int = 0
    knowledge_source: Literal["local"] = "local"
    created_at: datetime


class LocalDocumentRead(BaseModel):
    id: UUID
    course_id: UUID
    course_code: str
    title: str
    original_filename: str
    content_type: DocumentContentType
    chunk_count: int
    file_size_bytes: int
    sha256_hash: str
    knowledge_source: Literal["local"] = "local"
    created_at: datetime


class LocalNoteCreate(BaseModel):
    course_id: UUID | None = None
    course_code: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    content_md: str = Field(min_length=1, max_length=50000)
    unit_title: str | None = Field(default=None, max_length=255)
    topic_title: str | None = Field(default=None, max_length=255)


class LocalNoteRead(BaseModel):
    id: UUID
    course_id: UUID
    course_code: str
    title: str
    content_md: str
    unit_title: str | None = None
    topic_title: str | None = None
    chunk_count: int
    knowledge_source: Literal["local"] = "local"
    created_at: datetime


class LocalQueryRequest(BaseModel):
    course_id: UUID | None = None
    course_code: str | None = Field(default=None, max_length=64)
    query: str = Field(min_length=2, max_length=500)
    top_k: int = Field(default=6, ge=1, le=20)
    content_types: list[str] | None = None
    source: Literal["local", "shared", "both"] = "local"


class LocalQueryResponse(BaseModel):
    course_id: UUID | None = None
    course_code: str | None = None
    query: str
    source: Literal["local", "shared", "both"] = "local"
    sources_searched: list[Literal["shared", "local"]] = Field(default_factory=lambda: ["local"])
    total_returned: int
    results: list[RetrievedChunkRead]


class LocalHealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    mode: Literal["mode_b_local"] = "mode_b_local"
    kb_dir: str
    courses_count: int
    documents_count: int
    notes_count: int
    chunks_count: int
    embedding_model: str
    embedding_dimension: int
    shared_bridge_configured: bool = False
