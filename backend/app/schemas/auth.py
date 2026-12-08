from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=255)
    student_roll_no: str | None = Field(default=None, max_length=64)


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
    is_active: bool
    is_verified: bool
    roles: list[str]
    last_login_at: datetime | None
    created_at: datetime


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
