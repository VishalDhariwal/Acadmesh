from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

DocumentContentType = Literal[
    "syllabus",
    "professor_ppt",
    "lecture_notes",
    "pyq",
    "solved_examples",
    "reference_book",
    "assignment",
    "supplementary",
    "other",
]

VerificationStatus = Literal["pending_review", "approved", "rejected", "removed"]
PedagogicalType = Literal[
    "definition",
    "concept",
    "formula",
    "derivation",
    "algorithm",
    "numerical_example",
    "pyq",
    "outline",
    "general",
]


class ProcessingJobRead(BaseModel):
    id: UUID
    document_id: UUID
    document_version_id: UUID
    document_title: str | None = None
    course_id: UUID | None = None
    status: str
    attempt_count: int
    max_attempts: int
    error_stage: str | None
    error_message: str | None
    metrics_json: dict[str, Any]
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class DocumentAssetRead(BaseModel):
    id: UUID
    document_id: UUID
    asset_type: str
    page_number: int | None
    slide_number: int | None
    caption_text: str | None
    ocr_text: str | None
    width: int | None
    height: int | None
    created_at: datetime


class DocumentRead(BaseModel):
    id: UUID
    university_id: UUID
    course_id: UUID
    course_code: str | None = None
    course_title: str | None = None
    program_id: UUID | None = None
    program_name: str | None = None
    academic_year_id: UUID | None = None
    academic_year_label: str | None = None
    semester_id: UUID | None = None
    semester_label: str | None = None
    semester_number: int | None = None
    academic_session: str | None = None
    unit_id: UUID | None
    topic_id: UUID | None
    uploaded_by: UUID | None
    title: str
    original_filename: str
    mime_type: str
    file_extension: str
    file_size_bytes: int
    sha256_hash: str
    content_type: str
    instructor_name: str | None = None
    course_section: str | None = None
    attribution_author: str | None
    attribution_source: str | None
    license_type: str | None
    visibility: str
    verification_status: str
    storage_backend: str
    latest_job_status: str | None = None
    chunk_count: int = 0
    asset_count: int = 0
    created_at: datetime
    updated_at: datetime


class DocumentUploadResponse(BaseModel):
    duplicate: bool
    message: str
    document: DocumentRead
    job: ProcessingJobRead | None


class DocumentDetailRead(DocumentRead):
    latest_job: ProcessingJobRead | None = None
    assets: list[DocumentAssetRead] = []


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    unit_id: UUID | None = None
    topic_id: UUID | None = None
    content_type: DocumentContentType | None = None
    instructor_name: str | None = Field(default=None, max_length=255)
    course_section: str | None = Field(default=None, max_length=64)
    attribution_author: str | None = Field(default=None, max_length=255)
    attribution_source: str | None = Field(default=None, max_length=255)
    license_type: str | None = Field(default=None, max_length=64)
    verification_status: VerificationStatus | None = None


class DocumentChunkRead(BaseModel):
    id: UUID
    document_id: UUID
    course_id: UUID
    unit_id: UUID | None
    topic_id: UUID | None
    subtopic_id: UUID | None
    chunk_text: str
    token_count: int
    content_type: str
    pedagogical_type: str
    page_number: int | None
    slide_number: int | None
    lecture_number: int | None
    sequence_number: int
    source_metadata: dict[str, Any]
    created_at: datetime


class DocumentChunkUpdate(BaseModel):
    unit_id: UUID | None = None
    topic_id: UUID | None = None
    subtopic_id: UUID | None = None
    pedagogical_type: PedagogicalType | None = None
