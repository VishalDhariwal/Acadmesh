from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

AccessPolicy = Literal["university_open", "enrollment_required", "invite_only"]
PrerequisiteStrength = Literal["required", "recommended"]
DifficultyLevel = Literal["beginner", "intermediate", "advanced"]


class UniversityRead(BaseModel):
    id: UUID
    name: str
    slug: str
    email_domains: list[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime


class UniversityUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    email_domains: list[str] | None = None


class AcademicProgramCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    code: str = Field(min_length=2, max_length=64)
    degree_type: str | None = Field(default=None, max_length=64)
    duration_years: int | None = Field(default=None, ge=1, le=10)


class AcademicProgramUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    code: str | None = Field(default=None, min_length=2, max_length=64)
    degree_type: str | None = Field(default=None, max_length=64)
    duration_years: int | None = Field(default=None, ge=1, le=10)


class AcademicProgramRead(BaseModel):
    id: UUID
    university_id: UUID
    name: str
    code: str
    degree_type: str | None
    duration_years: int | None
    created_at: datetime


class AcademicBranchCreate(BaseModel):
    program_id: UUID
    name: str = Field(min_length=2, max_length=255)
    code: str = Field(min_length=1, max_length=64)
    description: str | None = None


class AcademicBranchUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    code: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = None


class AcademicBranchRead(BaseModel):
    id: UUID
    program_id: UUID
    name: str
    code: str
    description: str | None
    created_at: datetime


class AcademicYearCreate(BaseModel):
    label: str = Field(min_length=2, max_length=64)
    start_date: date | None = None
    end_date: date | None = None
    is_current: bool = False
    progression_order: int | None = Field(default=None, ge=1, le=20)


class AcademicYearUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=2, max_length=64)
    start_date: date | None = None
    end_date: date | None = None
    is_current: bool | None = None
    progression_order: int | None = Field(default=None, ge=1, le=20)


class AcademicYearRead(BaseModel):
    id: UUID
    university_id: UUID
    label: str
    start_date: date | None
    end_date: date | None
    is_current: bool
    progression_order: int | None = None
    created_at: datetime


class SemesterCreate(BaseModel):
    program_id: UUID
    academic_year_id: UUID
    number: int = Field(ge=1, le=16)
    label: str = Field(min_length=2, max_length=64)


class SemesterUpdate(BaseModel):
    number: int | None = Field(default=None, ge=1, le=16)
    label: str | None = Field(default=None, min_length=2, max_length=64)


class SemesterRead(BaseModel):
    id: UUID
    program_id: UUID
    academic_year_id: UUID
    number: int
    label: str
    created_at: datetime


