from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser
from app.models.academic import Course, CourseVersion
from app.models.documents import (
    Document,
    DocumentChunk,
    DocumentProcessingJob,
    DocumentReport,
)
from app.models.users import CourseContributor, CourseEnrollment, User, UserRole
from app.schemas.library import (
    CourseContributorCreate,
    CourseContributorRead,
    CourseEnrollmentCreate,
    CourseEnrollmentRead,
    CourseVersionCreate,
    CourseVersionRead,
    DocumentReportCreate,
    DocumentReportRead,
    DocumentReportResolveRequest,
    VerificationQueueItemRead,
)
from app.services.academic_service import _ensure_course_read_access
from app.services.audit_service import record_audit_log


def _not_found(entity: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "NOT_FOUND", "message": f"{entity} not found"},
    )


async def _ensure_course_admin_or_maintainer(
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
                CourseContributor.permission_level == "maintainer",
            )
        )
        if contrib is not None:
            return course
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "FORBIDDEN",
            "message": "Requires admin or course maintainer privileges",
        },
    )


async def _resolve_target_user(
    db: AsyncSession,
    *,
    university_id: UUID,
    user_id: UUID | None,
    email: str | None,
) -> User:
    if user_id is None and not email:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "MISSING_USER", "message": "Provide either user_id or email"},
        )
    stmt = select(User).options(selectinload(User.roles)).where(User.university_id == university_id)
    if user_id is not None:
        stmt = stmt.where(User.id == user_id)
    else:
        stmt = stmt.where(func.lower(User.email) == email.strip().lower())  # type: ignore[union-attr]
    target = await db.scalar(stmt)
    if target is None:
        raise _not_found("User in university")
    return target


# --- Course Contributors ---


async def list_contributors(
    db: AsyncSession, *, course_id: UUID, user: CurrentUser
) -> list[CourseContributorRead]:
    await _ensure_course_admin_or_maintainer(db, course_id, user)
    rows = (
        await db.execute(
            select(CourseContributor, User)
            .join(User, CourseContributor.user_id == User.id)
            .where(CourseContributor.course_id == course_id)
            .order_by(CourseContributor.created_at.asc())
        )
    ).all()
    return [
        CourseContributorRead(
            id=cc.id,
            course_id=cc.course_id,
            user_id=cc.user_id,
            full_name=u.full_name,
            email=u.email,
            permission_level=cc.permission_level,
            created_at=cc.created_at,
        )
        for cc, u in rows
    ]


