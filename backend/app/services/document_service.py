from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.models.academic import (
    AcademicProgram,
    AcademicYear,
    Course,
    CourseUnit,
    Semester,
    Subtopic,
    Topic,
)
from app.models.documents import (
    Document,
    DocumentAsset,
    DocumentChunk,
    DocumentProcessingJob,
    DocumentVersion,
)
from app.models.users import CourseContributor
from app.schemas.documents import (
    DocumentAssetRead,
    DocumentChunkRead,
    DocumentChunkUpdate,
    DocumentDetailRead,
    DocumentRead,
    DocumentUpdate,
    DocumentUploadResponse,
    ProcessingJobRead,
)
from app.services.academic_service import _ensure_course_read_access
from app.services.audit_service import record_audit_log
from app.services.ingestion.validator import validate_uploaded_file
from app.services.storage.base import get_storage_backend


def _not_found(entity: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "NOT_FOUND", "message": f"{entity} not found"},
    )


async def _ensure_upload_permission(
    db: AsyncSession, course_id: UUID, user: CurrentUser
) -> tuple[Course, bool]:
    """Verify upload permission and return (course, auto_approve)."""
    course = await db.get(Course, course_id)
    if course is None or course.university_id != user.university_id:
        raise _not_found("Course")
    if user.is_admin:
        return course, True
    if user.has_any_role("contributor"):
        contrib = await db.scalar(
            select(CourseContributor).where(
                CourseContributor.course_id == course_id,
                CourseContributor.user_id == user.id,
            )
        )
        if contrib is not None:
            return course, contrib.permission_level == "maintainer"
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "FORBIDDEN", "message": "Course upload requires contributor or admin role"},
    )


async def _ensure_doc_manage_permission(db: AsyncSession, doc: Document, user: CurrentUser) -> bool:
    """Return True if user can verify/approve documents; raises 403 if cannot edit."""
    if doc.university_id != user.university_id or doc.is_deleted:
        raise _not_found("Document")
    if user.is_admin:
        return True
    if user.has_any_role("contributor"):
        contrib = await db.scalar(
            select(CourseContributor).where(
                CourseContributor.course_id == doc.course_id,
                CourseContributor.user_id == user.id,
            )
        )
        if contrib is not None and (
            contrib.permission_level in {"editor", "maintainer"} or doc.uploaded_by == user.id
        ):
            return contrib.permission_level == "maintainer"
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "FORBIDDEN", "message": "Insufficient permissions for this document"},
    )


