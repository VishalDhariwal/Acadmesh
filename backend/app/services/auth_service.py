from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    generate_opaque_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.academic import (
    AcademicBranch,
    AcademicProgram,
    AcademicYear,
    Semester,
    University,
)
from app.models.users import CourseEnrollment, RefreshToken, User, UserRole
from app.schemas.auth import (
    AcademicOptionBranch,
    AcademicOptionProgram,
    AcademicOptionSemester,
    AcademicOptionsRead,
    AcademicOptionUniversity,
    AcademicOptionYear,
    LoginRequest,
    RegisterRequest,
    StudentProfileRead,
    StudentProfileUpdate,
    StudentSummaryRead,
    TokenPairResponse,
    UserRead,
)
from app.services.academic_progression import compute_student_progression
from app.services.audit_service import record_audit_log

VALID_ROLES = {"super_admin", "admin", "contributor", "student"}


async def ensure_default_university(db: AsyncSession) -> University:
    """Return the active default university, creating it on first boot if absent."""
    settings = get_settings()
    uni = await db.scalar(
        select(University).where(University.slug == settings.default_university_slug)
    )
    if uni is not None:
        return uni

    uni = await db.scalar(select(University).order_by(University.created_at.asc()))
    if uni is not None:
        return uni

    uni = University(
        name=settings.default_university_name,
        slug=settings.default_university_slug,
        email_domains=settings.allowed_email_domains,
        settings={},
        is_active=True,
    )
    db.add(uni)
    await db.commit()
    await db.refresh(uni)
    return uni


def user_to_read(user: User) -> UserRead:
    roles = sorted(r.role for r in user.roles)
    return UserRead(
        id=user.id,
        university_id=user.university_id,
        email=user.email,
        full_name=user.full_name,
        student_roll_no=user.student_roll_no,
        program_id=user.program_id,
        branch_id=user.branch_id,
        admission_batch_year=user.admission_batch_year,
        current_academic_year_id=user.current_academic_year_id,
        current_year_of_study=user.current_year_of_study,
        current_semester_number=user.current_semester_number,
        preferred_knowledge_source=user.preferred_knowledge_source,  # type: ignore[arg-type]
        is_active=user.is_active,
        is_verified=user.is_verified,
        roles=roles,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


async def _issue_token_pair(
    db: AsyncSession,
    user: User,
    *,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> TokenPairResponse:
    settings = get_settings()
    roles = sorted(r.role for r in user.roles)
    access_token, expires_in = create_access_token(
        user_id=user.id,
        university_id=user.university_id,
        roles=roles,
    )
    raw_refresh = generate_opaque_token(prefix="rt_")
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw_refresh),
        expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_expire_days),
        user_agent=user_agent,
        ip_address=ip_address,
    )
    db.add(refresh_row)
    await db.commit()
    return TokenPairResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=expires_in,
        user=user_to_read(user),
    )


async def _validate_academic_profile_refs(
    db: AsyncSession,
    *,
    university_id: UUID,
    program_id: UUID | None,
    branch_id: UUID | None = None,
    academic_year_id: UUID | None,
) -> tuple[AcademicProgram | None, AcademicYear | None, AcademicBranch | None]:
    program: AcademicProgram | None = None
    if program_id is not None:
        program = await db.get(AcademicProgram, program_id)
        if program is None or program.university_id != university_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "PROGRAM_NOT_FOUND",
                    "message": "Academic program not found in this university",
                },
            )
    branch: AcademicBranch | None = None
    if branch_id is not None:
        branch = await db.get(AcademicBranch, branch_id)
        if branch is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "BRANCH_NOT_FOUND",
                    "message": "Academic branch not found",
                },
            )
        if program_id is not None and branch.program_id != program_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "BRANCH_PROGRAM_MISMATCH",
                    "message": "Selected branch does not belong to the specified program",
                },
            )
    acad_year: AcademicYear | None = None
    if academic_year_id is not None:
        acad_year = await db.get(AcademicYear, academic_year_id)
        if acad_year is None or acad_year.university_id != university_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "ACADEMIC_YEAR_NOT_FOUND",
                    "message": "Academic year not found in this university",
                },
            )
    elif university_id is not None:
        acad_year = await db.scalar(
            select(AcademicYear)
            .where(AcademicYear.university_id == university_id, AcademicYear.is_current.is_(True))
            .order_by(AcademicYear.created_at.desc())
            .limit(1)
        )
    return program, acad_year, branch


