from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

ContributorPermissionLevel = Literal["uploader", "editor", "maintainer"]
CourseVersionStatus = Literal["draft", "published", "archived"]
ReportResolutionAction = Literal["dismiss", "remove_document"]


class CourseContributorCreate(BaseModel):
    user_id: UUID | None = None
    email: EmailStr | None = None
    permission_level: ContributorPermissionLevel = "uploader"


class CourseContributorRead(BaseModel):
    id: UUID
    course_id: UUID
    user_id: UUID
    full_name: str
    email: EmailStr
    permission_level: str
    created_at: datetime


class CourseEnrollmentCreate(BaseModel):
    user_id: UUID | None = None
    email: EmailStr | None = None


class CourseEnrollmentRead(BaseModel):
    id: UUID
    course_id: UUID
    user_id: UUID
    full_name: str
    email: EmailStr
    status: str
    enrolled_at: datetime


class CourseVersionCreate(BaseModel):
    label: str = Field(min_length=1, max_length=64)
    changelog: str | None = None
    publish_now: bool = True


class CourseVersionRead(BaseModel):
    id: UUID
    course_id: UUID
    version_number: int
    label: str
    status: str
    changelog: str | None
    published_by: UUID | None
    published_at: datetime | None
    created_at: datetime


class VerificationQueueItemRead(BaseModel):
    document_id: UUID
    course_id: UUID
    course_code: str
    course_title: str
    title: str
    original_filename: str
    content_type: str
    attribution_author: str | None
    attribution_source: str | None
    license_type: str | None
    uploader_name: str | None
    uploader_email: str | None
    verification_status: str
    latest_job_status: str | None
    created_at: datetime


class DocumentReportCreate(BaseModel):
    reason: str = Field(min_length=3, max_length=128)
    details: str | None = Field(default=None, max_length=2000)


class DocumentReportRead(BaseModel):
    id: UUID
    document_id: UUID
    document_title: str
    course_id: UUID
    course_code: str
    reported_by: UUID | None
    reporter_email: str | None
    reason: str
    details: str | None
    status: str
    resolution_note: str | None
    created_at: datetime
    resolved_at: datetime | None


class DocumentReportResolveRequest(BaseModel):
    action: ReportResolutionAction
    resolution_note: str | None = Field(default=None, max_length=1000)