def _job_to_read(
    job: DocumentProcessingJob,
    *,
    document_title: str | None = None,
    course_id: UUID | None = None,
) -> ProcessingJobRead:
    return ProcessingJobRead(
        id=job.id,
        document_id=job.document_id,
        document_version_id=job.document_version_id,
        document_title=document_title,
        course_id=course_id,
        status=job.status,
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        error_stage=job.error_stage,
        error_message=job.error_message,
        metrics_json=job.metrics_json,
        started_at=job.started_at,
        completed_at=job.completed_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


async def _doc_to_read(db: AsyncSession, doc: Document) -> DocumentRead:
    latest_job = await db.scalar(
        select(DocumentProcessingJob)
        .where(DocumentProcessingJob.document_id == doc.id)
        .order_by(DocumentProcessingJob.created_at.desc())
        .limit(1)
    )
    chunk_count = int(
        await db.scalar(
            select(func.count(DocumentChunk.id)).where(
                DocumentChunk.document_id == doc.id, DocumentChunk.is_active.is_(True)
            )
        )
        or 0
    )
    asset_count = int(
        await db.scalar(
            select(func.count(DocumentAsset.id)).where(DocumentAsset.document_id == doc.id)
        )
        or 0
    )

    course = await db.get(Course, doc.course_id)
    program = (
        await db.get(AcademicProgram, course.program_id) if course and course.program_id else None
    )
    semester = await db.get(Semester, course.semester_id) if course and course.semester_id else None
    acad_year = (
        await db.get(AcademicYear, semester.academic_year_id)
        if semester and semester.academic_year_id
        else None
    )

    return DocumentRead(
        id=doc.id,
        university_id=doc.university_id,
        course_id=doc.course_id,
        course_code=course.code if course else None,
        course_title=course.title if course else None,
        program_id=course.program_id if course else None,
        program_name=program.name if program else None,
        academic_year_id=semester.academic_year_id if semester else None,
        academic_year_label=acad_year.label if acad_year else None,
        semester_id=course.semester_id if course else None,
        semester_label=semester.label if semester else None,
        semester_number=semester.number if semester else None,
        academic_session=course.academic_session if course else None,
        unit_id=doc.unit_id,
        topic_id=doc.topic_id,
        uploaded_by=doc.uploaded_by,
        title=doc.title,
        original_filename=doc.original_filename,
        mime_type=doc.mime_type,
        file_extension=doc.file_extension,
        file_size_bytes=doc.file_size_bytes,
        sha256_hash=doc.sha256_hash,
        content_type=doc.content_type,
        instructor_name=doc.instructor_name,
        course_section=doc.course_section,
        attribution_author=doc.attribution_author,
        attribution_source=doc.attribution_source,
        license_type=doc.license_type,
        visibility=doc.visibility,
        verification_status=doc.verification_status,
        storage_backend=doc.storage_backend,
        latest_job_status=latest_job.status if latest_job else None,
        chunk_count=chunk_count,
        asset_count=asset_count,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


async def upload_course_document(
    db: AsyncSession,
    *,
    course_id: UUID,
    user: CurrentUser,
    filename: str,
    raw_bytes: bytes,
    title: str | None,
    content_type: str,
    unit_id: UUID | None = None,
    topic_id: UUID | None = None,
    instructor_name: str | None = None,
    course_section: str | None = None,
    attribution_author: str | None = None,
    attribution_source: str | None = None,
    license_type: str | None = None,
    visibility: str = "shared_course",
    permission_confirmed: bool = True,
    expected_university_id: UUID | None = None,
    expected_program_id: UUID | None = None,
    expected_semester_id: UUID | None = None,
    require_classified_course: bool = False,
    classification_confirmed: bool = True,
    ip_address: str | None = None,
) -> DocumentUploadResponse:
    """Stage 1: Validate upload & classification, detect duplicates, store file, enqueue job."""
    course, auto_approve = await _ensure_upload_permission(db, course_id, user)

    if not classification_confirmed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "CLASSIFICATION_CONFIRMATION_REQUIRED",
                "message": "Confirm university, program, semester, and course before upload",
            },
        )
    if expected_university_id is not None and expected_university_id != course.university_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CLASSIFICATION_CONFLICT",
                "message": "Selected course does not belong to the specified university",
            },
        )
    if expected_program_id is not None and expected_program_id != course.program_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CLASSIFICATION_CONFLICT",
                "message": "Selected course does not match the specified academic program",
            },
        )
    if expected_semester_id is not None and expected_semester_id != course.semester_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CLASSIFICATION_CONFLICT",
                "message": "Selected course does not match the specified semester",
            },
        )
    if require_classified_course and (course.program_id is None or course.semester_id is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "COURSE_CLASSIFICATION_REQUIRED",
                "message": (
                    "Course must be assigned to an academic program and semester before "
                    "uploading materials"
                ),
            },
        )

    if visibility not in {"shared_course", "private_personal"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "INVALID_VISIBILITY", "message": "Invalid document visibility"},
        )
    if visibility == "shared_course" and not permission_confirmed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "PERMISSION_CONFIRMATION_REQUIRED",
                "message": "Sharing course material requires confirming permission to share",
            },
        )
    # Never auto-publish private personal uploads
    effective_auto_approve = auto_approve and visibility == "shared_course"

    if unit_id is not None:
        unit = await db.get(CourseUnit, unit_id)
        if unit is None or unit.course_id != course.id:
            raise _not_found("Unit in this course")
    if topic_id is not None:
        topic = await db.get(Topic, topic_id)
        if topic is None or topic.course_id != course.id:
            raise _not_found("Topic in this course")

    validated = validate_uploaded_file(filename=filename, raw_bytes=raw_bytes)

    existing_doc = await db.scalar(
        select(Document).where(
            Document.course_id == course.id,
            Document.sha256_hash == validated.sha256_hash,
            Document.is_deleted.is_(False),
            Document.visibility == "shared_course",
        )
    )
    if existing_doc is not None:
        latest_job = await db.scalar(
            select(DocumentProcessingJob)
            .where(DocumentProcessingJob.document_id == existing_doc.id)
            .order_by(DocumentProcessingJob.created_at.desc())
            .limit(1)
        )
        return DocumentUploadResponse(
            duplicate=True,
            message="Identical document already exists in this course; skipping reprocessing.",
            document=await _doc_to_read(db, existing_doc),
            job=(
                _job_to_read(
                    latest_job, document_title=existing_doc.title, course_id=existing_doc.course_id
                )
                if latest_job
                else None
            ),
        )

    storage = get_storage_backend()
    clean_title = (title or filename.rsplit(".", 1)[0]).strip() or filename
    doc = Document(
        university_id=course.university_id,
        course_id=course.id,
        unit_id=unit_id,
        topic_id=topic_id,
        uploaded_by=user.id,
        title=clean_title,
        original_filename=filename,
        mime_type=validated.mime_type,
        file_extension=validated.extension,
        file_size_bytes=validated.size_bytes,
        sha256_hash=validated.sha256_hash,
        content_type=content_type,
        instructor_name=instructor_name.strip() if instructor_name else None,
        course_section=course_section.strip() if course_section else None,
        attribution_author=attribution_author,
        attribution_source=attribution_source,
        license_type=license_type,
        visibility=visibility,
        verification_status="approved" if effective_auto_approve else "pending_review",
        verified_by=user.id if effective_auto_approve else None,
        verified_at=datetime.now(UTC) if effective_auto_approve else None,
        storage_backend=storage.backend_name,
        storage_key="",
    )
    db.add(doc)
    await db.flush()

    storage_key = (
        f"courses/{course.id}/{doc.id}/v1/{validated.sha256_hash[:16]}.{validated.extension}"
    )
    await storage.put(
        db,
        storage_key=storage_key,
        data=validated.raw_bytes,
        mime_type=validated.mime_type,
    )
    doc.storage_key = storage_key

    version = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        sha256_hash=validated.sha256_hash,
        file_size_bytes=validated.size_bytes,
        storage_backend=storage.backend_name,
        storage_key=storage_key,
        course_version_id=course.active_version_id,
        uploaded_by=user.id,
    )
    db.add(version)
    await db.flush()
    doc.current_version_id = version.id

    job = DocumentProcessingJob(
        document_id=doc.id,
        document_version_id=version.id,
        status="queued",
        attempt_count=0,
        max_attempts=3,
    )
    db.add(job)

    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="document.uploaded",
        resource_type="document",
        resource_id=str(doc.id),
        metadata={
            "course_id": str(course.id),
            "program_id": str(course.program_id) if course.program_id else None,
            "semester_id": str(course.semester_id) if course.semester_id else None,
            "filename": filename,
            "content_type": content_type,
        },
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(doc)
    await db.refresh(job)

    return DocumentUploadResponse(
        duplicate=False,
        message="Document uploaded and queued for processing.",
        document=await _doc_to_read(db, doc),
        job=_job_to_read(job, document_title=doc.title, course_id=doc.course_id),
    )


async def _can_view_unverified_course_docs(
    db: AsyncSession, course_id: UUID, user: CurrentUser
) -> bool:
    if user.is_admin:
        return True
    if user.has_any_role("contributor"):
        contrib = await db.scalar(
            select(CourseContributor).where(
                CourseContributor.course_id == course_id,
                CourseContributor.user_id == user.id,
            )
        )
        return contrib is not None
    return False


async def list_course_documents(
    db: AsyncSession,
    *,
    course_id: UUID,
    user: CurrentUser,
    content_type: str | None = None,
    verification_status: str | None = None,
) -> list[DocumentRead]:
    await _ensure_course_read_access(db, course_id, user)
    can_view_unverified = await _can_view_unverified_course_docs(db, course_id, user)
    stmt = select(Document).where(
        Document.course_id == course_id,
        Document.is_deleted.is_(False),
        (Document.visibility == "shared_course") | (Document.uploaded_by == user.id),
    )
    if not can_view_unverified:
        stmt = stmt.where(
            Document.verification_status == "approved",
            Document.visibility == "shared_course",
        )
    if content_type:
        stmt = stmt.where(Document.content_type == content_type)
    if verification_status:
        stmt = stmt.where(Document.verification_status == verification_status)

    stmt = stmt.order_by(Document.created_at.desc())
    docs = list(await db.scalars(stmt))
    return [await _doc_to_read(db, d) for d in docs]