async def get_public_academic_options(db: AsyncSession) -> AcademicOptionsRead:
    """Return university academic programs, years, and semesters for signup/profile UI."""
    uni = await ensure_default_university(db)
    programs = list(
        await db.scalars(
            select(AcademicProgram)
            .where(AcademicProgram.university_id == uni.id)
            .order_by(AcademicProgram.name.asc())
        )
    )
    branches = list(
        await db.scalars(
            select(AcademicBranch)
            .join(AcademicProgram, AcademicBranch.program_id == AcademicProgram.id)
            .where(AcademicProgram.university_id == uni.id)
            .order_by(AcademicBranch.name.asc())
        )
    )
    years = list(
        await db.scalars(
            select(AcademicYear)
            .where(AcademicYear.university_id == uni.id)
            .order_by(AcademicYear.label.desc())
        )
    )
    semesters = list(
        await db.scalars(
            select(Semester)
            .join(AcademicProgram, Semester.program_id == AcademicProgram.id)
            .where(AcademicProgram.university_id == uni.id)
            .order_by(Semester.number.asc())
        )
    )
    return AcademicOptionsRead(
        university=AcademicOptionUniversity(
            id=uni.id,
            name=uni.name,
            slug=uni.slug,
            email_domains=list(uni.email_domains or []),
        ),
        programs=[
            AcademicOptionProgram(
                id=p.id,
                code=p.code,
                name=p.name,
                degree_type=p.degree_type,
                duration_years=p.duration_years,
            )
            for p in programs
        ],
        branches=[
            AcademicOptionBranch(
                id=b.id,
                program_id=b.program_id,
                code=b.code,
                name=b.name,
                description=b.description,
            )
            for b in branches
        ],
        academic_years=[
            AcademicOptionYear(id=y.id, label=y.label, is_current=y.is_current) for y in years
        ],
        semesters=[
            AcademicOptionSemester(
                id=s.id,
                program_id=s.program_id,
                academic_year_id=s.academic_year_id,
                number=s.number,
                label=s.label,
            )
            for s in semesters
        ],
    )


async def build_student_profile_read(db: AsyncSession, user: User) -> StudentProfileRead:
    uni = await db.get(University, user.university_id)
    assert uni is not None
    prog = await db.get(AcademicProgram, user.program_id) if user.program_id else None
    branch = await db.get(AcademicBranch, user.branch_id) if user.branch_id else None
    acad_year = (
        await db.get(AcademicYear, user.current_academic_year_id)
        if user.current_academic_year_id
        else None
    )
    if acad_year is None:
        acad_year = await db.scalar(
            select(AcademicYear)
            .where(AcademicYear.university_id == uni.id, AcademicYear.is_current.is_(True))
            .order_by(AcademicYear.created_at.desc())
            .limit(1)
        )
    prog_res = compute_student_progression(
        admission_batch_year=user.admission_batch_year,
        academic_year_start_date=acad_year.start_date if acad_year else None,
        academic_year_label=acad_year.label if acad_year else None,
        duration_years=prog.duration_years if prog else None,
        university_settings=uni.settings,
        manual_year_of_study=user.current_year_of_study,
        manual_semester_number=user.current_semester_number,
    )
    return StudentProfileRead(
        user=user_to_read(user),
        university_name=uni.name,
        university_slug=uni.slug,
        program_name=prog.name if prog else None,
        program_code=prog.code if prog else None,
        branch_name=branch.name if branch else None,
        branch_code=branch.code if branch else None,
        academic_year_label=acad_year.label if acad_year else None,
        computed_year_of_study=prog_res.computed_year_of_study,
        computed_semester_number=prog_res.computed_semester_number,
        year_of_study_label=prog_res.year_label,
        is_progression_overridden=prog_res.is_overridden,
    )


