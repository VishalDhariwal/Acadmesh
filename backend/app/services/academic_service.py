from __future__ import annotations

from collections import defaultdict, deque
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser
from app.core.config import get_settings
from app.models.academic import (
    AcademicBranch,
    AcademicProgram,
    AcademicYear,
    Course,
    CourseUnit,
    CourseVersion,
    Semester,
    Subtopic,
    Topic,
    TopicPrerequisite,
    University,
)
from app.models.documents import Document, DocumentChunk, DocumentProcessingJob, EmbeddingModel
from app.models.users import CourseContributor, CourseEnrollment, User, UserRole
from app.schemas.academic import (
    AcademicBranchCreate,
    AcademicBranchRead,
    AcademicBranchUpdate,
    AcademicProgramCreate,
    AcademicProgramRead,
    AcademicProgramUpdate,
    AcademicYearCreate,
    AcademicYearRead,
    AcademicYearUpdate,
    CourseCreate,
    CourseDetailRead,
    CourseProcessingSummary,
    CourseRead,
    CourseRequestCreate,
    CourseUnitCreate,
    CourseUnitRead,
    CourseUnitUpdate,
    CourseUpdate,
    DashboardSummaryRead,
    FailedJobItem,
    RecentUploadItem,
    SemesterCreate,
    SemesterRead,
    SemesterUpdate,
    SubtopicCreate,
    SubtopicRead,
    SubtopicUpdate,
    TopicCreate,
    TopicPrerequisiteItem,
    TopicPrerequisiteRead,
    TopicRead,
    TopicUpdate,
    UniversityRead,
    UniversityUpdate,
)
from app.schemas.common import slugify
from app.services.academic_progression import ProgressionRules
from app.services.audit_service import record_audit_log


def _not_found(entity: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "NOT_FOUND", "message": f"{entity} not found"},
    )


def _conflict(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": "CONFLICT", "message": message},
    )


async def update_university(
    db: AsyncSession,
    *,
    university: University,
    payload: UniversityUpdate,
    actor_user_id: UUID,
) -> UniversityRead:
    if payload.name is not None:
        university.name = payload.name.strip()
        university.slug = slugify(payload.name)
    if payload.email_domains is not None:
        university.email_domains = [d.strip().lower() for d in payload.email_domains if d.strip()]
    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        action="university.updated",
        resource_type="university",
        resource_id=str(university.id),
    )
    await db.commit()
    await db.refresh(university)
    return UniversityRead.model_validate(university, from_attributes=True)


# --- Academic Programs, Years, Semesters ---


async def list_programs(db: AsyncSession, university_id: UUID) -> list[AcademicProgramRead]:
    rows = await db.scalars(
        select(AcademicProgram)
        .where(AcademicProgram.university_id == university_id)
        .order_by(AcademicProgram.name.asc())
    )
    return [AcademicProgramRead.model_validate(r, from_attributes=True) for r in rows]


async def create_program(
    db: AsyncSession, university_id: UUID, payload: AcademicProgramCreate
) -> AcademicProgramRead:
    program = AcademicProgram(
        university_id=university_id,
        name=payload.name.strip(),
        code=payload.code.strip().upper(),
        degree_type=payload.degree_type.strip() if payload.degree_type else None,
        duration_years=payload.duration_years,
    )
    db.add(program)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict(f"Program code '{program.code}' already exists") from exc
    await db.refresh(program)
    return AcademicProgramRead.model_validate(program, from_attributes=True)


async def update_program(
    db: AsyncSession, program_id: UUID, payload: AcademicProgramUpdate
) -> AcademicProgramRead:
    program = await db.get(AcademicProgram, program_id)
    if program is None:
        raise _not_found("Academic program")
    if payload.name is not None:
        program.name = payload.name.strip()
    if payload.code is not None:
        program.code = payload.code.strip().upper()
    if payload.degree_type is not None:
        program.degree_type = payload.degree_type.strip()
    if payload.duration_years is not None:
        program.duration_years = payload.duration_years
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict("Program code conflicts with an existing program") from exc
    await db.refresh(program)
    return AcademicProgramRead.model_validate(program, from_attributes=True)


async def delete_program(db: AsyncSession, program_id: UUID) -> None:
    program = await db.get(AcademicProgram, program_id)
    if program is None:
        raise _not_found("Academic program")
    await db.delete(program)
    await db.commit()


async def list_branches(
    db: AsyncSession, university_id: UUID, program_id: UUID | None = None
) -> list[AcademicBranchRead]:
    stmt = (
        select(AcademicBranch)
        .join(AcademicProgram, AcademicBranch.program_id == AcademicProgram.id)
        .where(AcademicProgram.university_id == university_id)
        .order_by(AcademicBranch.name.asc())
    )
    if program_id is not None:
        stmt = stmt.where(AcademicBranch.program_id == program_id)
    rows = await db.scalars(stmt)
    return [AcademicBranchRead.model_validate(r, from_attributes=True) for r in rows]


async def create_branch(
    db: AsyncSession, university_id: UUID, payload: AcademicBranchCreate
) -> AcademicBranchRead:
    prog = await db.get(AcademicProgram, payload.program_id)
    if prog is None or prog.university_id != university_id:
        raise _not_found("Academic program")
    branch = AcademicBranch(
        program_id=prog.id,
        name=payload.name.strip(),
        code=payload.code.strip().upper(),
        description=payload.description.strip() if payload.description else None,
    )
    db.add(branch)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict(
            f"Branch code '{branch.code}' already exists in program '{prog.code}'"
        ) from exc
    await db.refresh(branch)
    return AcademicBranchRead.model_validate(branch, from_attributes=True)


async def update_branch(
    db: AsyncSession, branch_id: UUID, payload: AcademicBranchUpdate
) -> AcademicBranchRead:
    branch = await db.get(AcademicBranch, branch_id)
    if branch is None:
        raise _not_found("Academic branch")
    if payload.name is not None:
        branch.name = payload.name.strip()
    if payload.code is not None:
        branch.code = payload.code.strip().upper()
    if payload.description is not None:
        branch.description = payload.description.strip() or None
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict("Branch code conflicts with existing branch in program") from exc
    await db.refresh(branch)
    return AcademicBranchRead.model_validate(branch, from_attributes=True)


async def delete_branch(db: AsyncSession, branch_id: UUID) -> None:
    branch = await db.get(AcademicBranch, branch_id)
    if branch is None:
        raise _not_found("Academic branch")
    await db.delete(branch)
    await db.commit()


async def list_academic_years(db: AsyncSession, university_id: UUID) -> list[AcademicYearRead]:
    rows = await db.scalars(
        select(AcademicYear)
        .where(AcademicYear.university_id == university_id)
        .order_by(AcademicYear.label.desc())
    )
    return [AcademicYearRead.model_validate(r, from_attributes=True) for r in rows]


