from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.core.database import get_db
from app.models.academic import University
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
    SemesterCreate,
    SemesterRead,
    SemesterUpdate,
    UniversityRead,
    UniversityUpdate,
)
from app.schemas.common import APIMessage
from app.services import academic_service, auth_service

router = APIRouter(tags=["University & Academic Structure"])


@router.get("/university", response_model=UniversityRead)
async def get_university(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UniversityRead:
    uni = await db.get(University, current_user.university_id)
    if uni is None:
        uni = await auth_service.ensure_default_university(db)
    return UniversityRead.model_validate(uni, from_attributes=True)


@router.patch("/university", response_model=UniversityRead)
async def patch_university(
    payload: UniversityUpdate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> UniversityRead:
    uni = await db.get(University, current_user.university_id)
    if uni is None:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": "University not found"}
        )
    return await academic_service.update_university(
        db, university=uni, payload=payload, actor_user_id=current_user.id
    )


@router.get("/programs", response_model=list[AcademicProgramRead])
async def list_programs(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[AcademicProgramRead]:
    return await academic_service.list_programs(db, current_user.university_id)


@router.post("/programs", response_model=AcademicProgramRead, status_code=status.HTTP_201_CREATED)
async def create_program(
    payload: AcademicProgramCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> AcademicProgramRead:
    return await academic_service.create_program(db, current_user.university_id, payload)


@router.patch("/programs/{program_id}", response_model=AcademicProgramRead)
async def update_program(
    program_id: UUID,
    payload: AcademicProgramUpdate,
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> AcademicProgramRead:
    return await academic_service.update_program(db, program_id, payload)


@router.delete("/programs/{program_id}", response_model=APIMessage)
async def delete_program(
    program_id: UUID,
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.delete_program(db, program_id)
    return APIMessage(message="Academic program deleted")


@router.get("/branches", response_model=list[AcademicBranchRead])
async def list_branches(
    program_id: UUID | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[AcademicBranchRead]:
    return await academic_service.list_branches(db, current_user.university_id, program_id)


@router.post("/branches", response_model=AcademicBranchRead, status_code=status.HTTP_201_CREATED)
async def create_branch(
    payload: AcademicBranchCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> AcademicBranchRead:
    return await academic_service.create_branch(db, current_user.university_id, payload)


@router.patch("/branches/{branch_id}", response_model=AcademicBranchRead)
async def update_branch(
    branch_id: UUID,
    payload: AcademicBranchUpdate,
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> AcademicBranchRead:
    return await academic_service.update_branch(db, branch_id, payload)


@router.delete("/branches/{branch_id}", response_model=APIMessage)
async def delete_branch(
    branch_id: UUID,
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.delete_branch(db, branch_id)
    return APIMessage(message="Academic branch deleted")


@router.get("/academic-years", response_model=list[AcademicYearRead])
async def list_academic_years(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[AcademicYearRead]:
    return await academic_service.list_academic_years(db, current_user.university_id)


@router.post(
    "/academic-years", response_model=AcademicYearRead, status_code=status.HTTP_201_CREATED
)
async def create_academic_year(
    payload: AcademicYearCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> AcademicYearRead:
    return await academic_service.create_academic_year(db, current_user.university_id, payload)


@router.patch("/academic-years/{year_id}", response_model=AcademicYearRead)
async def update_academic_year(
    year_id: UUID,
    payload: AcademicYearUpdate,
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> AcademicYearRead:
    return await academic_service.update_academic_year(db, year_id, payload)


@router.get("/semesters", response_model=list[SemesterRead])
async def list_semesters(
    program_id: UUID | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SemesterRead]:
    return await academic_service.list_semesters(db, current_user.university_id, program_id)


@router.post("/semesters", response_model=SemesterRead, status_code=status.HTTP_201_CREATED)
async def create_semester(
    payload: SemesterCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> SemesterRead:
    return await academic_service.create_semester(db, current_user.university_id, payload)


@router.patch("/semesters/{semester_id}", response_model=SemesterRead)
async def update_semester(
    semester_id: UUID,
    payload: SemesterUpdate,
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> SemesterRead:
    return await academic_service.update_semester(db, semester_id, payload)