async def add_or_update_contributor(
    db: AsyncSession,
    *,
    course_id: UUID,
    actor: CurrentUser,
    payload: CourseContributorCreate,
    ip_address: str | None = None,
) -> CourseContributorRead:
    await _ensure_course_admin_or_maintainer(db, course_id, actor)
    target = await _resolve_target_user(
        db,
        university_id=actor.university_id,
        user_id=payload.user_id,
        email=payload.email,
    )

    if "contributor" not in {r.role for r in target.roles}:
        db.add(UserRole(user_id=target.id, role="contributor", granted_by=actor.id))

    existing = await db.scalar(
        select(CourseContributor).where(
            CourseContributor.course_id == course_id, CourseContributor.user_id == target.id
        )
    )
    if existing is None:
        existing = CourseContributor(
            course_id=course_id,
            user_id=target.id,
            permission_level=payload.permission_level,
            assigned_by=actor.id,
        )
        db.add(existing)
    else:
        existing.permission_level = payload.permission_level
        existing.assigned_by = actor.id

    await record_audit_log(
        db,
        actor_user_id=actor.id,
        action="course.contributor_assigned",
        resource_type="course",
        resource_id=str(course_id),
        metadata={"target_user_id": str(target.id), "permission_level": payload.permission_level},
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(existing)
    return CourseContributorRead(
        id=existing.id,
        course_id=existing.course_id,
        user_id=target.id,
        full_name=target.full_name,
        email=target.email,
        permission_level=existing.permission_level,
        created_at=existing.created_at,
    )


async def remove_contributor(
    db: AsyncSession,
    *,
    course_id: UUID,
    target_user_id: UUID,
    actor: CurrentUser,
    ip_address: str | None = None,
) -> None:
    await _ensure_course_admin_or_maintainer(db, course_id, actor)
    row = await db.scalar(
        select(CourseContributor).where(
            CourseContributor.course_id == course_id,
            CourseContributor.user_id == target_user_id,
        )
    )
    if row is None:
        raise _not_found("Course contributor")
    await db.delete(row)
    await record_audit_log(
        db,
        actor_user_id=actor.id,
        action="course.contributor_removed",
        resource_type="course",
        resource_id=str(course_id),
        metadata={"target_user_id": str(target_user_id)},
        ip_address=ip_address,
    )
    await db.commit()


# --- Course Enrollments (for invite_only & rosters) ---


async def list_enrollments(
    db: AsyncSession, *, course_id: UUID, actor: CurrentUser
) -> list[CourseEnrollmentRead]:
    await _ensure_course_admin_or_maintainer(db, course_id, actor)
    rows = (
        await db.execute(
            select(CourseEnrollment, User)
            .join(User, CourseEnrollment.user_id == User.id)
            .where(CourseEnrollment.course_id == course_id)
            .order_by(CourseEnrollment.enrolled_at.desc())
        )
    ).all()
    return [
        CourseEnrollmentRead(
            id=ce.id,
            course_id=ce.course_id,
            user_id=ce.user_id,
            full_name=u.full_name,
            email=u.email,
            status=ce.status,
            enrolled_at=ce.enrolled_at,
        )
        for ce, u in rows
    ]


async def admin_enroll_student(
    db: AsyncSession,
    *,
    course_id: UUID,
    actor: CurrentUser,
    payload: CourseEnrollmentCreate,
) -> CourseEnrollmentRead:
    await _ensure_course_admin_or_maintainer(db, course_id, actor)
    target = await _resolve_target_user(
        db,
        university_id=actor.university_id,
        user_id=payload.user_id,
        email=payload.email,
    )
    existing = await db.scalar(
        select(CourseEnrollment).where(
            CourseEnrollment.course_id == course_id, CourseEnrollment.user_id == target.id
        )
    )
    if existing is None:
        existing = CourseEnrollment(course_id=course_id, user_id=target.id, status="active")
        db.add(existing)
    else:
        existing.status = "active"
    await db.commit()
    await db.refresh(existing)
    return CourseEnrollmentRead(
        id=existing.id,
        course_id=existing.course_id,
        user_id=target.id,
        full_name=target.full_name,
        email=target.email,
        status=existing.status,
        enrolled_at=existing.enrolled_at,
    )


# --- Course Versions ---


async def list_course_versions(
    db: AsyncSession, *, course_id: UUID, user: CurrentUser
) -> list[CourseVersionRead]:
    await _ensure_course_admin_or_maintainer(db, course_id, user)
    rows = await db.scalars(
        select(CourseVersion)
        .where(CourseVersion.course_id == course_id)
        .order_by(CourseVersion.version_number.desc())
    )
    return [CourseVersionRead.model_validate(r, from_attributes=True) for r in rows]


async def create_course_version(
    db: AsyncSession,
    *,
    course_id: UUID,
    actor: CurrentUser,
    payload: CourseVersionCreate,
    ip_address: str | None = None,
) -> CourseVersionRead:
    course = await _ensure_course_admin_or_maintainer(db, course_id, actor)
    max_num = await db.scalar(
        select(func.coalesce(func.max(CourseVersion.version_number), 0)).where(
            CourseVersion.course_id == course_id
        )
    )
    next_num = int(max_num or 0) + 1
    now = datetime.now(UTC)

    if payload.publish_now:
        await db.execute(
            update(CourseVersion)
            .where(CourseVersion.course_id == course_id, CourseVersion.status == "published")
            .values(status="archived")
        )

    version = CourseVersion(
        course_id=course_id,
        version_number=next_num,
        label=payload.label.strip(),
        status="published" if payload.publish_now else "draft",
        changelog=payload.changelog,
        published_by=actor.id if payload.publish_now else None,
        published_at=now if payload.publish_now else None,
    )
    db.add(version)
    await db.flush()

    if payload.publish_now:
        course.active_version_id = version.id
        course.is_published = True

    await record_audit_log(
        db,
        actor_user_id=actor.id,
        action="course.version_created",
        resource_type="course_version",
        resource_id=str(version.id),
        metadata={
            "course_id": str(course_id),
            "label": version.label,
            "published": payload.publish_now,
        },
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(version)
    return CourseVersionRead.model_validate(version, from_attributes=True)


async def publish_course_version(
    db: AsyncSession,
    *,
    course_id: UUID,
    version_id: UUID,
    actor: CurrentUser,
    ip_address: str | None = None,
) -> CourseVersionRead:
    course = await _ensure_course_admin_or_maintainer(db, course_id, actor)
    version = await db.get(CourseVersion, version_id)
    if version is None or version.course_id != course_id:
        raise _not_found("Course version")

    await db.execute(
        update(CourseVersion)
        .where(CourseVersion.course_id == course_id, CourseVersion.status == "published")
        .values(status="archived")
    )
    version.status = "published"
    version.published_by = actor.id
    version.published_at = datetime.now(UTC)
    course.active_version_id = version.id
    course.is_published = True

    await record_audit_log(
        db,
        actor_user_id=actor.id,
        action="course.version_published",
        resource_type="course_version",
        resource_id=str(version.id),
        metadata={"course_id": str(course_id), "label": version.label},
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(version)
    return CourseVersionRead.model_validate(version, from_attributes=True)


# --- Verification Queue & Document Reports ---


async def list_verification_queue(
    db: AsyncSession, *, user: CurrentUser, course_id: UUID | None = None
) -> list[VerificationQueueItemRead]:
    stmt = (
        select(Document, Course.code, Course.title, User.full_name, User.email)
        .join(Course, Document.course_id == Course.id)
        .outerjoin(User, Document.uploaded_by == User.id)
        .where(
            Document.university_id == user.university_id,
            Document.is_deleted.is_(False),
            Document.visibility == "shared_course",
            Document.verification_status == "pending_review",
        )
    )
    if not user.is_admin:
        maintained_course_ids = select(CourseContributor.course_id).where(
            CourseContributor.user_id == user.id,
            CourseContributor.permission_level == "maintainer",
        )
        stmt = stmt.where(Document.course_id.in_(maintained_course_ids))
    if course_id is not None:
        stmt = stmt.where(Document.course_id == course_id)

    stmt = stmt.order_by(Document.created_at.asc())
    rows = (await db.execute(stmt)).all()
    items: list[VerificationQueueItemRead] = []
    for doc, c_code, c_title, u_name, u_email in rows:
        latest_job = await db.scalar(
            select(DocumentProcessingJob.status)
            .where(DocumentProcessingJob.document_id == doc.id)
            .order_by(DocumentProcessingJob.created_at.desc())
            .limit(1)
        )
        items.append(
            VerificationQueueItemRead(
                document_id=doc.id,
                course_id=doc.course_id,
                course_code=c_code,
                course_title=c_title,
                title=doc.title,
                original_filename=doc.original_filename,
                content_type=doc.content_type,
                attribution_author=doc.attribution_author,
                attribution_source=doc.attribution_source,
                license_type=doc.license_type,
                uploader_name=u_name,
                uploader_email=u_email,
                verification_status=doc.verification_status,
                latest_job_status=latest_job,
                created_at=doc.created_at,
            )
        )
    return items


async def create_document_report(
    db: AsyncSession,
    *,
    doc_id: UUID,
    user: CurrentUser,
    payload: DocumentReportCreate,
    ip_address: str | None = None,
) -> DocumentReportRead:
    doc = await db.get(Document, doc_id)
    if doc is None or doc.is_deleted or doc.visibility != "shared_course":
        raise _not_found("Document")
    course, _ = await _ensure_course_read_access(db, doc.course_id, user)

    existing = await db.scalar(
        select(DocumentReport).where(
            DocumentReport.document_id == doc_id,
            DocumentReport.reported_by == user.id,
            DocumentReport.status == "open",
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ALREADY_REPORTED",
                "message": "You already have an open report for this document",
            },
        )

    report = DocumentReport(
        document_id=doc.id,
        reported_by=user.id,
        reason=payload.reason.strip(),
        details=payload.details,
        status="open",
    )
    db.add(report)
    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="document.reported",
        resource_type="document",
        resource_id=str(doc.id),
        metadata={"reason": report.reason},
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(report)
    return DocumentReportRead(
        id=report.id,
        document_id=doc.id,
        document_title=doc.title,
        course_id=course.id,
        course_code=course.code,
        reported_by=report.reported_by,
        reporter_email=user.email,
        reason=report.reason,
        details=report.details,
        status=report.status,
        resolution_note=report.resolution_note,
        created_at=report.created_at,
        resolved_at=report.resolved_at,
    )


async def list_document_reports(
    db: AsyncSession, *, university_id: UUID, status_filter: str | None = None
) -> list[DocumentReportRead]:
    stmt = (
        select(DocumentReport, Document.title, Document.course_id, Course.code, User.email)
        .join(Document, DocumentReport.document_id == Document.id)
        .join(Course, Document.course_id == Course.id)
        .outerjoin(User, DocumentReport.reported_by == User.id)
        .where(Document.university_id == university_id)
    )
    if status_filter:
        stmt = stmt.where(DocumentReport.status == status_filter)
    stmt = stmt.order_by(DocumentReport.created_at.desc())
    rows = (await db.execute(stmt)).all()
    return [
        DocumentReportRead(
            id=r.id,
            document_id=r.document_id,
            document_title=d_title,
            course_id=cid,
            course_code=c_code,
            reported_by=r.reported_by,
            reporter_email=u_email,
            reason=r.reason,
            details=r.details,
            status=r.status,
            resolution_note=r.resolution_note,
            created_at=r.created_at,
            resolved_at=r.resolved_at,
        )
        for r, d_title, cid, c_code, u_email in rows
    ]


async def resolve_document_report(
    db: AsyncSession,
    *,
    report_id: UUID,
    actor: CurrentUser,
    payload: DocumentReportResolveRequest,
    ip_address: str | None = None,
) -> DocumentReportRead:
    report = await db.get(DocumentReport, report_id)
    if report is None:
        raise _not_found("Document report")
    doc = await db.get(Document, report.document_id)
    if doc is None or doc.university_id != actor.university_id:
        raise _not_found("Document")
    course = await db.get(Course, doc.course_id)
    assert course is not None

    now = datetime.now(UTC)
    report.reviewed_by = actor.id
    report.resolution_note = payload.resolution_note
    report.resolved_at = now

    if payload.action == "remove_document":
        report.status = "resolved"
        doc.verification_status = "removed"
        doc.verified_by = actor.id
        doc.verified_at = now
        await db.execute(
            update(DocumentChunk).where(DocumentChunk.document_id == doc.id).values(is_active=False)
        )
        audit_action = "document.removed_via_report"
    else:
        report.status = "dismissed"
        audit_action = "document_report.dismissed"

    await record_audit_log(
        db,
        actor_user_id=actor.id,
        action=audit_action,
        resource_type="document",
        resource_id=str(doc.id),
        metadata={"report_id": str(report.id), "action": payload.action},
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(report)
    reporter = await db.get(User, report.reported_by) if report.reported_by else None
    return DocumentReportRead(
        id=report.id,
        document_id=doc.id,
        document_title=doc.title,
        course_id=course.id,
        course_code=course.code,
        reported_by=report.reported_by,
        reporter_email=reporter.email if reporter else None,
        reason=report.reason,
        details=report.details,
        status=report.status,
        resolution_note=report.resolution_note,
        created_at=report.created_at,
        resolved_at=report.resolved_at,
    )
