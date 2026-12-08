from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_client_ip, require_roles
from app.core.config import get_settings
from app.core.database import get_db
from app.schemas.packages import PackageImportResponse, PackageValidationResponse
from app.services import package_service

router = APIRouter(prefix="/packages", tags=["Course Packages"])


async def _read_package_bytes(package_file: UploadFile) -> bytes:
    settings = get_settings()
    max_bytes = int(settings.max_upload_mb) * 4 * 1024 * 1024
    raw = await package_file.read()
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "EMPTY_PACKAGE", "message": "Uploaded package archive is empty."},
        )
    if len(raw) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail={
                "code": "PACKAGE_TOO_LARGE",
                "message": f"Course package exceeds limit of {settings.max_upload_mb * 4} MB.",
            },
        )
    return raw


@router.post("/validate", response_model=PackageValidationResponse)
async def validate_package(
    package_file: UploadFile = File(...),
    target_course_id: UUID | None = Form(default=None),
    create_course_if_missing: bool = Form(default=False),
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> PackageValidationResponse:
    raw = await _read_package_bytes(package_file)
    return await package_service.validate_course_package_bytes(
        db,
        package_bytes=raw,
        user=current_user,
        target_course_id=target_course_id,
        create_course_if_missing=create_course_if_missing,
    )


@router.post(
    "/import",
    response_model=PackageImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_package(
    request: Request,
    package_file: UploadFile = File(...),
    target_course_id: UUID | None = Form(default=None),
    create_course_if_missing: bool = Form(default=False),
    publish_now: bool = Form(default=True),
    version_label: str | None = Form(default=None),
    changelog: str | None = Form(default=None),
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> PackageImportResponse:
    raw = await _read_package_bytes(package_file)
    return await package_service.import_course_package_bytes(
        db,
        package_bytes=raw,
        user=current_user,
        target_course_id=target_course_id,
        create_course_if_missing=create_course_if_missing,
        publish_now=publish_now,
        version_label=version_label,
        changelog=changelog,
        ip_address=get_client_ip(request),
    )