async def create_academic_year(
    db: AsyncSession, university_id: UUID, payload: AcademicYearCreate
) -> AcademicYearRead:
    year = AcademicYear(
        university_id=university_id,
        label=payload.label.strip(),
        start_date=payload.start_date,
        end_date=payload.end_date,
        is_current=payload.is_current,
        progression_order=payload.progression_order,
    )
    db.add(year)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict(f"Academic year '{year.label}' already exists") from exc
    await db.refresh(year)
    return AcademicYearRead.model_validate(year, from_attributes=True)


async def update_academic_year(
    db: AsyncSession, year_id: UUID, payload: AcademicYearUpdate
) -> AcademicYearRead:
    year = await db.get(AcademicYear, year_id)
    if year is None:
        raise _not_found("Academic year")
    for field in ("label", "start_date", "end_date", "is_current", "progression_order"):
        val = getattr(payload, field)
        if val is not None:
            setattr(year, field, val.strip() if isinstance(val, str) else val)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict("Academic year label conflicts with existing record") from exc
    await db.refresh(year)
    return AcademicYearRead.model_validate(year, from_attributes=True)


async def list_semesters(
    db: AsyncSession, university_id: UUID, program_id: UUID | None = None
) -> list[SemesterRead]:
    stmt = (
        select(Semester)
        .join(AcademicProgram, Semester.program_id == AcademicProgram.id)
        .where(AcademicProgram.university_id == university_id)
        .order_by(Semester.number.asc())
    )
    if program_id is not None:
        stmt = stmt.where(Semester.program_id == program_id)
    rows = await db.scalars(stmt)
    return [SemesterRead.model_validate(r, from_attributes=True) for r in rows]


async def create_semester(
    db: AsyncSession, university_id: UUID, payload: SemesterCreate
) -> SemesterRead:
    program = await db.get(AcademicProgram, payload.program_id)
    year = await db.get(AcademicYear, payload.academic_year_id)
    if program is None or program.university_id != university_id:
        raise _not_found("Academic program")
    if year is None or year.university_id != university_id:
        raise _not_found("Academic year")

    semester = Semester(
        program_id=payload.program_id,
        academic_year_id=payload.academic_year_id,
        number=payload.number,
        label=payload.label.strip(),
    )
    db.add(semester)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict(f"Semester {payload.number} already exists for this program/year") from exc
    await db.refresh(semester)
    return SemesterRead.model_validate(semester, from_attributes=True)


async def update_semester(
    db: AsyncSession, semester_id: UUID, payload: SemesterUpdate
) -> SemesterRead:
    semester = await db.get(Semester, semester_id)
    if semester is None:
        raise _not_found("Semester")
    if payload.number is not None:
        semester.number = payload.number
    if payload.label is not None:
        semester.label = payload.label.strip()
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict("Semester conflicts with existing entry") from exc
    await db.refresh(semester)
    return SemesterRead.model_validate(semester, from_attributes=True)


# --- Courses, Units, Topics, Prerequisites, Subtopics ---


async def _ensure_course_manage_access(
    db: AsyncSession, course_id: UUID, user: CurrentUser
) -> Course:
    course = await db.get(Course, course_id)
    if course is None or course.university_id != user.university_id:
        raise _not_found("Course")
    if user.is_admin:
        return course
    if user.has_any_role("contributor"):
        contrib = await db.scalar(
            select(CourseContributor).where(
                CourseContributor.course_id == course_id,
                CourseContributor.user_id == user.id,
                CourseContributor.permission_level.in_(["editor", "maintainer"]),
            )
        )
        if contrib is not None:
            return course
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "FORBIDDEN", "message": "Insufficient course management permissions"},
    )


async def _ensure_course_read_access(
    db: AsyncSession, course_id: UUID, user: CurrentUser
) -> tuple[Course, bool]:
    course = await db.get(Course, course_id)
    if course is None or course.university_id != user.university_id:
        raise _not_found("Course")

    enrollment = await db.scalar(
        select(CourseEnrollment).where(
            CourseEnrollment.course_id == course_id,
            CourseEnrollment.user_id == user.id,
            CourseEnrollment.status == "active",
        )
    )
    is_enrolled = enrollment is not None

    if user.is_admin:
        return course, is_enrolled

    contrib = await db.scalar(
        select(CourseContributor).where(
            CourseContributor.course_id == course_id,
            CourseContributor.user_id == user.id,
        )
    )
    if contrib is not None:
        return course, is_enrolled

    if not course.is_published or course.approval_status != "approved":
        raise _not_found("Course")

    if course.access_policy == "invite_only" and not is_enrolled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ENROLLMENT_REQUIRED", "message": "Course requires invitation"},
        )
    if course.access_policy == "enrollment_required" and not is_enrolled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ENROLLMENT_REQUIRED",
                "message": "Enroll in this course to access its materials",
            },
        )
    return course, is_enrolled


