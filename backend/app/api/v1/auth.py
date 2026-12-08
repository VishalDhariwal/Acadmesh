from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, get_client_ip, get_current_user
from app.core.database import get_db
from app.models.users import User
from app.schemas.auth import (
    AcademicOptionsRead,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    StudentProfileRead,
    StudentProfileUpdate,
    TokenPairResponse,
    UserRead,
)
from app.schemas.common import APIMessage
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", response_model=TokenPairResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> TokenPairResponse:
    """Register a new student account in the default university."""
    return await auth_service.register_student(
        db,
        payload,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post("/login", response_model=TokenPairResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> TokenPairResponse:
    """Authenticate with email and password to receive JWT and refresh tokens."""
    return await auth_service.authenticate_user(
        db,
        payload,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post("/refresh", response_model=TokenPairResponse)
async def refresh(
    payload: RefreshRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> TokenPairResponse:
    """Rotate refresh token and issue a fresh token pair."""
    return await auth_service.refresh_session(
        db,
        payload.refresh_token,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post("/logout", response_model=APIMessage)
async def logout(
    payload: LogoutRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    """Revoke refresh token(s) for the current user."""
    await auth_service.logout_session(
        db, user_id=current_user.id, raw_refresh_token=payload.refresh_token
    )
    return APIMessage(message="Logged out successfully")


@router.get("/academic-options", response_model=AcademicOptionsRead)
async def get_academic_options(db: AsyncSession = Depends(get_db)) -> AcademicOptionsRead:
    """Return university academic programs, years, and semesters for signup/profile setup."""
    return await auth_service.get_public_academic_options(db)


@router.get("/me", response_model=UserRead)
async def get_me(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    """Return the authenticated user's profile and roles."""
    user = await db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == current_user.id)
    )
    assert user is not None
    return auth_service.user_to_read(user)


@router.get("/profile", response_model=StudentProfileRead)
async def get_profile(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StudentProfileRead:
    """Return enriched academic profile & progression summary for the authenticated user."""
    return await auth_service.get_student_profile(db, user_id=current_user.id)


@router.patch("/profile", response_model=StudentProfileRead)
async def update_profile(
    payload: StudentProfileUpdate,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StudentProfileRead:
    """Update student academic profile (program, admission batch, year/semester, source)."""
    return await auth_service.update_student_profile(
        db,
        user_id=current_user.id,
        payload=payload,
        ip_address=get_client_ip(request),
    )
