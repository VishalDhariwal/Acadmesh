from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import httpx2
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings

from app.local_mcp import create_local_mcp_server
from app.schemas.documents import DocumentContentType
from app.schemas.local_kb import (
    LocalCourseCreate,
    LocalCourseRead,
    LocalDocumentRead,
    LocalHealthResponse,
    LocalNoteCreate,
    LocalNoteRead,
    LocalQueryRequest,
    LocalQueryResponse,
)
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.source_router import execute_local_runtime_retrieval


def create_local_app(
    *,
    kb_dir: str | Path | None = None,
    shared_url: str | None = None,
    shared_token: str | None = None,
    shared_transport: httpx2.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Create the standalone Mode B local StudyOS HTTP & MCP server."""
    effective_kb = kb_dir or os.environ.get("STUDYOS_LOCAL_KB_DIR")
    effective_shared_url = shared_url or os.environ.get("STUDYOS_SHARED_URL")
    effective_shared_token = shared_token or os.environ.get("STUDYOS_SHARED_TOKEN")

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
        course_code: str = Form(...),
        course_title: str | None = Form(default=None),
        content_type: DocumentContentType = Form(default="lecture_notes"),
        title: str | None = Form(default=None),
        unit_title: str | None = Form(default=None),
        topic_title: str | None = Form(default=None),
    ) -> LocalDocumentRead:
        raw_bytes = await file.read()
        return store.ingest_document(
            course_code=course_code,
            course_title=course_title,
            filename=file.filename or "note.txt",
            raw_bytes=raw_bytes,
            content_type=content_type,
            title=title,
            unit_title=unit_title,
            topic_title=topic_title,
        )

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
            content_types=payload.content_types,
            top_k=payload.top_k,
            shared_url=effective_shared_url,
            shared_token=effective_shared_token,
            shared_transport=shared_transport,
        )

    app.mount("/", local_mcp_asgi)
    return app