async def list_courses(
    db: AsyncSession,
    *,
    user: CurrentUser,
    university_id: UUID | None = None,
    program_id: UUID | None = None,
    branch_id: UUID | None = None,
    academic_year_id: UUID | None = None,
    semester_id: UUID | None = None,
    semester_number: int | None = None,
    academic_session: str | None = None,
    scope: Literal["my_semester", "my_academic_year", "all_semesters"] | None = None,
    search: str | None = None,
) -> list[CourseRead]:
    # Never expose courses from a different university tenant
    if university_id is not None and university_id != user.university_id:
        return []

    stmt = (
        select(Course)
        .outerjoin(Semester, Course.semester_id == Semester.id)
        .where(
            Course.university_id == user.university_id,
            Course.is_local_personal.is_(False),
        )
    )

    if not user.is_admin:
        contrib_course_ids = select(CourseContributor.course_id).where(
            CourseContributor.user_id == user.id
        )
        enrolled_course_ids = select(CourseEnrollment.course_id).where(
            CourseEnrollment.user_id == user.id,
            CourseEnrollment.status == "active",
        )
        stmt = stmt.where(
            (
                (Course.is_published.is_(True))
                & (Course.approval_status == "approved")
                & ((Course.access_policy != "invite_only") | (Course.id.in_(enrolled_course_ids)))
            )
            | (Course.id.in_(contrib_course_ids))
        )

    db_user = await db.get(User, user.id)
    has_explicit_filter = any(
        val is not None
        for val in (
            program_id,
            branch_id,
            academic_year_id,
            semester_id,
            semester_number,
            academic_session,
        )
    )
    has_profile = db_user is not None and any(
        val is not None
        for val in (
            db_user.program_id,
            db_user.current_academic_year_id,
            db_user.current_year_of_study,
            db_user.current_semester_number,
        )
    )
    if scope is not None:
        effective_scope = scope
    elif has_explicit_filter or user.is_admin or not has_profile:
        effective_scope = "all_semesters"
    else:
        effective_scope = "my_semester"

    # Apply explicit filters
    if program_id is not None:
        stmt = stmt.where(Course.program_id == program_id)
    if branch_id is not None:
        stmt = stmt.where((Course.branch_id == branch_id) | (Course.branch_id.is_(None)))
    if academic_year_id is not None:
        stmt = stmt.where(Semester.academic_year_id == academic_year_id)
    if semester_id is not None:
        stmt = stmt.where(Course.semester_id == semester_id)
    if semester_number is not None:
        stmt = stmt.where(Semester.number == semester_number)
    if academic_session:
        stmt = stmt.where(Course.academic_session.ilike(f"%{academic_session.strip()}%"))

    # Apply personalized discovery scope when not overridden by explicit filters
    if db_user is not None and effective_scope in {"my_semester", "my_academic_year"}:
        if program_id is None and db_user.program_id is not None:
            stmt = stmt.where(Course.program_id == db_user.program_id)
        if branch_id is None and db_user.branch_id is not None:
            stmt = stmt.where(
                (Course.branch_id == db_user.branch_id) | (Course.branch_id.is_(None))
            )
        if academic_year_id is None and db_user.current_academic_year_id is not None:
            stmt = stmt.where(Semester.academic_year_id == db_user.current_academic_year_id)

        if (
            effective_scope == "my_semester"
            and semester_number is None
            and semester_id is None
            and db_user.current_semester_number is not None
        ):
            stmt = stmt.where(Semester.number == db_user.current_semester_number)
        elif (
            effective_scope == "my_academic_year"
            and semester_number is None
            and semester_id is None
            and db_user.current_year_of_study is not None
        ):
            uni = await db.get(University, user.university_id)
            sem_per_yr = ProgressionRules.from_university_settings(
                uni.settings if uni else None
            ).semesters_per_year
            sem_start = (db_user.current_year_of_study - 1) * sem_per_yr + 1
            sem_end = db_user.current_year_of_study * sem_per_yr
            stmt = stmt.where(Semester.number.between(sem_start, sem_end))

    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(Course.title.ilike(pattern) | Course.code.ilike(pattern))

    stmt = stmt.order_by(Course.code.asc(), Course.title.asc())
    courses = list(await db.scalars(stmt))
    if not courses:
        return []

    course_ids = [c.id for c in courses]
    unit_counts = dict(
        (
            await db.execute(
                select(CourseUnit.course_id, func.count(CourseUnit.id))
                .where(CourseUnit.course_id.in_(course_ids))
                .group_by(CourseUnit.course_id)
            )
        ).all()
    )
    topic_counts = dict(
        (
            await db.execute(
                select(Topic.course_id, func.count(Topic.id))
                .where(Topic.course_id.in_(course_ids))
                .group_by(Topic.course_id)
            )
        ).all()
    )
    doc_counts = dict(
        (
            await db.execute(
                select(Document.course_id, func.count(Document.id))
                .where(Document.course_id.in_(course_ids), Document.is_deleted.is_(False))
                .group_by(Document.course_id)
            )
        ).all()
    )
    enrolled_set = set(
        await db.scalars(
            select(CourseEnrollment.course_id).where(
                CourseEnrollment.user_id == user.id,
                CourseEnrollment.status == "active",
                CourseEnrollment.course_id.in_(course_ids),
            )
        )
    )
    programs_map = {
        p.id: p.name
        for p in await db.scalars(
            select(AcademicProgram).where(AcademicProgram.university_id == user.university_id)
        )
    }
    branches_map = {
        b.id: b
        for b in await db.scalars(
            select(AcademicBranch)
            .join(AcademicProgram, AcademicBranch.program_id == AcademicProgram.id)
            .where(AcademicProgram.university_id == user.university_id)
        )
    }
    semesters_rows = list(
        await db.scalars(
            select(Semester)
            .join(AcademicProgram, Semester.program_id == AcademicProgram.id)
            .where(AcademicProgram.university_id == user.university_id)
        )
    )
    semesters_map = {s.id: s for s in semesters_rows}
    years_map = {
        y.id: y.label
        for y in await db.scalars(
            select(AcademicYear).where(AcademicYear.university_id == user.university_id)
        )
    }

    return [
        CourseRead(
            id=c.id,
            university_id=c.university_id,
            program_id=c.program_id,
            branch_id=c.branch_id,
            semester_id=c.semester_id,
            program_name=programs_map.get(c.program_id) if c.program_id else None,
            branch_name=branches_map[c.branch_id].name
            if c.branch_id and c.branch_id in branches_map
            else None,
            branch_code=branches_map[c.branch_id].code
            if c.branch_id and c.branch_id in branches_map
            else None,
            semester_label=semesters_map[c.semester_id].label
            if c.semester_id and c.semester_id in semesters_map
            else None,
            semester_number=semesters_map[c.semester_id].number
            if c.semester_id and c.semester_id in semesters_map
            else None,
            academic_year_id=semesters_map[c.semester_id].academic_year_id
            if c.semester_id and c.semester_id in semesters_map
            else None,
            academic_year_label=(
                years_map.get(semesters_map[c.semester_id].academic_year_id)
                if c.semester_id and c.semester_id in semesters_map
                else None
            ),
            code=c.code,
            title=c.title,
            slug=c.slug,
            description=c.description,
            academic_session=c.academic_session,
            section=c.section,
            approval_status=c.approval_status,
            is_local_personal=c.is_local_personal,
            access_policy=c.access_policy,
            is_published=c.is_published,
            active_version_id=c.active_version_id,
            unit_count=int(unit_counts.get(c.id, 0)),
            topic_count=int(topic_counts.get(c.id, 0)),
            document_count=int(doc_counts.get(c.id, 0)),
            is_enrolled=c.id in enrolled_set,
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
        for c in courses
    ]


async def create_course(
    db: AsyncSession,
    *,
    user: CurrentUser,
    payload: CourseCreate,
    ip_address: str | None = None,
) -> CourseRead:
    prog: AcademicProgram | None = None
    branch: AcademicBranch | None = None
    sem: Semester | None = None
    if payload.program_id is not None:
        prog = await db.get(AcademicProgram, payload.program_id)
        if prog is None or prog.university_id != user.university_id:
            raise _not_found("Academic program")
    if payload.branch_id is not None:
        branch = await db.get(AcademicBranch, payload.branch_id)
        if branch is None:
            raise _not_found("Academic branch")
        if payload.program_id is not None and branch.program_id != payload.program_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "BRANCH_PROGRAM_MISMATCH",
                    "message": "Selected branch does not belong to the specified program",
                },
            )
    if payload.semester_id is not None:
        sem = await db.get(Semester, payload.semester_id)
        if sem is None:
            raise _not_found("Semester")
        sem_prog = await db.get(AcademicProgram, sem.program_id)
        if sem_prog is None or sem_prog.university_id != user.university_id:
            raise _not_found("Semester")
        if payload.program_id is not None and sem.program_id != payload.program_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "SEMESTER_PROGRAM_MISMATCH",
                    "message": "Selected semester does not belong to the specified program",
                },
            )

    course = Course(
        university_id=user.university_id,
        program_id=payload.program_id,
        branch_id=payload.branch_id,
        semester_id=payload.semester_id,
        code=payload.code.strip().upper(),
        title=payload.title.strip(),
        slug=slugify(f"{payload.code}-{payload.title}"),
        description=payload.description,
        academic_session=payload.academic_session.strip() if payload.academic_session else None,
        section=payload.section.strip() if payload.section else None,
        approval_status="approved",
        is_local_personal=False,
        access_policy=payload.access_policy,
        is_published=payload.is_published,
        created_by=user.id,
    )
    db.add(course)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict(f"Course '{course.code}' already exists for this semester") from exc

    version = CourseVersion(
        course_id=course.id,
        version_number=1,
        label="v1.0",
        status="published" if payload.is_published else "draft",
        published_by=user.id if payload.is_published else None,
    )
    db.add(version)
    await db.flush()
    course.active_version_id = version.id

    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="course.created",
        resource_type="course",
        resource_id=str(course.id),
        metadata={"code": course.code, "title": course.title},
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(course)
    return CourseRead(
        id=course.id,
        university_id=course.university_id,
        program_id=course.program_id,
        branch_id=course.branch_id,
        semester_id=course.semester_id,
        program_name=prog.name if prog else None,
        branch_name=branch.name if branch else None,
        branch_code=branch.code if branch else None,
        semester_label=sem.label if sem else None,
        semester_number=sem.number if sem else None,
        academic_year_id=sem.academic_year_id if sem else None,
        code=course.code,
        title=course.title,
        slug=course.slug,
        description=course.description,
        academic_session=course.academic_session,
        section=course.section,
        approval_status=course.approval_status,
        is_local_personal=course.is_local_personal,
        access_policy=course.access_policy,
        is_published=course.is_published,
        active_version_id=course.active_version_id,
        unit_count=0,
        topic_count=0,
        document_count=0,
        is_enrolled=False,
        created_at=course.created_at,
        updated_at=course.updated_at,
    )