async def get_student_profile(db: AsyncSession, *, user_id: UUID) -> StudentProfileRead:
    user = await db.scalar(select(User).options(selectinload(User.roles)).where(User.id == user_id))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": "User not found"},
        )
    return await build_student_profile_read(db, user)


async def update_student_profile(
    db: AsyncSession,
    *,
    user_id: UUID,
    payload: StudentProfileUpdate,
    ip_address: str | None = None,
) -> StudentProfileRead:
    user = await db.scalar(select(User).options(selectinload(User.roles)).where(User.id == user_id))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": "User not found"},
        )

    uni = await db.get(University, user.university_id)
    assert uni is not None

    next_prog_id = (
        payload.program_id if "program_id" in payload.model_fields_set else user.program_id
    )
    next_branch_id = (
        payload.branch_id if "branch_id" in payload.model_fields_set else user.branch_id
    )
    next_year_id = (
        payload.current_academic_year_id
        if "current_academic_year_id" in payload.model_fields_set
        else user.current_academic_year_id
    )
    prog, acad_year, _ = await _validate_academic_profile_refs(
        db,
        university_id=user.university_id,
        program_id=next_prog_id,
        branch_id=next_branch_id,
        academic_year_id=next_year_id,
    )

    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()
    if "student_roll_no" in payload.model_fields_set:
        user.student_roll_no = payload.student_roll_no.strip() if payload.student_roll_no else None
    if "program_id" in payload.model_fields_set:
        user.program_id = payload.program_id
    if "branch_id" in payload.model_fields_set:
        user.branch_id = payload.branch_id
    if "admission_batch_year" in payload.model_fields_set:
        user.admission_batch_year = payload.admission_batch_year
    if "current_academic_year_id" in payload.model_fields_set:
        user.current_academic_year_id = payload.current_academic_year_id
    elif user.current_academic_year_id is None and acad_year is not None:
        user.current_academic_year_id = acad_year.id

    if "preferred_knowledge_source" in payload.model_fields_set and (
        payload.preferred_knowledge_source is not None
    ):
        user.preferred_knowledge_source = payload.preferred_knowledge_source

    manual_year = (
        payload.current_year_of_study
        if "current_year_of_study" in payload.model_fields_set
        else user.current_year_of_study
    )
    manual_sem = (
        payload.current_semester_number
        if "current_semester_number" in payload.model_fields_set
        else user.current_semester_number
    )
    if payload.recompute_progression:
        if "current_year_of_study" not in payload.model_fields_set:
            manual_year = None
        if "current_semester_number" not in payload.model_fields_set:
            manual_sem = None

    prog_res = compute_student_progression(
        admission_batch_year=user.admission_batch_year,
        academic_year_start_date=acad_year.start_date if acad_year else None,
        academic_year_label=acad_year.label if acad_year else None,
        duration_years=prog.duration_years if prog else None,
        university_settings=uni.settings,
        manual_year_of_study=manual_year,
        manual_semester_number=manual_sem,
    )
    user.current_year_of_study = prog_res.effective_year_of_study
    user.current_semester_number = prog_res.effective_semester_number

    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="user.profile_updated",
        resource_type="user",
        resource_id=str(user.id),
        metadata={
            "program_id": str(user.program_id) if user.program_id else None,
            "admission_batch_year": user.admission_batch_year,
            "current_year_of_study": user.current_year_of_study,
            "current_semester_number": user.current_semester_number,
            "preferred_knowledge_source": user.preferred_knowledge_source,
        },
        ip_address=ip_address,
    )
    await db.commit()
    reloaded = await db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == user.id)
    )
    assert reloaded is not None
    return await build_student_profile_read(db, reloaded)


async def register_student(
    db: AsyncSession,
    payload: RegisterRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> TokenPairResponse:
    """Register a student account under the active university."""
    uni = await ensure_default_university(db)
    normalized_email = payload.email.strip().lower()

    allowed_domains = [d.lower() for d in (uni.email_domains or []) if d]
    if allowed_domains:
        domain = normalized_email.split("@")[-1]
        if domain not in allowed_domains:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "EMAIL_DOMAIN_NOT_ALLOWED",
                    "message": (
                        f"Email domain '{domain}' is not allowed. "
                        f"Use one of: {', '.join(allowed_domains)}"
                    ),
                },
            )

    existing = await db.scalar(
        select(User).where(
            User.university_id == uni.id,
            func.lower(User.email) == normalized_email,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "EMAIL_ALREADY_REGISTERED", "message": "Email already registered"},
        )

    prog, acad_year, _ = await _validate_academic_profile_refs(
        db,
        university_id=uni.id,
        program_id=payload.program_id,
        branch_id=payload.branch_id,
        academic_year_id=payload.current_academic_year_id,
    )
    prog_res = compute_student_progression(
        admission_batch_year=payload.admission_batch_year,
        academic_year_start_date=acad_year.start_date if acad_year else None,
        academic_year_label=acad_year.label if acad_year else None,
        duration_years=prog.duration_years if prog else None,
        university_settings=uni.settings,
        manual_year_of_study=payload.current_year_of_study,
        manual_semester_number=payload.current_semester_number,
    )
    effective_acad_year_id = payload.current_academic_year_id or (
        acad_year.id if acad_year and payload.admission_batch_year is not None else None
    )

    user = User(
        university_id=uni.id,
        program_id=payload.program_id,
        branch_id=payload.branch_id,
        admission_batch_year=payload.admission_batch_year,
        current_academic_year_id=effective_acad_year_id,
        current_year_of_study=prog_res.effective_year_of_study,
        current_semester_number=prog_res.effective_semester_number,
        preferred_knowledge_source="shared",
        email=normalized_email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        student_roll_no=payload.student_roll_no.strip() if payload.student_roll_no else None,
        is_active=True,
        is_verified=True,
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    await db.flush()

    db.add(UserRole(user_id=user.id, role="student"))
    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="user.registered",
        resource_type="user",
        resource_id=str(user.id),
        metadata={"email": normalized_email},
        ip_address=ip_address,
    )
    await db.flush()

    loaded_user = await db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == user.id)
    )
    assert loaded_user is not None
    return await _issue_token_pair(db, loaded_user, user_agent=user_agent, ip_address=ip_address)


async def authenticate_user(
    db: AsyncSession,
    payload: LoginRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> TokenPairResponse:
    """Verify credentials and issue JWT + refresh token pair."""
    uni = await ensure_default_university(db)
    normalized_email = payload.email.strip().lower()
    user = await db.scalar(
        select(User)
        .options(selectinload(User.roles))
        .where(User.university_id == uni.id, func.lower(User.email) == normalized_email)
    )
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_CREDENTIALS", "message": "Invalid email or password"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ACCOUNT_SUSPENDED", "message": "Account is suspended"},
        )

    user.last_login_at = datetime.now(UTC)
    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="user.login",
        resource_type="user",
        resource_id=str(user.id),
        ip_address=ip_address,
    )
    return await _issue_token_pair(db, user, user_agent=user_agent, ip_address=ip_address)


async def refresh_session(
    db: AsyncSession,
    raw_refresh_token: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> TokenPairResponse:
    """Rotate a refresh token; revokes entire token family if reuse is detected."""
    token_digest = hash_token(raw_refresh_token)
    rt = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_digest))
    now = datetime.now(UTC)

    if rt is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_REFRESH_TOKEN", "message": "Refresh token not found"},
        )

    if rt.revoked_at is not None:
        # Refresh token reuse detected -> revoke all active tokens for this user.
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == rt.user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        await record_audit_log(
            db,
            actor_user_id=rt.user_id,
            action="auth.refresh_reuse_detected",
            resource_type="user",
            resource_id=str(rt.user_id),
            ip_address=ip_address,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "TOKEN_REUSE_DETECTED",
                "message": "Refresh token already used; session revoked",
            },
        )

    if rt.expires_at <= now:
        rt.revoked_at = now
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "REFRESH_TOKEN_EXPIRED", "message": "Refresh token expired"},
        )

    user = await db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == rt.user_id)
    )
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "ACCOUNT_INACTIVE", "message": "User account unavailable"},
        )

    rt.revoked_at = now
    return await _issue_token_pair(db, user, user_agent=user_agent, ip_address=ip_address)


