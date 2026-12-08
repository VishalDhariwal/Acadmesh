from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_client_ip, get_current_user, require_roles
from app.core.database import get_db
from app.schemas.common import APIMessage
from app.schemas.documents import (
    DocumentChunkRead,
    DocumentChunkUpdate,
    DocumentContentType,
    DocumentDetailRead,
    DocumentRead,
    DocumentUpdate,
    DocumentUploadResponse,
    ProcessingJobRead,
)
from app.services import document_service

router = APIRouter(tags=["Documents & Ingestion"])


@router.post(
    "/courses/{course_id}/documents",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    course_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    content_type: DocumentContentType = Form(default="professor_ppt"),
    unit_id: UUID | None = Form(default=None),
    topic_id: UUID | None = Form(default=None),
    instructor_name: str | None = Form(default=None),
    course_section: str | None = Form(default=None),
    attribution_author: str | None = Form(default=None),
    attribution_source: str | None = Form(default=None),
    license_type: str | None = Form(default=None),
    visibility: str = Form(default="shared_course"),
    permission_confirmed: bool = Form(default=True),
    expected_university_id: UUID | None = Form(default=None),
    expected_program_id: UUID | None = Form(default=None),
    expected_semester_id: UUID | None = Form(default=None),
    require_classified_course: bool = Form(default=False),
    classification_confirmed: bool = Form(default=True),
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> DocumentUploadResponse:
    raw_bytes = await file.read()
    return await document_service.upload_course_document(
        db,
        course_id=course_id,
        user=current_user,
        filename=file.filename or "upload.bin",
        raw_bytes=raw_bytes,
        title=title,
        content_type=content_type,
        unit_id=unit_id,
        topic_id=topic_id,
        instructor_name=instructor_name,
        course_section=course_section,
        attribution_author=attribution_author,
        attribution_source=attribution_source,
        license_type=license_type,
        visibility=visibility,
        permission_confirmed=permission_confirmed,
        expected_university_id=expected_university_id,
        expected_program_id=expected_program_id,
        expected_semester_id=expected_semester_id,
        require_classified_course=require_classified_course,
        classification_confirmed=classification_confirmed,
        ip_address=get_client_ip(request),
    )


@router.get("/courses/{course_id}/documents", response_model=list[DocumentRead])
async def list_course_documents(
    course_id: UUID,
    content_type: str | None = Query(default=None),
    verification_status: str | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DocumentRead]:
    return await document_service.list_course_documents(
        db,
        course_id=course_id,
        user=current_user,
        content_type=content_type,
        verification_status=verification_status,
    )


@router.get("/documents/{doc_id}", response_model=DocumentDetailRead)
async def get_document_detail(
    doc_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DocumentDetailRead:
    return await document_service.get_document_detail(db, doc_id=doc_id, user=current_user)


@router.get("/documents/{doc_id}/download")
async def download_document(
    doc_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    doc, raw_bytes = await document_service.download_document_bytes(
        db, doc_id=doc_id, user=current_user
    )
    return Response(
        content=raw_bytes,
        media_type=doc.mime_type,
        headers={"Content-Disposition": f'attachment; filename="{doc.original_filename}"'},
    )


@router.get("/assets/{asset_id}/download")
async def download_asset(
    asset_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    asset, raw_bytes = await document_service.download_asset_bytes(
        db, asset_id=asset_id, user=current_user
    )
    return Response(
        content=raw_bytes, media_type="image/png" if "diagram" in asset.asset_type else "image/jpeg"
    )


@router.patch("/documents/{doc_id}", response_model=DocumentRead)
async def update_document(
    doc_id: UUID,
    payload: DocumentUpdate,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> DocumentRead:
    return await document_service.update_document_metadata(
        db,
        doc_id=doc_id,
        user=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )


@router.delete("/documents/{doc_id}", response_model=APIMessage)
async def delete_document(
    doc_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await document_service.soft_delete_document(
        db, doc_id=doc_id, user=current_user, ip_address=get_client_ip(request)
    )
    return APIMessage(message="Document deleted")


@router.get("/documents/{doc_id}/chunks", response_model=list[DocumentChunkRead])
async def list_document_chunks(
    doc_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> list[DocumentChunkRead]:
    return await document_service.list_document_chunks(db, doc_id=doc_id, user=current_user)


@router.patch("/chunks/{chunk_id}", response_model=DocumentChunkRead)
async def update_chunk(
    chunk_id: UUID,
    payload: DocumentChunkUpdate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> DocumentChunkRead:
    return await document_service.update_chunk_metadata(
        db, chunk_id=chunk_id, user=current_user, payload=payload
    )


@router.post("/documents/{doc_id}/reprocess", response_model=ProcessingJobRead)
async def reprocess_document(
    doc_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> ProcessingJobRead:
    return await document_service.reprocess_document(db, doc_id=doc_id, user=current_user)


@router.get("/ingestion/jobs", response_model=list[ProcessingJobRead])
async def list_ingestion_jobs(
    status_filter: str | None = Query(default=None, alias="status"),
    course_id: UUID | None = Query(default=None),
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> list[ProcessingJobRead]:
    return await document_service.list_ingestion_jobs(
        db, user=current_user, status_filter=status_filter, course_id=course_id
    )


@router.post("/ingestion/jobs/{job_id}/retry", response_model=ProcessingJobRead)
async def retry_ingestion_job(
    job_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> ProcessingJobRead:
    return await document_service.retry_ingestion_job(db, job_id=job_id, user=current_user)