async def get_course_detail(
    db: AsyncSession, *, course_id: UUID, user: CurrentUser
) -> CourseDetailRead:
    course, is_enrolled = await _ensure_course_read_access(db, course_id, user)

    units = list(
        await db.scalars(
            select(CourseUnit)
            .options(selectinload(CourseUnit.topics).selectinload(Topic.subtopics))
            .where(CourseUnit.course_id == course.id)
            .order_by(CourseUnit.sequence_order.asc())
        )
    )
    all_topics = [t for u in units for t in u.topics]
    topic_map = {t.id: t for t in all_topics}
    prereq_map: dict[UUID, list[TopicPrerequisiteRead]] = defaultdict(list)

    if all_topics:
        prereq_rows = await db.execute(
            select(TopicPrerequisite).where(TopicPrerequisite.topic_id.in_(list(topic_map.keys())))
        )
        for pr in prereq_rows.scalars():
            prereq_topic = topic_map.get(pr.prerequisite_topic_id)
            if prereq_topic is None:
                prereq_topic = await db.get(Topic, pr.prerequisite_topic_id)
            if prereq_topic is not None:
                prereq_map[pr.topic_id].append(
                    TopicPrerequisiteRead(
                        prerequisite_topic_id=prereq_topic.id,
                        title=prereq_topic.title,
                        unit_id=prereq_topic.unit_id,
                        strength=pr.strength,  # type: ignore[arg-type]
                    )
                )

    uni = await db.get(University, course.university_id)
    program = await db.get(AcademicProgram, course.program_id) if course.program_id else None
    branch = await db.get(AcademicBranch, course.branch_id) if course.branch_id else None
    semester = await db.get(Semester, course.semester_id) if course.semester_id else None
    acad_year = await db.get(AcademicYear, semester.academic_year_id) if semester else None
    active_model = await db.scalar(select(EmbeddingModel).where(EmbeddingModel.is_active.is_(True)))
    settings = get_settings()
    doc_count = await db.scalar(
        select(func.count(Document.id)).where(
            Document.course_id == course.id, Document.is_deleted.is_(False)
        )
    )

    unit_reads = [
        CourseUnitRead(
            id=u.id,
            course_id=u.course_id,
            unit_number=u.unit_number,
            title=u.title,
            description=u.description,
            sequence_order=u.sequence_order,
            created_at=u.created_at,
            updated_at=u.updated_at,
            topics=[
                TopicRead(
                    id=t.id,
                    course_id=t.course_id,
                    unit_id=t.unit_id,
                    title=t.title,
                    slug=t.slug,
                    description=t.description,
                    summary_text=t.summary_text,
                    difficulty_level=t.difficulty_level,
                    estimated_minutes=t.estimated_minutes,
                    sequence_order=t.sequence_order,
                    subtopics=[
                        SubtopicRead.model_validate(st, from_attributes=True)
                        for st in sorted(t.subtopics, key=lambda s: s.sequence_order)
                    ],
                    prerequisites=prereq_map.get(t.id, []),
                    created_at=t.created_at,
                    updated_at=t.updated_at,
                )
                for t in sorted(u.topics, key=lambda x: x.sequence_order)
            ],
        )
        for u in units
    ]

    return CourseDetailRead(
        id=course.id,
        university_id=course.university_id,
        university_name=uni.name if uni else None,
        program_id=course.program_id,
        branch_id=course.branch_id,
        semester_id=course.semester_id,
        program_name=program.name if program else None,
        branch_name=branch.name if branch else None,
        branch_code=branch.code if branch else None,
        semester_label=semester.label if semester else None,
        semester_number=semester.number if semester else None,
        academic_year_id=semester.academic_year_id if semester else None,
        academic_year_label=acad_year.label if acad_year else None,
        code=course.code,
        title=course.title,
        slug=course.slug,
        description=course.description,
        academic_session=course.academic_session,
        section=course.section,
        approval_status=course.approval_status,
        is_local_personal=course.is_local_personal,
        access_policy=course.access_policy,
        is_published=course.is_published,
        active_version_id=course.active_version_id,
        embedding_model_name=(
            active_model.model_name if active_model else settings.embedding_model_name
        ),
        embedding_dimension=(
            active_model.dimension if active_model else settings.embedding_dimension
        ),
        mcp_available=bool(course.is_published and course.approval_status == "approved"),
        unit_count=len(unit_reads),
        topic_count=len(all_topics),
        document_count=int(doc_count or 0),
        is_enrolled=is_enrolled,
        units=unit_reads,
        created_at=course.created_at,
        updated_at=course.updated_at,
    )


