from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

KnowledgeSource = Literal["shared", "local", "both"]


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=255)
    student_roll_no: str | None = Field(default=None, max_length=64)
    program_id: UUID | None = None
    branch_id: UUID | None = None
    admission_batch_year: int | None = Field(default=None, ge=1990, le=2100)
    current_academic_year_id: UUID | None = None
    current_year_of_study: int | None = Field(default=None, ge=1, le=10)
    current_semester_number: int | None = Field(default=None, ge=1, le=16)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=16)


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class UserRead(BaseModel):
    id: UUID
    university_id: UUID
    email: EmailStr
    full_name: str
    student_roll_no: str | None
    program_id: UUID | None = None
    branch_id: UUID | None = None
    admission_batch_year: int | None = None
    current_academic_year_id: UUID | None = None
    current_year_of_study: int | None = None
    current_semester_number: int | None = None
    preferred_knowledge_source: KnowledgeSource = "shared"
    is_active: bool
    is_verified: bool
    roles: list[str]
    last_login_at: datetime | None
    created_at: datetime


class StudentProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=255)
    student_roll_no: str | None = Field(default=None, max_length=64)
    program_id: UUID | None = None
    branch_id: UUID | None = None
    admission_batch_year: int | None = Field(default=None, ge=1990, le=2100)
    current_academic_year_id: UUID | None = None
    current_year_of_study: int | None = Field(default=None, ge=1, le=10)
    current_semester_number: int | None = Field(default=None, ge=1, le=16)
    preferred_knowledge_source: KnowledgeSource | None = None
    recompute_progression: bool = False


class StudentProfileRead(BaseModel):
    user: UserRead
    university_name: str
    university_slug: str
    program_name: str | None = None
    program_code: str | None = None
    branch_name: str | None = None
    branch_code: str | None = None
    academic_year_label: str | None = None
    computed_year_of_study: int | None = None
    computed_semester_number: int | None = None
    year_of_study_label: str | None = None
    is_progression_overridden: bool = False


class AcademicOptionUniversity(BaseModel):
    id: UUID
    name: str
    slug: str
    email_domains: list[str]


class AcademicOptionProgram(BaseModel):
    id: UUID
    code: str
    name: str
    degree_type: str | None
    duration_years: int | None


class AcademicOptionBranch(BaseModel):
    id: UUID
    program_id: UUID
    code: str
    name: str
    description: str | None = None


class AcademicOptionYear(BaseModel):
    id: UUID
    label: str
    is_current: bool


class AcademicOptionSemester(BaseModel):
    id: UUID
    program_id: UUID
    academic_year_id: UUID
    number: int
    label: str


class AcademicOptionsRead(BaseModel):
    university: AcademicOptionUniversity
    programs: list[AcademicOptionProgram]
    branches: list[AcademicOptionBranch] = []
    academic_years: list[AcademicOptionYear]
    semesters: list[AcademicOptionSemester]


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserRead


class UpdateUserRolesRequest(BaseModel):
    roles: list[str] = Field(min_length=1)


class UpdateUserStatusRequest(BaseModel):
    is_active: bool


class StudentSummaryRead(BaseModel):
    id: UUID
    email: EmailStr
    full_name: str
    student_roll_no: str | None
    roles: list[str]
    is_active: bool
    enrolled_courses_count: int
    last_login_at: datetime | None
    created_at: datetime
