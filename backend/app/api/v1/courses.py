from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_client_ip, get_current_user, require_roles
from app.core.database import get_db
from app.schemas.academic import (
    CourseCreate,
    CourseDetailRead,
    CourseRead,
    CourseRequestCreate,
    CourseRequestReview,
    CourseUnitCreate,
    CourseUnitRead,
    CourseUnitUpdate,
    CourseUpdate,
    ReorderRequest,
)
from app.schemas.common import APIMessage
from app.services import academic_service

router = APIRouter(tags=["Courses & Units"])


@router.get("/courses", response_model=list[CourseRead])
async def list_courses(
    university_id: UUID | None = Query(default=None),
    program_id: UUID | None = Query(default=None),
    branch_id: UUID | None = Query(default=None),
    academic_year_id: UUID | None = Query(default=None),
    semester_id: UUID | None = Query(default=None),
    semester_number: int | None = Query(default=None, ge=1, le=16),
    academic_session: str | None = Query(default=None),
    scope: Literal["my_semester", "my_academic_year", "all_semesters"] | None = Query(default=None),
    search: str | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[CourseRead]:
    return await academic_service.list_courses(
        db,
        user=current_user,
        university_id=university_id,
        program_id=program_id,
        branch_id=branch_id,
        academic_year_id=academic_year_id,
        semester_id=semester_id,
        semester_number=semester_number,
        academic_session=academic_session,
        scope=scope,
        search=search,
    )


@router.post("/courses", response_model=CourseRead, status_code=status.HTTP_201_CREATED)
async def create_course(
    payload: CourseCreate,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> CourseRead:
    return await academic_service.create_course(
        db, user=current_user, payload=payload, ip_address=get_client_ip(request)
    )


@router.get("/courses/requests", response_model=list[CourseRead])
async def list_course_requests(
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> list[CourseRead]:
    return await academic_service.list_course_requests(db, university_id=current_user.university_id)


@router.post("/courses/requests", response_model=CourseRead, status_code=status.HTTP_201_CREATED)
async def request_or_create_course(
    payload: CourseRequestCreate,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> CourseRead:
    return await academic_service.request_or_create_course(
        db, user=current_user, payload=payload, ip_address=get_client_ip(request)
    )


@router.patch("/courses/requests/{course_id}", response_model=CourseRead)
async def review_course_request(
    course_id: UUID,
    payload: CourseRequestReview,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> CourseRead:
    return await academic_service.review_course_request(
        db,
        course_id=course_id,
        actor=current_user,
        action=payload.action,
        ip_address=get_client_ip(request),
    )


@router.get("/courses/{course_id}", response_model=CourseDetailRead)
async def get_course_detail(
    course_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CourseDetailRead:
    return await academic_service.get_course_detail(db, course_id=course_id, user=current_user)


@router.patch("/courses/{course_id}", response_model=CourseRead)
async def update_course(
    course_id: UUID,
    payload: CourseUpdate,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> CourseRead:
    return await academic_service.update_course(
        db,
        course_id=course_id,
        user=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.delete("/courses/{course_id}", response_model=APIMessage)
async def delete_course(
    course_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.delete_course(
        db, course_id=course_id, user=current_user, ip_address=get_client_ip(request)
    )
    return APIMessage(message="Course deleted")


@router.post("/courses/{course_id}/enroll", response_model=APIMessage)
async def enroll_course(
    course_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.enroll_in_course(db, course_id=course_id, user=current_user)
    return APIMessage(message="Enrolled in course")


@router.post(
    "/courses/{course_id}/units",
    response_model=CourseUnitRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_unit(
    course_id: UUID,
    payload: CourseUnitCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> CourseUnitRead:
    return await academic_service.create_unit(
        db, course_id=course_id, user=current_user, payload=payload
    )


@router.patch("/units/{unit_id}", response_model=CourseUnitRead)
async def update_unit(
    unit_id: UUID,
    payload: CourseUnitUpdate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> CourseUnitRead:
    return await academic_service.update_unit(
        db, unit_id=unit_id, user=current_user, payload=payload
    )


@router.delete("/units/{unit_id}", response_model=APIMessage)
async def delete_unit(
    unit_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.delete_unit(db, unit_id=unit_id, user=current_user)
    return APIMessage(message="Unit deleted")


@router.post("/courses/{course_id}/units/reorder", response_model=APIMessage)
async def reorder_units(
    course_id: UUID,
    payload: ReorderRequest,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.reorder_units(
        db, course_id=course_id, user=current_user, ordered_ids=payload.ordered_ids
    )
    return APIMessage(message="Units reordered")