async def get_document_detail(
    db: AsyncSession, *, doc_id: UUID, user: CurrentUser
) -> DocumentDetailRead:
    doc = await db.get(Document, doc_id)
    if doc is None or doc.is_deleted:
        raise _not_found("Document")
    await _ensure_course_read_access(db, doc.course_id, user)
    if doc.visibility == "private_personal" and doc.uploaded_by != user.id:
        raise _not_found("Document")
    if (
        doc.verification_status != "approved"
        and doc.uploaded_by != user.id
        and not await _can_view_unverified_course_docs(db, doc.course_id, user)
    ):
        raise _not_found("Document")

    base = await _doc_to_read(db, doc)
    latest_job = await db.scalar(
        select(DocumentProcessingJob)
        .where(DocumentProcessingJob.document_id == doc.id)
        .order_by(DocumentProcessingJob.created_at.desc())
        .limit(1)
    )
    assets = list(
        await db.scalars(
            select(DocumentAsset)
            .where(DocumentAsset.document_id == doc.id)
            .order_by(
                DocumentAsset.page_number.asc().nulls_last(),
                DocumentAsset.slide_number.asc().nulls_last(),
            )
        )
    )
    return DocumentDetailRead(
        **base.model_dump(),
        latest_job=(
            _job_to_read(latest_job, document_title=doc.title, course_id=doc.course_id)
            if latest_job
            else None
        ),
        assets=[DocumentAssetRead.model_validate(a, from_attributes=True) for a in assets],
    )


async def download_document_bytes(
    db: AsyncSession, *, doc_id: UUID, user: CurrentUser
) -> tuple[Document, bytes]:
    doc = await db.get(Document, doc_id)
    if doc is None or doc.is_deleted:
        raise _not_found("Document")
    await _ensure_course_read_access(db, doc.course_id, user)
    if doc.visibility == "private_personal" and doc.uploaded_by != user.id:
        raise _not_found("Document")
    if (
        doc.verification_status != "approved"
        and doc.uploaded_by != user.id
        and not await _can_view_unverified_course_docs(db, doc.course_id, user)
    ):
        raise _not_found("Document")

    if doc.storage_backend == "package_processed":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "ORIGINAL_FILE_NOT_INCLUDED",
                "message": (
                    "This document was imported from a processed StudyOS course package "
                    "without original binary files."
                ),
            },
        )

    storage = get_storage_backend(doc.storage_backend)
    raw_bytes = await storage.get_bytes(db, storage_key=doc.storage_key)
    return doc, raw_bytes


async def download_asset_bytes(
    db: AsyncSession, *, asset_id: UUID, user: CurrentUser
) -> tuple[DocumentAsset, bytes]:
    asset = await db.get(DocumentAsset, asset_id)
    if asset is None:
        raise _not_found("Document asset")
    doc = await db.get(Document, asset.document_id)
    if doc is None or doc.is_deleted:
        raise _not_found("Document")
    await _ensure_course_read_access(db, doc.course_id, user)
    storage = get_storage_backend(asset.storage_backend)
    raw_bytes = await storage.get_bytes(db, storage_key=asset.storage_key)
    return asset, raw_bytes


async def update_document_metadata(
    db: AsyncSession,
    *,
    doc_id: UUID,
    user: CurrentUser,
    payload: DocumentUpdate,
    ip_address: str | None = None,
) -> DocumentRead:
    doc = await db.get(Document, doc_id)
    if doc is None:
        raise _not_found("Document")
    can_verify = await _ensure_doc_manage_permission(db, doc, user)

    if payload.verification_status is not None:
        if doc.visibility == "private_personal" and payload.verification_status == "approved":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "PRIVATE_DOCUMENT_NOT_PUBLISHABLE",
                    "message": (
                        "Personal private uploads cannot be auto-published to shared courses"
                    ),
                },
            )
        if not can_verify:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "FORBIDDEN",
                    "message": "Only admins or course maintainers can verify documents",
                },
            )
        doc.verification_status = payload.verification_status
        doc.verified_by = user.id
        doc.verified_at = datetime.now(UTC)

    if payload.unit_id is not None:
        unit = await db.get(CourseUnit, payload.unit_id)
        if unit is None or unit.course_id != doc.course_id:
            raise _not_found("Unit in this course")
        doc.unit_id = payload.unit_id
    if payload.topic_id is not None:
        topic = await db.get(Topic, payload.topic_id)
        if topic is None or topic.course_id != doc.course_id:
            raise _not_found("Topic in this course")
        doc.topic_id = payload.topic_id

    for field in (
        "title",
        "content_type",
        "instructor_name",
        "course_section",
        "attribution_author",
        "attribution_source",
        "license_type",
    ):
        val = getattr(payload, field)
        if val is not None:
            setattr(doc, field, val.strip() if isinstance(val, str) else val)

    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="document.updated",
        resource_type="document",
        resource_id=str(doc.id),
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(doc)
    return await _doc_to_read(db, doc)


async def soft_delete_document(
    db: AsyncSession, *, doc_id: UUID, user: CurrentUser, ip_address: str | None = None
) -> None:
    doc = await db.get(Document, doc_id)
    if doc is None:
        raise _not_found("Document")
    await _ensure_doc_manage_permission(db, doc, user)

    doc.is_deleted = True
    await db.execute(
        update(DocumentChunk).where(DocumentChunk.document_id == doc.id).values(is_active=False)
    )
    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="document.deleted",
        resource_type="document",
        resource_id=str(doc.id),
        ip_address=ip_address,
    )
    await db.commit()


async def list_document_chunks(
    db: AsyncSession, *, doc_id: UUID, user: CurrentUser
) -> list[DocumentChunkRead]:
    doc = await db.get(Document, doc_id)
    if doc is None or doc.is_deleted:
        raise _not_found("Document")
    await _ensure_doc_manage_permission(db, doc, user)

    rows = await db.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == doc.id, DocumentChunk.is_active.is_(True))
        .order_by(DocumentChunk.sequence_number.asc())
    )
    return [DocumentChunkRead.model_validate(c, from_attributes=True) for c in rows]


async def update_chunk_metadata(
    db: AsyncSession,
    *,
    chunk_id: UUID,
    user: CurrentUser,
    payload: DocumentChunkUpdate,
) -> DocumentChunkRead:
    chunk = await db.get(DocumentChunk, chunk_id)
    if chunk is None or not chunk.is_active:
        raise _not_found("Chunk")
    doc = await db.get(Document, chunk.document_id)
    if doc is None:
        raise _not_found("Document")
    await _ensure_doc_manage_permission(db, doc, user)

    if payload.unit_id is not None:
        unit = await db.get(CourseUnit, payload.unit_id)
        if unit is None or unit.course_id != chunk.course_id:
            raise _not_found("Unit in this course")
        chunk.unit_id = payload.unit_id
    if payload.topic_id is not None:
        topic = await db.get(Topic, payload.topic_id)
        if topic is None or topic.course_id != chunk.course_id:
            raise _not_found("Topic in this course")
        chunk.topic_id = payload.topic_id
    if payload.subtopic_id is not None:
        st = await db.get(Subtopic, payload.subtopic_id)
        if st is None:
            raise _not_found("Subtopic")
        chunk.subtopic_id = payload.subtopic_id
    if payload.pedagogical_type is not None:
        chunk.pedagogical_type = payload.pedagogical_type

    await db.commit()
    await db.refresh(chunk)
    return DocumentChunkRead.model_validate(chunk, from_attributes=True)


async def reprocess_document(
    db: AsyncSession, *, doc_id: UUID, user: CurrentUser
) -> ProcessingJobRead:
    doc = await db.get(Document, doc_id)
    if doc is None:
        raise _not_found("Document")
    await _ensure_doc_manage_permission(db, doc, user)
    version_id = doc.current_version_id
    if version_id is None:
        latest_ver = await db.scalar(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == doc.id)
            .order_by(DocumentVersion.version_number.desc())
            .limit(1)
        )
        if latest_ver is None:
            raise _not_found("Document version")
        version_id = latest_ver.id

    job = DocumentProcessingJob(
        document_id=doc.id,
        document_version_id=version_id,
        status="queued",
        attempt_count=0,
        max_attempts=3,
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return _job_to_read(job, document_title=doc.title, course_id=doc.course_id)


async def list_ingestion_jobs(
    db: AsyncSession,
    *,
    user: CurrentUser,
    status_filter: str | None = None,
    course_id: UUID | None = None,
) -> list[ProcessingJobRead]:
    stmt = (
        select(DocumentProcessingJob, Document.title, Document.course_id)
        .join(Document, DocumentProcessingJob.document_id == Document.id)
        .where(Document.university_id == user.university_id, Document.is_deleted.is_(False))
    )
    if not user.is_admin:
        contrib_ids = select(CourseContributor.course_id).where(
            CourseContributor.user_id == user.id
        )
        stmt = stmt.where(Document.course_id.in_(contrib_ids))
    if status_filter:
        stmt = stmt.where(DocumentProcessingJob.status == status_filter)
    if course_id:
        stmt = stmt.where(Document.course_id == course_id)

    stmt = stmt.order_by(DocumentProcessingJob.created_at.desc()).limit(100)
    rows = (await db.execute(stmt)).all()
    return [_job_to_read(job, document_title=title, course_id=cid) for job, title, cid in rows]


async def retry_ingestion_job(
    db: AsyncSession, *, job_id: UUID, user: CurrentUser
) -> ProcessingJobRead:
    job = await db.get(DocumentProcessingJob, job_id)
    if job is None:
        raise _not_found("Ingestion job")
    doc = await db.get(Document, job.document_id)
    if doc is None:
        raise _not_found("Document")
    await _ensure_doc_manage_permission(db, doc, user)

    if job.status not in {"failed", "uploaded"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "INVALID_JOB_STATE",
                "message": f"Cannot retry job in status '{job.status}'",
            },
        )

    job.status = "queued"
    job.error_stage = None
    job.error_message = None
    job.locked_by = None
    job.locked_at = None
    if job.attempt_count >= job.max_attempts:
        job.max_attempts = job.attempt_count + 1
    await db.commit()
    await db.refresh(job)
    return _job_to_read(job, document_title=doc.title, course_id=doc.course_id)
