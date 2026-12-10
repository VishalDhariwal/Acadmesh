from __future__ import annotations

import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import httpx2
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings

from app.local_mcp import create_local_mcp_server
from app.schemas.documents import DocumentContentType
from app.schemas.local_kb import (
    AddToMCPRequest,
    AddToMCPResponse,
    DownloadAllSelectedRequest,
    DownloadAllSelectedResponse,
    InstalledSharedPackageRead,
    LocalCatalogCourseStatusRead,
    LocalCourseCreate,
    LocalCourseRead,
    LocalDocumentRead,
    LocalHealthResponse,
    LocalNoteCreate,
    LocalNoteRead,
    LocalQueryRequest,
    LocalQueryResponse,
    LocalStudentProfileRead,
    LocalStudentProfileUpdate,
    PackageDownloadStatusRead,
    PackageUpdatesCheckResponse,
    PackageUpgradeResponse,
    SelectedMCPCourse,
)
from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageMode,
    StudyOSCatalog,
    VectorEncoding,
)
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.ml.embeddings import (
    ensure_onnx_model_downloaded,
    get_desktop_embedding_provider,
    get_embedding_model_status,
)
from app.services.package_service import (
    build_course_package,
    inspect_and_self_check_package,
)
from app.services.package_sync_service import (
    add_course_to_mcp,
    check_for_package_updates,
    download_all_selected_courses,
    fetch_and_cache_catalog,
    list_local_catalog_with_status,
    upgrade_all_packages,
    upgrade_course_package,
)
from app.services.source_router import execute_local_runtime_retrieval


def create_local_app(
    *,
    kb_dir: str | Path | None = None,
    shared_url: str | None = None,
    shared_token: str | None = None,
    shared_transport: httpx2.AsyncBaseTransport | None = None,
    catalog_url: str | None = None,
    catalog_transport: httpx.AsyncBaseTransport | None = None,
    check_package_model_compatibility: bool = True,
) -> FastAPI:
    """Create the standalone Mode B / Desktop local StudyOS HTTP & MCP server."""
    effective_kb = kb_dir or os.environ.get("STUDYOS_LOCAL_KB_DIR")
    effective_shared_url = shared_url or os.environ.get("STUDYOS_SHARED_URL")
    effective_shared_token = shared_token or os.environ.get("STUDYOS_SHARED_TOKEN")
    effective_catalog_url = catalog_url or os.environ.get("STUDYOS_CATALOG_URL")

    store = LocalKnowledgeStore(kb_dir=effective_kb)
    local_mcp_server = create_local_mcp_server(
        kb_dir=store.kb_dir,
        shared_url=effective_shared_url,
        shared_token=effective_shared_token,
        shared_transport=shared_transport,
    )
    local_mcp_asgi = local_mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with local_mcp_server.session_manager.run():
            yield

    app = FastAPI(
        title="StudyOS Local Mode B",
        version="0.1.0",
        description="Private personal academic knowledge runtime (Mode B)",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(HTTPException)
    async def http_exc_handler(_, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": "HTTP_ERROR", "message": str(exc.detail)}},
        )

    @app.get("/health", response_model=LocalHealthResponse)
    async def health() -> LocalHealthResponse:
        return store.get_health(
            shared_bridge_configured=bool(effective_shared_url and effective_shared_token)
        )

    @app.post("/local/models/ensure")
    async def ensure_local_embedding_model() -> dict[str, object]:
        try:
            return ensure_onnx_model_downloaded()
        except Exception as exc:
            return {
                "status": "failed",
                "error": str(exc),
                "current": get_embedding_model_status(),
            }

    @app.get("/local/profile", response_model=LocalStudentProfileRead)
    async def get_local_profile() -> LocalStudentProfileRead:
        return store.get_student_profile()

    @app.put("/local/profile", response_model=LocalStudentProfileRead)
    async def update_local_profile(
        payload: LocalStudentProfileUpdate,
    ) -> LocalStudentProfileRead:
        return store.save_student_profile(payload)

    @app.get("/local/catalog/tree", response_model=StudyOSCatalog)
    async def get_local_catalog_tree(
        catalog_url_override: str | None = Query(default=None, alias="catalog_url"),
    ) -> StudyOSCatalog:
        return await fetch_and_cache_catalog(
            store,
            catalog_url=catalog_url_override or effective_catalog_url,
            transport=catalog_transport,
        )

    @app.get("/local/catalog", response_model=list[LocalCatalogCourseStatusRead])
    async def get_local_catalog(
        catalog_url_override: str | None = Query(default=None, alias="catalog_url"),
        university_slug: str | None = Query(default=None),
        program_code: str | None = Query(default=None),
        branch_code: str | None = Query(default=None),
        academic_year_label: str | None = Query(default=None),
        semester_number: int | None = Query(default=None, ge=1, le=16),
        academic_session: str | None = Query(default=None),
        query: str | None = Query(default=None),
        use_profile_defaults: bool = Query(default=False),
    ) -> list[LocalCatalogCourseStatusRead]:
        return await list_local_catalog_with_status(
            store,
            catalog_url=catalog_url_override or effective_catalog_url,
            university_slug=university_slug,
            program_code=program_code,
            branch_code=branch_code,
            academic_year_label=academic_year_label,
            semester_number=semester_number,
            academic_session=academic_session,
            query=query,
            use_profile_defaults=use_profile_defaults,
            transport=catalog_transport,
        )

    @app.get("/local/packages", response_model=list[InstalledSharedPackageRead])
    async def list_installed_packages() -> list[InstalledSharedPackageRead]:
        return store.list_installed_packages()

    @app.post(
        "/local/packages/import-file",
        response_model=InstalledSharedPackageRead,
        status_code=status.HTTP_201_CREATED,
    )
    async def import_offline_package_file(
        package_file: UploadFile = File(...),
        select_for_mcp: bool = Form(default=True),
    ) -> InstalledSharedPackageRead:
        raw_bytes = await package_file.read()
        if not raw_bytes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "EMPTY_PACKAGE", "message": "Uploaded .studyos.zip is empty."},
            )
        try:
            return store.install_shared_package(
                raw_bytes,
                select_for_mcp=select_for_mcp,
                check_model_compatibility=check_package_model_compatibility,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "INVALID_PACKAGE", "message": str(exc)},
            ) from exc

    @app.get("/local/mcp-courses", response_model=list[SelectedMCPCourse])
    async def list_selected_mcp_courses() -> list[SelectedMCPCourse]:
        return store.get_selected_courses()

    @app.post("/local/mcp-courses/add", response_model=AddToMCPResponse)
    async def add_to_mcp(payload: AddToMCPRequest) -> AddToMCPResponse:
        try:
            return await add_course_to_mcp(
                store,
                course_id=payload.course_id,
                catalog_url=payload.catalog_url or effective_catalog_url,
                force_redownload=payload.force_redownload,
                check_model_compatibility=check_package_model_compatibility,
                transport=catalog_transport,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "PACKAGE_SYNC_FAILED", "message": str(exc)},
            ) from exc

    @app.post("/local/mcp-courses/download-all", response_model=DownloadAllSelectedResponse)
    async def download_all_selected(
        payload: DownloadAllSelectedRequest,
    ) -> DownloadAllSelectedResponse:
        return await download_all_selected_courses(
            store,
            course_ids=payload.course_ids,
            catalog_url=payload.catalog_url or effective_catalog_url,
            force_redownload=payload.force_redownload,
            check_model_compatibility=check_package_model_compatibility,
            transport=catalog_transport,
        )

    @app.delete("/local/mcp-courses/{course_id}")
    async def remove_from_mcp(
        course_id: UUID,
        delete_package: bool = Query(default=False),
    ) -> dict[str, bool]:
        if delete_package:
            removed = store.remove_installed_package(course_id)
            return {"removed": removed, "package_deleted": removed}
        removed = store.remove_selected_course(course_id)
        return {"removed": removed, "package_deleted": False}

    @app.get("/local/sync-status", response_model=list[PackageDownloadStatusRead])
    async def get_sync_status() -> list[PackageDownloadStatusRead]:
        return store.list_download_statuses()

    @app.get("/local/updates", response_model=PackageUpdatesCheckResponse)
    async def check_updates(
        catalog_url_override: str | None = Query(default=None, alias="catalog_url"),
    ) -> PackageUpdatesCheckResponse:
        return await check_for_package_updates(
            store,
            catalog_url=catalog_url_override or effective_catalog_url,
            transport=catalog_transport,
        )

    @app.post("/local/updates/upgrade-all", response_model=PackageUpgradeResponse)
    async def upgrade_all_installed_packages(
        catalog_url_override: str | None = Query(default=None, alias="catalog_url"),
    ) -> PackageUpgradeResponse:
        return await upgrade_all_packages(
            store,
            catalog_url=catalog_url_override or effective_catalog_url,
            check_model_compatibility=check_package_model_compatibility,
            transport=catalog_transport,
        )

    @app.post("/local/updates/{course_id}", response_model=AddToMCPResponse)
    async def upgrade_single_package(
        course_id: UUID,
        catalog_url_override: str | None = Query(default=None, alias="catalog_url"),
    ) -> AddToMCPResponse:
        return await upgrade_course_package(
            store,
            course_id=course_id,
            catalog_url=catalog_url_override or effective_catalog_url,
            check_model_compatibility=check_package_model_compatibility,
            transport=catalog_transport,
        )

    @app.post(
        "/local/packages/{course_id}/rollback",
        response_model=InstalledSharedPackageRead,
    )
    async def rollback_package(course_id: UUID) -> InstalledSharedPackageRead:
        try:
            return store.rollback_installed_package(course_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "ROLLBACK_UNAVAILABLE", "message": str(exc)},
            ) from exc

    @app.post("/local/contributor/export-package")
    async def contributor_export_package(
        files: list[UploadFile] = File(...),
        university_slug: str = Form(default="example-university"),
        university_name: str = Form(default="Example University"),
        program_code: str = Form(...),
        program_name: str = Form(...),
        branch_code: str | None = Form(default=None),
        branch_name: str | None = Form(default=None),
        academic_year_label: str = Form(...),
        semester_number: int = Form(...),
        course_code: str = Form(...),
        course_title: str = Form(...),
        course_version_label: str = Form(default="v1.0"),
        package_mode: PackageMode = Form(default="processed"),
        vector_encoding: VectorEncoding = Form(default="float16"),
        content_type: DocumentContentType = Form(default="professor_ppt"),
        contributor_name: str | None = Form(default=None),
        self_check_query: str | None = Form(default=None),
    ) -> dict[str, Any]:
        if not files:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "NO_FILES", "message": "Provide at least one document."},
            )
        exports_dir = store.kb_dir / "contributor_exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        out_zip = (
            exports_dir
            / f"{course_code.strip().lower()}-{course_version_label.strip().lower()}.studyos.zip"
        )
        embedder = get_desktop_embedding_provider()
        with tempfile.TemporaryDirectory() as tmp_dir:
            doc_inputs: list[LocalDocumentInput] = []
            for f in files:
                dest = Path(tmp_dir) / Path(f.filename or "document.txt").name
                dest.write_bytes(await f.read())
                doc_inputs.append(
                    LocalDocumentInput(
                        file_path=str(dest),
                        content_type=content_type,
                        instructor_name=contributor_name,
                    )
                )
            manifest = build_course_package(
                classification=PackageAcademicClassification(
                    university_slug=university_slug,
                    university_name=university_name,
                    program_code=program_code,
                    program_name=program_name,
                    branch_code=branch_code,
                    branch_name=branch_name,
                    academic_year_label=academic_year_label,
                    semester_number=semester_number,
                    semester_label=f"Semester {semester_number}",
                    course_code=course_code,
                    course_title=course_title,
                    course_version_label=course_version_label,
                ),
                documents=doc_inputs,
                output_path=out_zip,
                package_mode=package_mode,
                vector_encoding=vector_encoding,
                created_by_name=contributor_name,
                embedder=embedder,
            )
        self_check = inspect_and_self_check_package(
            out_zip,
            query=self_check_query,
            embedder=embedder,
        )
        return {
            "package_id": manifest.package_id,
            "course_code": manifest.academic_classification.course_code,
            "version_label": manifest.academic_classification.course_version_label,
            "output_path": str(out_zip),
            "archive_size_bytes": out_zip.stat().st_size,
            "self_check": self_check.model_dump(mode="json"),
        }

    @app.get("/local/courses", response_model=list[LocalCourseRead])
    async def list_local_courses(
        program: str | None = Query(default=None),
        academic_year: str | None = Query(default=None),
        semester_number: int | None = Query(default=None),
        academic_session: str | None = Query(default=None),
        query: str | None = Query(default=None),
    ) -> list[LocalCourseRead]:
        return store.list_courses(
            program=program,
            academic_year=academic_year,
            semester_number=semester_number,
            academic_session=academic_session,
            query=query,
        )

    @app.post(
        "/local/courses",
        response_model=LocalCourseRead,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_local_course(payload: LocalCourseCreate) -> LocalCourseRead:
        return store.create_or_get_course(payload)

    @app.get("/local/documents", response_model=list[LocalDocumentRead])
    async def list_local_docs(
        course_id: UUID | None = Query(default=None),
    ) -> list[LocalDocumentRead]:
        return store.list_documents(course_id=course_id)

    @app.post(
        "/local/documents",
        response_model=LocalDocumentRead,
        status_code=status.HTTP_201_CREATED,
    )
    async def upload_local_doc(
        file: UploadFile = File(...),
        course_id: UUID | None = Form(default=None),
        course_code: str | None = Form(default=None),
        course_title: str | None = Form(default=None),
        content_type: DocumentContentType = Form(default="lecture_notes"),
        title: str | None = Form(default=None),
        unit_title: str | None = Form(default=None),
        topic_title: str | None = Form(default=None),
    ) -> LocalDocumentRead:
        if course_id is None and not course_code:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "MISSING_COURSE_REFERENCE",
                    "message": "Provide either course_id or course_code when uploading.",
                },
            )
        raw_bytes = await file.read()
        try:
            return store.ingest_document(
                course_id=course_id,
                course_code=course_code,
                course_title=course_title,
                filename=file.filename or "note.txt",
                raw_bytes=raw_bytes,
                content_type=content_type,
                title=title,
                unit_title=unit_title,
                topic_title=topic_title,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "INGESTION_ERROR", "message": str(exc)},
            ) from exc

    @app.get("/local/notes", response_model=list[LocalNoteRead])
    async def list_local_notes(course_id: UUID | None = Query(default=None)) -> list[LocalNoteRead]:
        return store.list_notes(course_id=course_id)

    @app.post(
        "/local/notes",
        response_model=LocalNoteRead,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_local_note(payload: LocalNoteCreate) -> LocalNoteRead:
        return store.create_note(payload)

    @app.delete("/local/notes/{note_id}")
    async def delete_local_note(note_id: UUID) -> dict[str, bool]:
        return {"deleted": store.delete_note(note_id)}

    @app.post("/local/query", response_model=LocalQueryResponse)
    async def query_local(payload: LocalQueryRequest) -> LocalQueryResponse:
        return await execute_local_runtime_retrieval(
            store,
            query=payload.query,
            source=payload.source,
            course_id=payload.course_id,
            course_code=payload.course_code,
            intent=payload.intent,
            content_types=payload.content_types,
            top_k=payload.top_k,
            max_chars=payload.max_chars,
            shared_url=effective_shared_url,
            shared_token=effective_shared_token,
            shared_transport=shared_transport,
        )

    app.mount("/", local_mcp_asgi)
    return app