async def logout_session(
    db: AsyncSession,
    *,
    user_id: UUID,
    raw_refresh_token: str | None,
) -> None:
    """Revoke provided refresh token (or all user refresh tokens if omitted)."""
    now = datetime.now(UTC)
    if raw_refresh_token:
        await db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.token_hash == hash_token(raw_refresh_token),
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
    else:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    await db.commit()


async def create_or_promote_admin(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    full_name: str,
    roles: tuple[str, ...] = ("super_admin", "admin"),
) -> User:
    """Idempotently create or update an administrative user (for CLI bootstrap)."""
    uni = await ensure_default_university(db)
    normalized_email = email.strip().lower()
    user = await db.scalar(
        select(User)
        .options(selectinload(User.roles))
        .where(User.university_id == uni.id, func.lower(User.email) == normalized_email)
    )
    if user is None:
        user = User(
            university_id=uni.id,
            email=normalized_email,
            password_hash=hash_password(password),
            full_name=full_name.strip(),
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        await db.flush()
        existing_roles: set[str] = set()
    else:
        user.password_hash = hash_password(password)
        user.full_name = full_name.strip()
        user.is_active = True
        existing_roles = {r.role for r in user.roles}

    for role in roles:
        if role not in existing_roles:
            db.add(UserRole(user_id=user.id, role=role))

    await db.commit()
    loaded = await db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == user.id)
    )
    assert loaded is not None
    return loaded


async def list_university_users(
    db: AsyncSession, *, university_id: UUID, search: str | None = None
) -> list[StudentSummaryRead]:
    """List users in the university along with their roles and enrollment counts."""
    stmt = (
        select(User)
        .options(selectinload(User.roles))
        .where(User.university_id == university_id)
        .order_by(User.created_at.desc())
    )
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            User.full_name.ilike(pattern)
            | User.email.ilike(pattern)
            | User.student_roll_no.ilike(pattern)
        )
    users = list(await db.scalars(stmt))

    enrollment_counts_rows = await db.execute(
        select(CourseEnrollment.user_id, func.count(CourseEnrollment.id))
        .where(CourseEnrollment.status == "active")
        .group_by(CourseEnrollment.user_id)
    )
    counts = {row[0]: int(row[1]) for row in enrollment_counts_rows.all()}

    return [
        StudentSummaryRead(
            id=u.id,
            email=u.email,
            full_name=u.full_name,
            student_roll_no=u.student_roll_no,
            roles=sorted(r.role for r in u.roles),
            is_active=u.is_active,
            enrolled_courses_count=counts.get(u.id, 0),
            last_login_at=u.last_login_at,
            created_at=u.created_at,
        )
        for u in users
    ]


async def update_user_roles(
    db: AsyncSession,
    *,
    actor_user_id: UUID,
    actor_roles: frozenset[str],
    target_user_id: UUID,
    new_roles: list[str],
    ip_address: str | None = None,
) -> UserRead:
    """Replace roles for a target user with privilege checks."""
    invalid = set(new_roles) - VALID_ROLES
    if invalid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "INVALID_ROLES", "message": f"Invalid roles: {sorted(invalid)}"},
        )

    target = await db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == target_user_id)
    )
    if target is None:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": "User not found"}
        )

    requested_set = set(new_roles)
    existing_set = {r.role for r in target.roles}
    if ("super_admin" in requested_set or "super_admin" in existing_set) and (
        "super_admin" not in actor_roles
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "SUPER_ADMIN_REQUIRED",
                "message": "Only super_admin can grant or revoke super_admin role",
            },
        )

    target.roles.clear()
    await db.flush()
    for role in sorted(requested_set):
        target.roles.append(UserRole(user_id=target.id, role=role, granted_by=actor_user_id))

    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        action="user.roles_updated",
        resource_type="user",
        resource_id=str(target.id),
        metadata={"roles": sorted(requested_set)},
        ip_address=ip_address,
    )
    await db.commit()
    reloaded = await db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == target.id)
    )
    assert reloaded is not None
    return user_to_read(reloaded)
