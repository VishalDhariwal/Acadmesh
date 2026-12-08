from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_client_ip, get_current_user, require_roles
from app.core.database import get_db
from app.schemas.common import APIMessage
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
from app.services import library_service

router = APIRouter(tags=["Shared Knowledge Library"])


@router.get("/courses/{course_id}/contributors", response_model=list[CourseContributorRead])
async def list_course_contributors(
    course_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> list[CourseContributorRead]:
    return await library_service.list_contributors(db, course_id=course_id, user=current_user)


@router.post(
    "/courses/{course_id}/contributors",
    response_model=CourseContributorRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_course_contributor(
    course_id: UUID,
    payload: CourseContributorCreate,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> CourseContributorRead:
    return await library_service.add_or_update_contributor(
        db,
        course_id=course_id,
        actor=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.delete("/courses/{course_id}/contributors/{user_id}", response_model=APIMessage)
async def delete_course_contributor(
    course_id: UUID,
    user_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await library_service.remove_contributor(
        db,
        course_id=course_id,
        target_user_id=user_id,
        actor=current_user,
        ip_address=get_client_ip(request),
    )
    return APIMessage(message="Contributor removed from course")


@router.get("/courses/{course_id}/enrollments", response_model=list[CourseEnrollmentRead])
async def list_course_enrollments(
    course_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> list[CourseEnrollmentRead]:
    return await library_service.list_enrollments(db, course_id=course_id, actor=current_user)


@router.post(
    "/courses/{course_id}/enrollments",
    response_model=CourseEnrollmentRead,
    status_code=status.HTTP_201_CREATED,
)
async def admin_enroll_student(
    course_id: UUID,
    payload: CourseEnrollmentCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> CourseEnrollmentRead:
    return await library_service.admin_enroll_student(
        db, course_id=course_id, actor=current_user, payload=payload
    )


@router.get("/courses/{course_id}/versions", response_model=list[CourseVersionRead])
async def list_course_versions(
    course_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> list[CourseVersionRead]:
    return await library_service.list_course_versions(db, course_id=course_id, user=current_user)


@router.post(
    "/courses/{course_id}/versions",
    response_model=CourseVersionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_course_version(
    course_id: UUID,
    payload: CourseVersionCreate,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> CourseVersionRead:
    return await library_service.create_course_version(
        db,
        course_id=course_id,
        actor=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.post("/courses/{course_id}/versions/{version_id}/publish", response_model=CourseVersionRead)
async def publish_course_version(
    course_id: UUID,
    version_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> CourseVersionRead:
    return await library_service.publish_course_version(
        db,
        course_id=course_id,
        version_id=version_id,
        actor=current_user,
        ip_address=get_client_ip(request),
    )


@router.get("/library/review-queue", response_model=list[VerificationQueueItemRead])
async def get_review_queue(
    course_id: UUID | None = Query(default=None),
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> list[VerificationQueueItemRead]:
    return await library_service.list_verification_queue(db, user=current_user, course_id=course_id)


@router.post(
    "/documents/{doc_id}/reports",
    response_model=DocumentReportRead,
    status_code=status.HTTP_201_CREATED,
)
async def report_document(
    doc_id: UUID,
    payload: DocumentReportCreate,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DocumentReportRead:
    return await library_service.create_document_report(
        db,
        doc_id=doc_id,
        user=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.get("/admin/reports", response_model=list[DocumentReportRead])
async def list_reports(
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> list[DocumentReportRead]:
    return await library_service.list_document_reports(
        db, university_id=current_user.university_id, status_filter=status_filter
    )


@router.patch("/admin/reports/{report_id}", response_model=DocumentReportRead)
async def resolve_report(
    report_id: UUID,
    payload: DocumentReportResolveRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> DocumentReportRead:
    return await library_service.resolve_document_report(
        db,
        report_id=report_id,
        actor=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )
