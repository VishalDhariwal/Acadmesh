from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.documents import DocumentContentType

PackageMode = Literal["processed", "full"]
VectorEncoding = Literal["float32", "float16"]


class PackageCourseOffering(BaseModel):
    program_code: str = Field(min_length=1, max_length=64)
    program_name: str = Field(min_length=2, max_length=255)
    branch_code: str | None = Field(default=None, max_length=64)
    branch_name: str | None = Field(default=None, max_length=255)
    academic_year_label: str = Field(min_length=2, max_length=64)
    semester_number: int = Field(ge=1, le=16)
    semester_label: str | None = Field(default=None, max_length=64)


class PackageAcademicClassification(BaseModel):
    university_slug: str = Field(min_length=2, max_length=120)
    university_name: str = Field(min_length=2, max_length=255)
    program_code: str = Field(min_length=1, max_length=64)
    program_name: str = Field(min_length=2, max_length=255)
    degree_type: str | None = Field(default=None, max_length=64)
    duration_years: int | None = Field(default=4, ge=1, le=10)
    branch_code: str | None = Field(default=None, max_length=64)
    branch_name: str | None = Field(default=None, max_length=255)
    academic_year_label: str = Field(min_length=2, max_length=64)
    semester_number: int = Field(ge=1, le=16)
    semester_label: str | None = Field(default=None, max_length=64)
    course_id: UUID | None = None
    course_code: str = Field(min_length=1, max_length=64)
    course_title: str = Field(min_length=2, max_length=255)
    course_description: str | None = Field(default=None, max_length=4000)
    academic_session: str | None = Field(default=None, max_length=64)
    course_section: str | None = Field(default=None, max_length=64)
    course_version_label: str = Field(default="v1.0", min_length=1, max_length=64)
    changelog: str | None = Field(default=None, max_length=2000)
    additional_offerings: list[PackageCourseOffering] = Field(default_factory=list)


class PackageEmbeddingProvenance(BaseModel):
    provider: str = Field(min_length=1, max_length=64)
    model_name: str = Field(min_length=1, max_length=255)
    model_version: str = Field(min_length=1, max_length=64)
    dimension: int = Field(ge=64, le=4096)
    distance_metric: str = Field(default="cosine", max_length=32)
    normalize_embeddings: bool = True
    vector_encoding: VectorEncoding = "float32"
    pipeline_version: str = Field(default="1.0.0", max_length=32)
    chunking_config: dict[str, Any] = Field(default_factory=dict)


class PackageUnitEntry(BaseModel):
    unit_key: str = Field(min_length=1, max_length=128)
    unit_number: int | None = Field(default=None, ge=0, le=100)
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    sequence_order: int = Field(default=1, ge=1)


class PackageSubtopicEntry(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    sequence_order: int = Field(default=1, ge=1)


class PackageTopicEntry(BaseModel):
    topic_key: str = Field(min_length=1, max_length=128)
    unit_key: str | None = Field(default=None, max_length=128)
    title: str = Field(min_length=1, max_length=255)
    slug: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    summary_text: str | None = Field(default=None, max_length=4000)
    difficulty_level: str | None = Field(default=None, max_length=32)
    estimated_minutes: int | None = Field(default=None, ge=1, le=2000)
    sequence_order: int = Field(default=1, ge=1)
    prerequisite_topic_keys: list[str] = Field(default_factory=list)
    subtopics: list[PackageSubtopicEntry] = Field(default_factory=list)


class PackageHierarchy(BaseModel):
    units: list[PackageUnitEntry] = Field(default_factory=list)
    topics: list[PackageTopicEntry] = Field(default_factory=list)


class PackageDocumentEntry(BaseModel):
    doc_key: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=255)
    original_filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=128)
    file_extension: str = Field(min_length=1, max_length=16)
    file_size_bytes: int = Field(ge=0)
    sha256_hash: str = Field(min_length=64, max_length=64)
    content_type: DocumentContentType
    instructor_name: str | None = Field(default=None, max_length=255)
    course_section: str | None = Field(default=None, max_length=64)
    attribution_author: str | None = Field(default=None, max_length=255)
    attribution_source: str | None = Field(default=None, max_length=255)
    license_type: str | None = Field(default=None, max_length=64)
    unit_key: str | None = Field(default=None, max_length=128)
    topic_key: str | None = Field(default=None, max_length=128)
    include_original: bool = False
    original_archive_path: str | None = Field(default=None, max_length=512)
    chunk_count: int = Field(ge=1)


class PackageAssetEntry(BaseModel):
    asset_key: str = Field(min_length=1, max_length=128)
    doc_key: str = Field(min_length=1, max_length=128)
    asset_type: str = Field(min_length=1, max_length=32)
    page_number: int | None = None
    slide_number: int | None = None
    caption_text: str | None = None
    ocr_text: str | None = None
    width: int | None = None
    height: int | None = None
    mime_type: str = Field(min_length=1, max_length=128)
    sha256_hash: str = Field(min_length=64, max_length=64)
    archive_path: str | None = Field(default=None, max_length=512)


class PackageChunkRecord(BaseModel):
    chunk_key: str = Field(min_length=1, max_length=128)
    doc_key: str = Field(min_length=1, max_length=128)
    chunk_text: str = Field(min_length=1)
    chunk_hash: str = Field(min_length=64, max_length=64)
    token_count: int = Field(ge=1)
    vector: list[float] = Field(default_factory=list)
    unit_key: str | None = None
    topic_key: str | None = None
    subtopic_title: str | None = None
    pedagogical_type: str = "general"
    page_number: int | None = None
    slide_number: int | None = None
    lecture_number: int | None = None
    sequence_number: int = Field(ge=1)
    source_metadata: dict[str, Any] = Field(default_factory=dict)


