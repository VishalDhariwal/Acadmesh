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
    branch_code: str | None = Field(default=None, max_length=64)
    branch_name: str | None = Field(default=None, max_length=255)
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
    branch_code: str | None = None
    branch_name: str | None = None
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
    max_chars: int = Field(default=10000, ge=500, le=50000)
    intent: str | None = Field(default=None, max_length=64)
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
    installed_packages_count: int = 0
    selected_courses_count: int = 0
    vector_backend: str = "numpy_float32"
    fts5_enabled: bool = True
    embedding_model: str
    embedding_dimension: int
    embedding_model_status: Literal["ready", "not_downloaded", "downloading", "failed"] = "ready"
    shared_bridge_configured: bool = False


class LocalStudentProfileRead(BaseModel):
    student_name: str | None = None
    student_email: str | None = None
    university_slug: str | None = None
    university_name: str | None = None
    program_code: str | None = None
    program_name: str | None = None
    degree_type: str | None = None
    branch_code: str | None = None
    branch_name: str | None = None
    admission_batch_year: int | None = None
    academic_year_label: str | None = None
    current_semester_number: int | None = None
    onboarding_completed: bool = False
    updated_at: datetime | None = None


class LocalStudentProfileUpdate(BaseModel):
    student_name: str | None = None
    student_email: str | None = None
    university_slug: str | None = None
    university_name: str | None = None
    program_code: str | None = None
    program_name: str | None = None
    degree_type: str | None = None
    branch_code: str | None = None
    branch_name: str | None = None
    admission_batch_year: int | None = Field(default=None, ge=1990, le=2100)
    academic_year_label: str | None = None
    current_semester_number: int | None = Field(default=None, ge=1, le=16)
    onboarding_completed: bool | None = None


class SelectedMCPCourse(BaseModel):
    course_id: UUID
    course_code: str
    course_title: str
    knowledge_source: Literal["shared", "local"] = "shared"
    selected_at: datetime


class InstalledSharedPackageRead(BaseModel):
    course_id: UUID
    package_id: str
    course_code: str
    course_title: str
    university_slug: str | None = None
    university_name: str | None = None
    program_code: str | None = None
    program_name: str | None = None
    branch_code: str | None = None
    branch_name: str | None = None
    academic_year_label: str | None = None
    semester_number: int | None = None
    semester_label: str | None = None
    academic_session: str | None = None
    version_label: str
    package_mode: Literal["processed", "full"] = "processed"
    vector_encoding: Literal["float32", "float16"] = "float32"
    embedding_model: str
    embedding_dimension: int
    package_checksum: str
    archive_path: str | None = None
    archive_size_bytes: int = 0
    documents_count: int = 0
    chunks_count: int = 0
    units_count: int = 0
    topics_count: int = 0
    selected_for_mcp: bool = True
    has_rollback_backup: bool = False
    backup_version_label: str | None = None
    installed_at: datetime


class PackageDownloadStatusRead(BaseModel):
    course_id: UUID
    course_code: str
    course_title: str
    status: Literal[
        "queued",
        "downloading",
        "verifying",
        "installing",
        "downloaded",
        "failed",
    ]
    bytes_downloaded: int = 0
    total_bytes: int = 0
    progress_pct: float = 0.0
    resumed_from_bytes: int = 0
    error_message: str | None = None
    updated_at: datetime


class AddToMCPRequest(BaseModel):
    course_id: UUID
    catalog_url: str | None = None
    force_redownload: bool = False


class DownloadAllSelectedRequest(BaseModel):
    course_ids: list[UUID] = Field(min_length=1)
    catalog_url: str | None = None
    force_redownload: bool = False


class AddToMCPResponse(BaseModel):
    course_id: UUID
    course_code: str
    course_title: str
    already_installed: bool = False
    resumed_from_bytes: int = 0
    bytes_downloaded: int = 0
    installed_package: InstalledSharedPackageRead
    selected_courses: list[SelectedMCPCourse] = Field(default_factory=list)


class DownloadAllSelectedResponse(BaseModel):
    total_requested: int
    succeeded_count: int
    failed_count: int
    items: list[AddToMCPResponse] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)
    selected_courses: list[SelectedMCPCourse] = Field(default_factory=list)


class LocalCatalogCourseStatusRead(BaseModel):
    course_id: UUID
    course_code: str
    course_title: str
    description: str | None = None
    university_slug: str
    university_name: str
    program_code: str
    program_name: str
    branch_code: str | None = None
    branch_name: str | None = None
    academic_year_label: str
    semester_number: int
    semester_label: str | None = None
    academic_session: str | None = None
    latest_version_label: str
    changelog: str | None = None
    package_mode: Literal["processed", "full"] = "processed"
    vector_encoding: Literal["float32", "float16"] = "float32"
    archive_size_bytes: int = 0
    documents_count: int = 0
    chunks_count: int = 0
    package_url: str
    package_status: Literal["available", "downloaded", "update_available", "downloading"] = (
        "available"
    )
    installed_version_label: str | None = None
    selected_for_mcp: bool = False
    personal_documents_count: int = 0
    personal_notes_count: int = 0


class PackageUpdateInfoRead(BaseModel):
    course_id: UUID
    course_code: str
    course_title: str
    installed_version_label: str
    latest_version_label: str
    installed_checksum: str
    latest_checksum: str
    archive_size_bytes: int = 0
    changelog: str | None = None
    has_rollback_backup: bool = False
    backup_version_label: str | None = None


class PackageUpdatesCheckResponse(BaseModel):
    checked_at: datetime
    updates_available_count: int
    updates: list[PackageUpdateInfoRead] = Field(default_factory=list)


class PackageUpgradeResponse(BaseModel):
    upgraded_count: int
    failed_count: int
    items: list[AddToMCPResponse] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)