async def request_or_create_course(
    db: AsyncSession,
    *,
    user: CurrentUser,
    payload: CourseRequestCreate,
    ip_address: str | None = None,
) -> CourseRead:
    """Allow contributors to request a missing course or admins to create one safely."""
    prog = await db.get(AcademicProgram, payload.program_id)
    if prog is None or prog.university_id != user.university_id:
        raise _not_found("Academic program")

    sem = await db.get(Semester, payload.semester_id)
    if sem is None or sem.program_id != prog.id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "SEMESTER_PROGRAM_MISMATCH",
                "message": "Selected semester does not belong to the specified program",
            },
        )
    acad_year = await db.get(AcademicYear, sem.academic_year_id)

    norm_code = payload.code.strip().upper()
    norm_title = payload.title.strip()
    existing = await db.scalar(
        select(Course).where(
            Course.university_id == user.university_id,
            Course.semester_id == sem.id,
            (
                (func.upper(Course.code) == norm_code)
                | (func.lower(Course.title) == norm_title.lower())
            ),
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "EXISTING_COURSE_CONFLICT",
                "message": (
                    f"Course '{existing.code} — {existing.title}' already exists for {sem.label}. "
                    "Select the existing course instead of creating a duplicate."
                ),
            },
        )

    is_admin = user.is_admin
    course = Course(
        university_id=user.university_id,
        program_id=prog.id,
        branch_id=payload.branch_id,
        semester_id=sem.id,
        code=norm_code,
        title=norm_title,
        slug=slugify(f"{norm_code}-{norm_title}"),
        description=payload.description,
        academic_session=payload.academic_session.strip() if payload.academic_session else None,
        section=payload.section.strip() if payload.section else None,
        approval_status="approved" if is_admin else "pending_review",
        is_local_personal=False,
        access_policy="university_open",
        is_published=is_admin,
        created_by=user.id,
    )
    db.add(course)
    await db.flush()

    version = CourseVersion(
        course_id=course.id,
        version_number=1,
        label="v1.0",
        status="published" if is_admin else "draft",
        published_by=user.id if is_admin else None,
    )
    db.add(version)
    await db.flush()
    course.active_version_id = version.id

    if not is_admin:
        db.add(
            CourseContributor(
                course_id=course.id,
                user_id=user.id,
                permission_level="uploader",
                assigned_by=user.id,
            )
        )

    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="course.created" if is_admin else "course.requested",
        resource_type="course",
        resource_id=str(course.id),
        metadata={"code": course.code, "approval_status": course.approval_status},
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(course)
    branch = await db.get(AcademicBranch, course.branch_id) if course.branch_id else None
    return CourseRead(
        id=course.id,
        university_id=course.university_id,
        program_id=course.program_id,
        branch_id=course.branch_id,
        semester_id=course.semester_id,
        program_name=prog.name,
        branch_name=branch.name if branch else None,
        branch_code=branch.code if branch else None,
        semester_label=sem.label,
        semester_number=sem.number,
        academic_year_id=sem.academic_year_id,
        academic_year_label=acad_year.label if acad_year else None,
        code=course.code,
        title=course.title,
        slug=course.slug,
        description=course.description,
        academic_session=course.academic_session,
        section=course.section,
        approval_status=course.approval_status,
        is_local_personal=course.is_local_personal,
        access_policy=course.access_policy,
        is_published=course.is_published,
        active_version_id=course.active_version_id,
        created_at=course.created_at,
        updated_at=course.updated_at,
    )


async def list_course_requests(db: AsyncSession, *, university_id: UUID) -> list[CourseRead]:
    rows = list(
        await db.scalars(
            select(Course)
            .where(
                Course.university_id == university_id, Course.approval_status == "pending_review"
            )
            .order_by(Course.created_at.desc())
        )
    )
    out: list[CourseRead] = []
    for c in rows:
        prog = await db.get(AcademicProgram, c.program_id) if c.program_id else None
        br = await db.get(AcademicBranch, c.branch_id) if c.branch_id else None
        sem = await db.get(Semester, c.semester_id) if c.semester_id else None
        yr = await db.get(AcademicYear, sem.academic_year_id) if sem else None
        out.append(
            CourseRead(
                id=c.id,
                university_id=c.university_id,
                program_id=c.program_id,
                branch_id=c.branch_id,
                semester_id=c.semester_id,
                program_name=prog.name if prog else None,
                branch_name=br.name if br else None,
                branch_code=br.code if br else None,
                semester_label=sem.label if sem else None,
                semester_number=sem.number if sem else None,
                academic_year_id=sem.academic_year_id if sem else None,
                academic_year_label=yr.label if yr else None,
                code=c.code,
                title=c.title,
                slug=c.slug,
                description=c.description,
                academic_session=c.academic_session,
                section=c.section,
                approval_status=c.approval_status,
                is_local_personal=c.is_local_personal,
                access_policy=c.access_policy,
                is_published=c.is_published,
                active_version_id=c.active_version_id,
                created_at=c.created_at,
                updated_at=c.updated_at,
            )
        )
    return out