class CoursePackageManifest(BaseModel):
    schema_version: Literal["studyos.course_package.v1"] = "studyos.course_package.v1"
    package_id: str = Field(min_length=8, max_length=64)
    package_mode: PackageMode = "processed"
    created_at: datetime
    created_by_email: str | None = None
    created_by_name: str | None = None
    academic_classification: PackageAcademicClassification
    embedding_provenance: PackageEmbeddingProvenance
    hierarchy: PackageHierarchy = Field(default_factory=PackageHierarchy)
    documents: list[PackageDocumentEntry] = Field(min_length=1)
    assets: list[PackageAssetEntry] = Field(default_factory=list)
    chunks_file: str = "chunks.jsonl"
    vectors_file: str | None = None
    total_chunks: int = Field(ge=1)
    checksums: dict[str, str] = Field(default_factory=dict)
    package_checksum: str = Field(min_length=64, max_length=64)


class LocalDocumentInput(BaseModel):
    file_path: str
    content_type: DocumentContentType = "professor_ppt"
    title: str | None = None
    instructor_name: str | None = None
    course_section: str | None = None
    attribution_author: str | None = None
    attribution_source: str | None = None
    license_type: str | None = None
    unit_key: str | None = None
    topic_key: str | None = None


class PackageValidationIssue(BaseModel):
    code: str
    severity: Literal["error", "warning"] = "error"
    message: str
    details: dict[str, Any] | None = None


class PackageValidationResponse(BaseModel):
    valid: bool
    schema_version: str | None = None
    package_id: str | None = None
    package_mode: PackageMode | None = None
    course_code: str | None = None
    course_title: str | None = None
    university_slug: str | None = None
    program_code: str | None = None
    semester_number: int | None = None
    documents_count: int = 0
    chunks_count: int = 0
    embedding_provenance: PackageEmbeddingProvenance | None = None
    target_course_id: UUID | None = None
    course_exists: bool = False
    will_create_course: bool = False
    auto_publish_eligible: bool = False
    issues: list[PackageValidationIssue] = Field(default_factory=list)
    warnings: list[PackageValidationIssue] = Field(default_factory=list)


class PackageImportResponse(BaseModel):
    course_id: UUID
    course_code: str
    course_title: str
    course_version_id: UUID
    version_number: int
    version_label: str
    published: bool
    package_id: str
    package_mode: PackageMode
    documents_imported: int
    chunks_imported: int
    assets_imported: int
    units_upserted: int
    topics_upserted: int
    embeddings_recomputed: int
    embeddings_imported: int
    warnings: list[PackageValidationIssue] = Field(default_factory=list)


class PackageSelfCheckHit(BaseModel):
    rank: int
    chunk_key: str
    doc_key: str
    document_title: str
    unit_key: str | None = None
    topic_key: str | None = None
    pedagogical_type: str
    page_number: int | None = None
    slide_number: int | None = None
    vector_score: float
    lexical_score: float
    combined_score: float
    snippet: str


class PackageSelfCheckResponse(BaseModel):
    valid: bool
    package_id: str
    package_mode: PackageMode
    documents_count: int
    chunks_count: int
    avg_tokens_per_chunk: float
    embedding_dimension: int
    embedding_model: str
    norms_valid: bool
    hashes_valid: bool
    issues: list[PackageValidationIssue] = Field(default_factory=list)
    query: str | None = None
    hits: list[PackageSelfCheckHit] = Field(default_factory=list)


class CatalogSemesterEntry(BaseModel):
    number: int = Field(ge=1, le=16)
    label: str


class CatalogAcademicYearEntry(BaseModel):
    label: str
    progression_order: int = 1
    semesters: list[CatalogSemesterEntry] = Field(default_factory=list)


class CatalogBranchEntry(BaseModel):
    code: str
    name: str
    description: str | None = None


class CatalogProgramEntry(BaseModel):
    code: str
    name: str
    degree_type: str | None = None
    duration_years: int | None = None
    branches: list[CatalogBranchEntry] = Field(default_factory=list)
    academic_years: list[CatalogAcademicYearEntry] = Field(default_factory=list)


class CatalogUniversityEntry(BaseModel):
    slug: str
    name: str
    programs: list[CatalogProgramEntry] = Field(default_factory=list)


class CatalogCourseEntry(BaseModel):
    course_id: UUID
    course_code: str
    course_title: str
    description: str | None = None
    university_slug: str
    university_name: str
    program_code: str
    program_name: str
    degree_type: str | None = None
    duration_years: int | None = None
    branch_code: str | None = None
    branch_name: str | None = None
    academic_year_label: str
    semester_number: int = Field(ge=1, le=16)
    semester_label: str | None = None
    academic_session: str | None = None
    offerings: list[PackageCourseOffering] = Field(default_factory=list)
    latest_version_label: str
    version_number: int = 1
    package_id: str
    package_mode: PackageMode = "processed"
    vector_encoding: VectorEncoding = "float32"
    package_checksum: str
    archive_sha256: str
    archive_size_bytes: int = Field(ge=0)
    package_url: str
    documents_count: int = 0
    chunks_count: int = 0
    units_count: int = 0
    topics_count: int = 0
    embedding_model: str
    embedding_dimension: int
    changelog: str | None = None
    contributors: list[str] = Field(default_factory=list)
    updated_at: datetime


class StudyOSCatalog(BaseModel):
    schema_version: Literal["studyos.catalog.v1"] = "studyos.catalog.v1"
    catalog_id: str
    catalog_version: int = 1
    generated_at: datetime
    universities: list[CatalogUniversityEntry] = Field(default_factory=list)
    courses: list[CatalogCourseEntry] = Field(default_factory=list)
