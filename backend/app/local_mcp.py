from __future__ import annotations

from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import httpx2
from mcp.server.mcpserver import MCPServer

from app.schemas.local_kb import LocalNoteCreate
from app.schemas.retrieval import KnowledgeSource
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.source_router import (
    build_source_unavailable_exception,
    execute_local_runtime_retrieval,
)


def _format_local_mcp_result(res: Any) -> dict[str, Any]:
    return {
        "course_id": str(res.course_id) if res.course_id else None,
        "course_code": res.course_code,
        "query": res.query,
        "source": res.source,
        "sources_searched": list(res.sources_searched),
        "total_returned": res.total_returned,
        "results": [
            {
                "chunk_id": str(item.chunk_id),
                "knowledge_source": item.knowledge_source,
                "text": item.text,
                "pedagogical_type": item.pedagogical_type,
                "score": item.scores.final_score,
                "citation": item.citation.model_dump(mode="json"),
            }
            for item in res.results
        ],
    }


def create_local_mcp_server(
    *,
    kb_dir: str | Path | None = None,
    shared_url: str | None = None,
    shared_token: str | None = None,
    shared_transport: httpx2.AsyncBaseTransport | None = None,
) -> MCPServer:
    """Create Mode B standalone local StudyOS MCP server (stdio or local Streamable HTTP)."""
    store = LocalKnowledgeStore(kb_dir=kb_dir)
    server = MCPServer(
        name="StudyOS Local Mode B",
        title="StudyOS — Personal Local Knowledge MCP",
        description=(
            "Private Mode B local academic knowledge server storing student notes, PDFs, "
            "and local embeddings privately, with optional Mode C shared server bridging."
        ),
        version="0.1.0",
    )

    @server.tool(
        description=(
            "List local personal courses (and optionally shared courses when bridged) "
            "filtered by program, academic_year, semester, academic_session, or query."
        )
    )
    async def list_courses(
        university: str | None = None,
        program: str | None = None,
        academic_year: str | None = None,
        semester: int | None = None,
        academic_session: str | None = None,
        query: str | None = None,
        source: KnowledgeSource = "local",
    ) -> dict[str, Any]:
        del university
        try:
            if source in {"shared", "both"} and (not shared_url or not shared_token):
                raise build_source_unavailable_exception(
                    unavailable_source="shared",
                    message=(
                        f"Source '{source}' requires shared university server configuration "
                        "(--shared-url and --shared-token)."
                    ),
                    suggested_action="Use source='local' or configure shared bridge credentials.",
                )
            local_items = store.list_courses(
                program=program,
                academic_year=academic_year,
                semester_number=semester,
                academic_session=academic_session,
                query=query,
            )
            return {
                "source": source,
                "sources_searched": ["local"],
                "total": len(local_items),
                "courses": [
                    {
                        "id": str(c.id),
                        "code": c.code,
                        "title": c.title,
                        "program": c.program_name,
                        "academic_year": c.academic_year_label,
                        "semester": c.semester_label,
                        "academic_session": c.academic_session,
                        "knowledge_source": "local",
                        "document_count": c.document_count,
                        "note_count": c.note_count,
                        "chunk_count": c.chunk_count,
                    }
                    for c in local_items
                ],
            }
        except Exception as exc:
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict):
                return {"error": detail}
            return {"error": {"code": "LOCAL_MCP_ERROR", "message": str(exc)}}

    @server.tool(
        description=(
            "Search academic materials across explicit source ('local', 'shared', or 'both') "
            "with distinct provenance per result."
        )
    )
    async def search_course_material(
        query: str,
        course_id: str | None = None,
        course_code: str | None = None,
        source: KnowledgeSource = "local",
        content_types: list[str] | None = None,
        top_k: int = 6,
    ) -> dict[str, Any]:
        try:
            parsed_cid = UUID(course_id.strip()) if course_id else None
            res = await execute_local_runtime_retrieval(
                store,
                query=query,
                source=source,
                course_id=parsed_cid,
                course_code=course_code,
                content_types=content_types,
                top_k=max(1, min(top_k, 12)),
                shared_url=shared_url,
                shared_token=shared_token,
                shared_transport=shared_transport,
            )
            return _format_local_mcp_result(res)
        except Exception as exc:
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict):
                return {"error": detail}
            return {"error": {"code": "LOCAL_MCP_ERROR", "message": str(exc)}}

    @server.tool(
        description=(
            "Save a private personal study note directly into Mode B local storage (never "
            "published to shared university servers)."
        )
    )
    async def save_personal_note(
        course_code: str,
        title: str,
        content_md: str,
        unit_title: str | None = None,
        topic_title: str | None = None,
    ) -> dict[str, Any]:
        note = store.create_note(
            LocalNoteCreate(
                course_code=course_code,
                title=title,
                content_md=content_md,
                unit_title=unit_title,
                topic_title=topic_title,
            )
        )
        return note.model_dump(mode="json")

    @server.tool(description="List personal private study notes stored in local Mode B storage.")
    async def list_personal_notes(course_code: str | None = None) -> dict[str, Any]:
        course_row = store.resolve_course(course_code=course_code) if course_code else None
        cid = UUID(str(course_row["id"])) if course_row is not None else None
        notes = store.list_notes(course_id=cid)
        return {
            "source": cast_source_literal("local"),
            "notes": [n.model_dump(mode="json") for n in notes],
        }

    return server


def cast_source_literal(val: Literal["local"]) -> str:
    return val