async def review_course_request(
    db: AsyncSession,
    *,
    course_id: UUID,
    actor: CurrentUser,
    action: Literal["approve", "reject"],
    ip_address: str | None = None,
) -> CourseRead:
    course = await db.get(Course, course_id)
    if course is None or course.university_id != actor.university_id:
        raise _not_found("Course")
    course.approval_status = "approved" if action == "approve" else "rejected"
    if action == "approve":
        course.is_published = True
        if course.active_version_id is not None:
            ver = await db.get(CourseVersion, course.active_version_id)
            if ver is not None:
                ver.status = "published"
                ver.published_by = actor.id
    else:
        course.is_published = False

    await record_audit_log(
        db,
        actor_user_id=actor.id,
        action=f"course.request_{action}d",
        resource_type="course",
        resource_id=str(course.id),
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(course)
    prog = await db.get(AcademicProgram, course.program_id) if course.program_id else None
    sem = await db.get(Semester, course.semester_id) if course.semester_id else None
    yr = await db.get(AcademicYear, sem.academic_year_id) if sem else None
    return CourseRead(
        id=course.id,
        university_id=course.university_id,
        program_id=course.program_id,
        semester_id=course.semester_id,
        program_name=prog.name if prog else None,
        semester_label=sem.label if sem else None,
        semester_number=sem.number if sem else None,
        academic_year_id=sem.academic_year_id if sem else None,
        academic_year_label=yr.label if yr else None,
        code=course.code,
        title=course.title,
        slug=course.slug,
        description=course.description,
        academic_session=course.academic_session,
        section=course.section,
        approval_status=course.approval_status,
        is_local_personal=course.is_local_personal,
        access_policy=course.access_policy,
        is_published=course.is_published,
        active_version_id=course.active_version_id,
        created_at=course.created_at,
        updated_at=course.updated_at,
    )


async def update_course(
    db: AsyncSession,
    *,
    course_id: UUID,
    user: CurrentUser,
    payload: CourseUpdate,
    ip_address: str | None = None,
) -> CourseRead:
    course = await _ensure_course_manage_access(db, course_id, user)
    if payload.code is not None:
        course.code = payload.code.strip().upper()
    if payload.title is not None:
        course.title = payload.title.strip()
        course.slug = slugify(f"{course.code}-{course.title}")
    if payload.description is not None:
        course.description = payload.description
    if payload.program_id is not None:
        course.program_id = payload.program_id
    if "branch_id" in payload.model_fields_set:
        course.branch_id = payload.branch_id
    if payload.semester_id is not None:
        course.semester_id = payload.semester_id
    if payload.academic_session is not None:
        course.academic_session = payload.academic_session.strip() or None
    if payload.section is not None:
        course.section = payload.section.strip() or None
    if payload.access_policy is not None:
        course.access_policy = payload.access_policy
    if payload.is_published is not None:
        course.is_published = payload.is_published

    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="course.updated",
        resource_type="course",
        resource_id=str(course.id),
        ip_address=ip_address,
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict("Course code conflicts with another course in the same semester") from exc
    await db.refresh(course)
    br = await db.get(AcademicBranch, course.branch_id) if course.branch_id else None
    return CourseRead(
        id=course.id,
        university_id=course.university_id,
        program_id=course.program_id,
        branch_id=course.branch_id,
        semester_id=course.semester_id,
        branch_name=br.name if br else None,
        branch_code=br.code if br else None,
        code=course.code,
        title=course.title,
        slug=course.slug,
        description=course.description,
        academic_session=course.academic_session,
        section=course.section,
        approval_status=course.approval_status,
        is_local_personal=course.is_local_personal,
        access_policy=course.access_policy,
        is_published=course.is_published,
        active_version_id=course.active_version_id,
        created_at=course.created_at,
        updated_at=course.updated_at,
    )


async def delete_course(
    db: AsyncSession, *, course_id: UUID, user: CurrentUser, ip_address: str | None = None
) -> None:
    course = await _ensure_course_manage_access(db, course_id, user)
    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="course.deleted",
        resource_type="course",
        resource_id=str(course.id),
        metadata={"code": course.code, "title": course.title},
        ip_address=ip_address,
    )
    await db.delete(course)
    await db.commit()


async def enroll_in_course(db: AsyncSession, *, course_id: UUID, user: CurrentUser) -> None:
    course = await db.get(Course, course_id)
    if course is None or course.university_id != user.university_id or not course.is_published:
        raise _not_found("Course")
    if course.access_policy == "invite_only":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "INVITE_ONLY", "message": "Course requires an administrator invite"},
        )
    existing = await db.scalar(
        select(CourseEnrollment).where(
            CourseEnrollment.course_id == course_id, CourseEnrollment.user_id == user.id
        )
    )
    if existing is None:
        db.add(CourseEnrollment(course_id=course_id, user_id=user.id, status="active"))
    else:
        existing.status = "active"
    await db.commit()


async def create_unit(
    db: AsyncSession, *, course_id: UUID, user: CurrentUser, payload: CourseUnitCreate
) -> CourseUnitRead:
    await _ensure_course_manage_access(db, course_id, user)
    max_seq = await db.scalar(
        select(func.coalesce(func.max(CourseUnit.sequence_order), 0)).where(
            CourseUnit.course_id == course_id
        )
    )
    next_seq = int(max_seq or 0) + 1
    unit = CourseUnit(
        course_id=course_id,
        unit_number=payload.unit_number if payload.unit_number is not None else next_seq,
        title=payload.title.strip(),
        description=payload.description,
        sequence_order=payload.sequence_order if payload.sequence_order is not None else next_seq,
    )
    db.add(unit)
    await db.commit()
    await db.refresh(unit)
    return CourseUnitRead(
        id=unit.id,
        course_id=unit.course_id,
        unit_number=unit.unit_number,
        title=unit.title,
        description=unit.description,
        sequence_order=unit.sequence_order,
        topics=[],
        created_at=unit.created_at,
        updated_at=unit.updated_at,
    )


async def update_unit(
    db: AsyncSession, *, unit_id: UUID, user: CurrentUser, payload: CourseUnitUpdate
) -> CourseUnitRead:
    unit = await db.get(CourseUnit, unit_id)
    if unit is None:
        raise _not_found("Course unit")
    await _ensure_course_manage_access(db, unit.course_id, user)
    if payload.unit_number is not None:
        unit.unit_number = payload.unit_number
    if payload.title is not None:
        unit.title = payload.title.strip()
    if payload.description is not None:
        unit.description = payload.description
    if payload.sequence_order is not None:
        unit.sequence_order = payload.sequence_order
    await db.commit()
    await db.refresh(unit)
    return CourseUnitRead(
        id=unit.id,
        course_id=unit.course_id,
        unit_number=unit.unit_number,
        title=unit.title,
        description=unit.description,
        sequence_order=unit.sequence_order,
        topics=[],
        created_at=unit.created_at,
        updated_at=unit.updated_at,
    )


async def delete_unit(db: AsyncSession, *, unit_id: UUID, user: CurrentUser) -> None:
    unit = await db.get(CourseUnit, unit_id)
    if unit is None:
        raise _not_found("Course unit")
    await _ensure_course_manage_access(db, unit.course_id, user)
    await db.delete(unit)
    await db.commit()


async def reorder_units(
    db: AsyncSession, *, course_id: UUID, user: CurrentUser, ordered_ids: list[UUID]
) -> None:
    await _ensure_course_manage_access(db, course_id, user)
    units = list(await db.scalars(select(CourseUnit).where(CourseUnit.course_id == course_id)))
    unit_map = {u.id: u for u in units}
    if set(ordered_ids) != set(unit_map.keys()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_REORDER_IDS",
                "message": "ordered_ids must contain exact unit IDs for this course",
            },
        )
    for idx, unit_id in enumerate(ordered_ids, start=1):
        unit_map[unit_id].sequence_order = idx
    await db.commit()


async def create_topic(
    db: AsyncSession, *, unit_id: UUID, user: CurrentUser, payload: TopicCreate
) -> TopicRead:
    unit = await db.get(CourseUnit, unit_id)
    if unit is None:
        raise _not_found("Course unit")
    await _ensure_course_manage_access(db, unit.course_id, user)

    max_seq = await db.scalar(
        select(func.coalesce(func.max(Topic.sequence_order), 0)).where(Topic.unit_id == unit_id)
    )
    next_seq = int(max_seq or 0) + 1
    topic = Topic(
        course_id=unit.course_id,
        unit_id=unit.id,
        title=payload.title.strip(),
        slug=slugify(payload.title),
        description=payload.description,
        summary_text=payload.summary_text,
        difficulty_level=payload.difficulty_level,
        estimated_minutes=payload.estimated_minutes,
        sequence_order=payload.sequence_order if payload.sequence_order is not None else next_seq,
    )
    db.add(topic)
    await db.commit()
    await db.refresh(topic)
    return TopicRead(
        id=topic.id,
        course_id=topic.course_id,
        unit_id=topic.unit_id,
        title=topic.title,
        slug=topic.slug,
        description=topic.description,
        summary_text=topic.summary_text,
        difficulty_level=topic.difficulty_level,
        estimated_minutes=topic.estimated_minutes,
        sequence_order=topic.sequence_order,
        subtopics=[],
        prerequisites=[],
        created_at=topic.created_at,
        updated_at=topic.updated_at,
    )