class SubtopicCreate(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    description: str | None = None
    sequence_order: int | None = Field(default=None, ge=1)


class SubtopicUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    description: str | None = None
    sequence_order: int | None = Field(default=None, ge=1)


class SubtopicRead(BaseModel):
    id: UUID
    topic_id: UUID
    title: str
    description: str | None
    sequence_order: int
    created_at: datetime


class TopicPrerequisiteItem(BaseModel):
    prerequisite_topic_id: UUID
    strength: PrerequisiteStrength = "required"


class TopicPrerequisitesUpdate(BaseModel):
    prerequisites: list[TopicPrerequisiteItem]


class TopicPrerequisiteRead(BaseModel):
    prerequisite_topic_id: UUID
    title: str
    unit_id: UUID | None
    strength: PrerequisiteStrength


class TopicCreate(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    description: str | None = None
    summary_text: str | None = None
    difficulty_level: DifficultyLevel | None = None
    estimated_minutes: int | None = Field(default=None, ge=5, le=600)
    sequence_order: int | None = Field(default=None, ge=1)


class TopicUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    unit_id: UUID | None = None
    description: str | None = None
    summary_text: str | None = None
    difficulty_level: DifficultyLevel | None = None
    estimated_minutes: int | None = Field(default=None, ge=5, le=600)
    sequence_order: int | None = Field(default=None, ge=1)


class TopicRead(BaseModel):
    id: UUID
    course_id: UUID
    unit_id: UUID | None
    title: str
    slug: str
    description: str | None
    summary_text: str | None
    difficulty_level: str | None
    estimated_minutes: int | None
    sequence_order: int
    subtopics: list[SubtopicRead] = []
    prerequisites: list[TopicPrerequisiteRead] = []
    created_at: datetime
    updated_at: datetime


class CourseUnitCreate(BaseModel):
    unit_number: int | None = Field(default=None, ge=1, le=50)
    title: str = Field(min_length=2, max_length=255)
    description: str | None = None
    sequence_order: int | None = Field(default=None, ge=1)


class CourseUnitUpdate(BaseModel):
    unit_number: int | None = Field(default=None, ge=1, le=50)
    title: str | None = Field(default=None, min_length=2, max_length=255)
    description: str | None = None
    sequence_order: int | None = Field(default=None, ge=1)


class CourseUnitRead(BaseModel):
    id: UUID
    course_id: UUID
    unit_number: int | None
    title: str
    description: str | None
    sequence_order: int
    topics: list[TopicRead] = []
    created_at: datetime
    updated_at: datetime


class ReorderRequest(BaseModel):
    ordered_ids: list[UUID] = Field(min_length=1)


class CourseCreate(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=2, max_length=255)
    description: str | None = None
    program_id: UUID | None = None
    branch_id: UUID | None = None
    semester_id: UUID | None = None
    academic_session: str | None = Field(default=None, max_length=64)
    section: str | None = Field(default=None, max_length=64)
    access_policy: AccessPolicy = "university_open"
    is_published: bool = False


class CourseUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=2, max_length=64)
    title: str | None = Field(default=None, min_length=2, max_length=255)
    description: str | None = None
    program_id: UUID | None = None
    branch_id: UUID | None = None
    semester_id: UUID | None = None
    academic_session: str | None = Field(default=None, max_length=64)
    section: str | None = Field(default=None, max_length=64)
    access_policy: AccessPolicy | None = None
    is_published: bool | None = None


class CourseRead(BaseModel):
    id: UUID
    university_id: UUID
    program_id: UUID | None
    branch_id: UUID | None = None
    semester_id: UUID | None
    program_name: str | None = None
    branch_name: str | None = None
    branch_code: str | None = None
    semester_label: str | None = None
    semester_number: int | None = None
    academic_year_id: UUID | None = None
    academic_year_label: str | None = None
    code: str
    title: str
    slug: str
    description: str | None
    academic_session: str | None = None
    section: str | None = None
    approval_status: str = "approved"
    is_local_personal: bool = False
    access_policy: str
    is_published: bool
    active_version_id: UUID | None
    unit_count: int = 0
    topic_count: int = 0
    document_count: int = 0
    is_enrolled: bool = False
    created_at: datetime
    updated_at: datetime


class CourseDetailRead(CourseRead):
    university_name: str | None = None
    embedding_model_name: str | None = None
    embedding_dimension: int | None = None
    mcp_available: bool = True
    units: list[CourseUnitRead] = []


class CourseRequestCreate(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=2, max_length=255)
    description: str | None = None
    program_id: UUID
    branch_id: UUID | None = None
    semester_id: UUID
    academic_session: str | None = Field(default=None, max_length=64)
    section: str | None = Field(default=None, max_length=64)


class CourseRequestReview(BaseModel):
    action: Literal["approve", "reject"]


class CourseProcessingSummary(BaseModel):
    course_id: UUID
    code: str
    title: str
    is_published: bool
    unit_count: int
    topic_count: int
    document_count: int
    chunk_count: int


class RecentUploadItem(BaseModel):
    document_id: UUID
    title: str
    course_title: str
    content_type: str
    verification_status: str
    created_at: datetime


class FailedJobItem(BaseModel):
    job_id: UUID
    document_id: UUID
    document_title: str
    error_stage: str | None
    error_message: str | None
    created_at: datetime


class DashboardSummaryRead(BaseModel):
    total_courses: int
    published_courses: int
    total_units: int
    total_topics: int
    total_indexed_documents: int
    total_processed_chunks: int
    active_students: int
    failed_jobs_count: int
    recent_uploads: list[RecentUploadItem]
    failed_jobs: list[FailedJobItem]
    course_statuses: list[CourseProcessingSummary]
