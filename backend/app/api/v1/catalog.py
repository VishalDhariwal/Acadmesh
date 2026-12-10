from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.packages import StudyOSCatalog
from app.services import catalog_service

router = APIRouter(prefix="/catalog", tags=["Public Academic Catalog"])


@router.get("", response_model=StudyOSCatalog)
async def get_public_catalog(
    university_slug: str | None = Query(default=None),
    program_code: str | None = Query(default=None),
    branch_code: str | None = Query(default=None),
    academic_year_label: str | None = Query(default=None),
    semester_number: int | None = Query(default=None, ge=1, le=16),
    academic_session: str | None = Query(default=None),
    query: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> StudyOSCatalog:
    catalog = await catalog_service.build_live_catalog_from_db(db)
    if any(
        val is not None
        for val in (
            university_slug,
            program_code,
            branch_code,
            academic_year_label,
            semester_number,
            academic_session,
            query,
        )
    ):
        filtered = catalog_service.filter_catalog_courses(
            catalog,
            university_slug=university_slug,
            program_code=program_code,
            branch_code=branch_code,
            academic_year_label=academic_year_label,
            semester_number=semester_number,
            academic_session=academic_session,
            query=query,
        )
        return catalog.model_copy(update={"courses": filtered})
    return catalog


@router.get("/courses/{course_id}/package")
async def download_public_course_package(
    course_id: UUID,
    range_header: str | None = Header(default=None, alias="Range"),
    if_none_match: str | None = Header(default=None, alias="If-None-Match"),
    db: AsyncSession = Depends(get_db),
) -> Response:
    course, zip_path, archive_sha = await catalog_service.get_public_course_package_for_download(
        db, course_id=course_id
    )
    return catalog_service.build_ranged_package_response(
        file_path=zip_path,
        archive_sha256=archive_sha,
        download_filename=f"{course.code.lower()}.studyos.zip",
        range_header=range_header,
        if_none_match=if_none_match,
    )