async def update_topic(
    db: AsyncSession, *, topic_id: UUID, user: CurrentUser, payload: TopicUpdate
) -> TopicRead:
    topic = await db.get(Topic, topic_id)
    if topic is None:
        raise _not_found("Topic")
    await _ensure_course_manage_access(db, topic.course_id, user)

    if payload.unit_id is not None:
        target_unit = await db.get(CourseUnit, payload.unit_id)
        if target_unit is None or target_unit.course_id != topic.course_id:
            raise _not_found("Target unit in this course")
        topic.unit_id = payload.unit_id
    if payload.title is not None:
        topic.title = payload.title.strip()
        topic.slug = slugify(payload.title)
    for field in (
        "description",
        "summary_text",
        "difficulty_level",
        "estimated_minutes",
        "sequence_order",
    ):
        val = getattr(payload, field)
        if val is not None:
            setattr(topic, field, val)

    await db.commit()
    await db.refresh(topic)
    return await get_topic_read(db, topic.id)


async def delete_topic(db: AsyncSession, *, topic_id: UUID, user: CurrentUser) -> None:
    topic = await db.get(Topic, topic_id)
    if topic is None:
        raise _not_found("Topic")
    await _ensure_course_manage_access(db, topic.course_id, user)
    await db.delete(topic)
    await db.commit()


async def reorder_topics(
    db: AsyncSession, *, unit_id: UUID, user: CurrentUser, ordered_ids: list[UUID]
) -> None:
    unit = await db.get(CourseUnit, unit_id)
    if unit is None:
        raise _not_found("Course unit")
    await _ensure_course_manage_access(db, unit.course_id, user)
    topics = list(await db.scalars(select(Topic).where(Topic.unit_id == unit_id)))
    topic_map = {t.id: t for t in topics}
    if set(ordered_ids) != set(topic_map.keys()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_REORDER_IDS",
                "message": "ordered_ids must contain exact topic IDs for this unit",
            },
        )
    for idx, tid in enumerate(ordered_ids, start=1):
        topic_map[tid].sequence_order = idx
    await db.commit()


async def update_topic_prerequisites(
    db: AsyncSession,
    *,
    topic_id: UUID,
    user: CurrentUser,
    items: list[TopicPrerequisiteItem],
) -> list[TopicPrerequisiteRead]:
    topic = await db.get(Topic, topic_id)
    if topic is None:
        raise _not_found("Topic")
    await _ensure_course_manage_access(db, topic.course_id, user)

    prereq_ids = [item.prerequisite_topic_id for item in items]
    if topic_id in prereq_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "SELF_PREREQUISITE", "message": "Topic cannot depend on itself"},
        )

    course_topics = list(await db.scalars(select(Topic).where(Topic.course_id == topic.course_id)))
    course_topic_ids = {t.id for t in course_topics}
    for pid in prereq_ids:
        if pid not in course_topic_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "INVALID_PREREQUISITE",
                    "message": "Prerequisites must belong to the same course",
                },
            )

    # Cycle detection: ensure topic_id is not reachable via prerequisites of any candidate pid.
    existing_edges = list(
        await db.scalars(
            select(TopicPrerequisite).where(TopicPrerequisite.topic_id.in_(course_topic_ids))
        )
    )
    adj: dict[UUID, list[UUID]] = defaultdict(list)
    for edge in existing_edges:
        if edge.topic_id != topic_id:
            adj[edge.topic_id].append(edge.prerequisite_topic_id)
    adj[topic_id] = list(prereq_ids)

    queue: deque[UUID] = deque(prereq_ids)
    visited: set[UUID] = set()
    while queue:
        curr = queue.popleft()
        if curr == topic_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "PREREQUISITE_CYCLE",
                    "message": "Prerequisite graph cannot contain cycles",
                },
            )
        if curr in visited:
            continue
        visited.add(curr)
        queue.extend(adj.get(curr, []))

    await db.execute(delete(TopicPrerequisite).where(TopicPrerequisite.topic_id == topic_id))
    for item in items:
        db.add(
            TopicPrerequisite(
                topic_id=topic_id,
                prerequisite_topic_id=item.prerequisite_topic_id,
                strength=item.strength,
            )
        )
    await db.commit()

    topic_map = {t.id: t for t in course_topics}
    return [
        TopicPrerequisiteRead(
            prerequisite_topic_id=item.prerequisite_topic_id,
            title=topic_map[item.prerequisite_topic_id].title,
            unit_id=topic_map[item.prerequisite_topic_id].unit_id,
            strength=item.strength,
        )
        for item in items
    ]


async def create_subtopic(
    db: AsyncSession, *, topic_id: UUID, user: CurrentUser, payload: SubtopicCreate
) -> SubtopicRead:
    topic = await db.get(Topic, topic_id)
    if topic is None:
        raise _not_found("Topic")
    await _ensure_course_manage_access(db, topic.course_id, user)

    max_seq = await db.scalar(
        select(func.coalesce(func.max(Subtopic.sequence_order), 0)).where(
            Subtopic.topic_id == topic_id
        )
    )
    next_seq = int(max_seq or 0) + 1
    subtopic = Subtopic(
        topic_id=topic_id,
        title=payload.title.strip(),
        description=payload.description,
        sequence_order=payload.sequence_order if payload.sequence_order is not None else next_seq,
    )
    db.add(subtopic)
    await db.commit()
    await db.refresh(subtopic)
    return SubtopicRead.model_validate(subtopic, from_attributes=True)


async def update_subtopic(
    db: AsyncSession, *, subtopic_id: UUID, user: CurrentUser, payload: SubtopicUpdate
) -> SubtopicRead:
    subtopic = await db.get(Subtopic, subtopic_id)
    if subtopic is None:
        raise _not_found("Subtopic")
    topic = await db.get(Topic, subtopic.topic_id)
    assert topic is not None
    await _ensure_course_manage_access(db, topic.course_id, user)

    if payload.title is not None:
        subtopic.title = payload.title.strip()
    if payload.description is not None:
        subtopic.description = payload.description
    if payload.sequence_order is not None:
        subtopic.sequence_order = payload.sequence_order
    await db.commit()
    await db.refresh(subtopic)
    return SubtopicRead.model_validate(subtopic, from_attributes=True)


async def delete_subtopic(db: AsyncSession, *, subtopic_id: UUID, user: CurrentUser) -> None:
    subtopic = await db.get(Subtopic, subtopic_id)
    if subtopic is None:
        raise _not_found("Subtopic")
    topic = await db.get(Topic, subtopic.topic_id)
    assert topic is not None
    await _ensure_course_manage_access(db, topic.course_id, user)
    await db.delete(subtopic)
    await db.commit()


async def get_topic_read(db: AsyncSession, topic_id: UUID) -> TopicRead:
    topic = await db.scalar(
        select(Topic).options(selectinload(Topic.subtopics)).where(Topic.id == topic_id)
    )
    if topic is None:
        raise _not_found("Topic")

    prereq_rows = list(
        await db.scalars(select(TopicPrerequisite).where(TopicPrerequisite.topic_id == topic_id))
    )
    prereqs: list[TopicPrerequisiteRead] = []
    for pr in prereq_rows:
        pt = await db.get(Topic, pr.prerequisite_topic_id)
        if pt is not None:
            prereqs.append(
                TopicPrerequisiteRead(
                    prerequisite_topic_id=pt.id,
                    title=pt.title,
                    unit_id=pt.unit_id,
                    strength=pr.strength,  # type: ignore[arg-type]
                )
            )
    return TopicRead(
        id=topic.id,
        course_id=topic.course_id,
        unit_id=topic.unit_id,
        title=topic.title,
        slug=topic.slug,
        description=topic.description,
        summary_text=topic.summary_text,
        difficulty_level=topic.difficulty_level,
        estimated_minutes=topic.estimated_minutes,
        sequence_order=topic.sequence_order,
        subtopics=[
            SubtopicRead.model_validate(s, from_attributes=True)
            for s in sorted(topic.subtopics, key=lambda st: st.sequence_order)
        ],
        prerequisites=prereqs,
        created_at=topic.created_at,
        updated_at=topic.updated_at,
    )


async def get_dashboard_summary(db: AsyncSession, *, university_id: UUID) -> DashboardSummaryRead:
    courses = list(
        await db.scalars(
            select(Course)
            .where(Course.university_id == university_id)
            .order_by(Course.created_at.desc())
        )
    )
    course_ids = [c.id for c in courses]

    total_units = (
        int(
            await db.scalar(
                select(func.count(CourseUnit.id)).where(CourseUnit.course_id.in_(course_ids))
            )
            or 0
        )
        if course_ids
        else 0
    )

    total_topics = (
        int(
            await db.scalar(select(func.count(Topic.id)).where(Topic.course_id.in_(course_ids)))
            or 0
        )
        if course_ids
        else 0
    )

    total_docs = int(
        await db.scalar(
            select(func.count(Document.id)).where(
                Document.university_id == university_id,
                Document.is_deleted.is_(False),
            )
        )
        or 0
    )
    total_chunks = (
        int(
            await db.scalar(
                select(func.count(DocumentChunk.id)).where(
                    DocumentChunk.course_id.in_(course_ids), DocumentChunk.is_active.is_(True)
                )
            )
            or 0
        )
        if course_ids
        else 0
    )

    active_students = int(
        await db.scalar(
            select(func.count(func.distinct(User.id)))
            .join(UserRole, UserRole.user_id == User.id)
            .where(
                User.university_id == university_id,
                User.is_active.is_(True),
                UserRole.role == "student",
            )
        )
        or 0
    )

    failed_jobs_count = int(
        await db.scalar(
            select(func.count(DocumentProcessingJob.id))
            .join(Document, DocumentProcessingJob.document_id == Document.id)
            .where(
                Document.university_id == university_id,
                DocumentProcessingJob.status == "failed",
            )
        )
        or 0
    )

    recent_docs_rows = await db.execute(
        select(Document, Course.title)
        .join(Course, Document.course_id == Course.id)
        .where(Document.university_id == university_id, Document.is_deleted.is_(False))
        .order_by(Document.created_at.desc())
        .limit(8)
    )
    recent_uploads = [
        RecentUploadItem(
            document_id=doc.id,
            title=doc.title,
            course_title=course_title,
            content_type=doc.content_type,
            verification_status=doc.verification_status,
            created_at=doc.created_at,
        )
        for doc, course_title in recent_docs_rows.all()
    ]

    failed_jobs_rows = await db.execute(
        select(DocumentProcessingJob, Document.title)
        .join(Document, DocumentProcessingJob.document_id == Document.id)
        .where(
            Document.university_id == university_id,
            DocumentProcessingJob.status == "failed",
        )
        .order_by(DocumentProcessingJob.created_at.desc())
        .limit(8)
    )
    failed_jobs = [
        FailedJobItem(
            job_id=job.id,
            document_id=job.document_id,
            document_title=doc_title,
            error_stage=job.error_stage,
            error_message=job.error_message,
            created_at=job.created_at,
        )
        for job, doc_title in failed_jobs_rows.all()
    ]

    unit_counts = (
        dict(
            (
                await db.execute(
                    select(CourseUnit.course_id, func.count(CourseUnit.id))
                    .where(CourseUnit.course_id.in_(course_ids))
                    .group_by(CourseUnit.course_id)
                )
            ).all()
        )
        if course_ids
        else {}
    )
    topic_counts = (
        dict(
            (
                await db.execute(
                    select(Topic.course_id, func.count(Topic.id))
                    .where(Topic.course_id.in_(course_ids))
                    .group_by(Topic.course_id)
                )
            ).all()
        )
        if course_ids
        else {}
    )
    doc_counts = (
        dict(
            (
                await db.execute(
                    select(Document.course_id, func.count(Document.id))
                    .where(Document.course_id.in_(course_ids), Document.is_deleted.is_(False))
                    .group_by(Document.course_id)
                )
            ).all()
        )
        if course_ids
        else {}
    )
    chunk_counts = (
        dict(
            (
                await db.execute(
                    select(DocumentChunk.course_id, func.count(DocumentChunk.id))
                    .where(
                        DocumentChunk.course_id.in_(course_ids), DocumentChunk.is_active.is_(True)
                    )
                    .group_by(DocumentChunk.course_id)
                )
            ).all()
        )
        if course_ids
        else {}
    )

    course_statuses = [
        CourseProcessingSummary(
            course_id=c.id,
            code=c.code,
            title=c.title,
            is_published=c.is_published,
            unit_count=int(unit_counts.get(c.id, 0)),
            topic_count=int(topic_counts.get(c.id, 0)),
            document_count=int(doc_counts.get(c.id, 0)),
            chunk_count=int(chunk_counts.get(c.id, 0)),
        )
        for c in courses
    ]

    return DashboardSummaryRead(
        total_courses=len(courses),
        published_courses=sum(1 for c in courses if c.is_published),
        total_units=total_units,
        total_topics=total_topics,
        total_indexed_documents=total_docs,
        total_processed_chunks=total_chunks,
        active_students=active_students,
        failed_jobs_count=failed_jobs_count,
        recent_uploads=recent_uploads,
        failed_jobs=failed_jobs,
        course_statuses=course_statuses,
    )
