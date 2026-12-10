from __future__ import annotations

import json
import time
from typing import Any, Literal
from uuid import UUID

import httpx
import httpx2
from fastapi import HTTPException, status
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.models.academic import Course
from app.schemas.local_kb import LocalCourseRead, LocalQueryRequest, LocalQueryResponse
from app.schemas.retrieval import (
    CitationRead,
    CourseRef,
    KnowledgeSource,
    RetrievalQueryRequest,
    RetrievalQueryResponse,
    RetrievalScoreBreakdown,
    RetrievalTimingRead,
    RetrievedChunkRead,
)
from app.services.academic_service import _ensure_course_read_access
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.retrieval.engine import retrieve_course_material
from app.services.retrieval.fusion import merge_retrieval_chunks
from app.services.retrieval.intent import classify_query_intent

_local_gateway_transport_override: httpx.AsyncBaseTransport | None = None


def set_local_gateway_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Allow integration tests to route local gateway HTTP calls to an in-process ASGI app."""
    global _local_gateway_transport_override
    _local_gateway_transport_override = transport


def build_source_unavailable_exception(
    *,
    unavailable_source: Literal["local", "shared"],
    message: str,
    suggested_action: str,
    status_code: int = status.HTTP_503_SERVICE_UNAVAILABLE,
) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={
            "code": "SOURCE_UNAVAILABLE",
            "unavailable_source": unavailable_source,
            "message": message,
            "suggested_action": suggested_action,
        },
    )


async def probe_and_query_local_gateway(
    *,
    gateway_url: str,
    payload: RetrievalQueryRequest,
    course_code: str | None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LocalQueryResponse:
    """Validate local Mode B HTTP gateway availability and retrieve local knowledge."""
    base = gateway_url.strip().rstrip("/")
    req_body = LocalQueryRequest(
        course_id=None if course_code else payload.course_id,
        course_code=payload.local_course_code or course_code,
        query=payload.query,
        top_k=payload.top_k,
        content_types=payload.content_types,
        source="local",
    )
    active_transport = transport or _local_gateway_transport_override
    try:
        async with httpx.AsyncClient(
            base_url=base,
            transport=active_transport,
            timeout=5.0,
        ) as client:
            health_res = await client.get("/health")
            if health_res.status_code != 200:
                raise build_source_unavailable_exception(
                    unavailable_source="local",
                    message=(
                        f"Configured local StudyOS gateway at '{base}' returned "
                        f"HTTP {health_res.status_code}."
                    ),
                    suggested_action=(
                        "Ensure Mode B is running (`python -m app.cli local-serve`) or switch "
                        "source to 'shared'."
                    ),
                )
            query_res = await client.post("/local/query", json=req_body.model_dump(mode="json"))
            if query_res.status_code != 200:
                raise build_source_unavailable_exception(
                    unavailable_source="local",
                    message=(
                        f"Local StudyOS gateway query failed with HTTP {query_res.status_code}."
                    ),
                    suggested_action=(
                        "Verify local StudyOS Mode B runtime logs or switch source to 'shared'."
                    ),
                )
            return LocalQueryResponse.model_validate(query_res.json())
    except HTTPException:
        raise
    except Exception as exc:
        raise build_source_unavailable_exception(
            unavailable_source="local",
            message=f"Could not reach local StudyOS runtime at '{base}': {exc}",
            suggested_action=(
                "Start your local Mode B runtime (`python -m app.cli local-serve`) or connect your "
                "local StudyOS MCP server (`python -m app.cli local-mcp-stdio`)."
            ),
        ) from exc


async def fetch_local_courses_from_gateway(
    *,
    gateway_url: str,
    program: str | None = None,
    academic_year: str | None = None,
    semester_number: int | None = None,
    academic_session: str | None = None,
    query: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LocalCourseRead]:
    """Fetch local courses from an explicitly configured Mode B HTTP gateway."""
    base = gateway_url.strip().rstrip("/")
    params: dict[str, Any] = {}
    if program:
        params["program"] = program
    if academic_year:
        params["academic_year"] = academic_year
    if semester_number is not None:
        params["semester_number"] = semester_number
    if academic_session:
        params["academic_session"] = academic_session
    if query:
        params["query"] = query
    active_transport = transport or _local_gateway_transport_override
    try:
        async with httpx.AsyncClient(
            base_url=base, transport=active_transport, timeout=5.0
        ) as client:
            res = await client.get("/local/courses", params=params)
            if res.status_code != 200:
                raise build_source_unavailable_exception(
                    unavailable_source="local",
                    message=f"Local StudyOS gateway returned HTTP {res.status_code}.",
                    suggested_action=(
                        "Start Mode B (`python -m app.cli local-serve`) or select 'shared'."
                    ),
                )
            return [LocalCourseRead.model_validate(item) for item in res.json()]
    except HTTPException:
        raise
    except Exception as exc:
        raise build_source_unavailable_exception(
            unavailable_source="local",
            message=f"Local StudyOS runtime at '{base}' is unreachable: {exc}",
            suggested_action=(
                "Start Mode B (`python -m app.cli local-serve`) or switch source to 'shared'."
            ),
        ) from exc


async def execute_remote_source_retrieval(
    db: AsyncSession,
    *,
    user: CurrentUser,
    payload: RetrievalQueryRequest,
    allow_unverified: bool = False,
    header_local_gateway_url: str | None = None,
    local_transport: httpx.AsyncBaseTransport | None = None,
) -> RetrievalQueryResponse:
    """Execute explicit shared/local/both retrieval from central StudyOS server without faking."""
    gateway_url = (payload.local_gateway_url or header_local_gateway_url or "").strip() or None

    if payload.source == "shared":
        return await retrieve_course_material(
            db, user=user, payload=payload, allow_unverified=allow_unverified
        )

    if gateway_url is None:
        raise build_source_unavailable_exception(
            unavailable_source="local",
            message=(
                f"Knowledge source '{payload.source}' requires a connected local StudyOS "
                "Mode B runtime or MCP server. A remote server cannot access laptop files directly."
            ),
            suggested_action=(
                "Start local Mode B (`python -m app.cli local-serve --port 8765`), pass "
                "local_gateway_url / X-StudyOS-Local-Gateway, or connect your AI client to "
                "`python -m app.cli local-mcp-stdio`."
            ),
        )

    course_row = await db.get(Course, payload.course_id)
    course_code = payload.local_course_code or (course_row.code if course_row else None)

    if payload.source == "local":
        t0 = time.perf_counter()
        local_res = await probe_and_query_local_gateway(
            gateway_url=gateway_url,
            payload=payload,
            course_code=course_code,
            transport=local_transport,
        )
        detected_intent, intent_conf = classify_query_intent(
            payload.query, explicit_intent=payload.intent
        )
        elapsed = round((time.perf_counter() - t0) * 1000, 2)
        return RetrievalQueryResponse(
            course_id=payload.course_id,
            query=payload.query,
            detected_intent=detected_intent,
            intent_confidence=intent_conf,
            mode=payload.mode,
            source="local",
            sources_searched=["local"],
            reranked=False,
            truncated_by_budget=False,
            total_returned=local_res.total_returned,
            topic_context=None,
            results=local_res.results,
            timing=RetrievalTimingRead(
                embed_ms=0.0,
                vector_ms=elapsed,
                fts_ms=0.0,
                rerank_ms=0.0,
                total_ms=elapsed,
                cache_hit=False,
            ),
        )

    # source == "both": validate & execute BOTH sources and preserve distinct provenance
    await _ensure_course_read_access(db, payload.course_id, user)
    local_res = await probe_and_query_local_gateway(
        gateway_url=gateway_url,
        payload=payload,
        course_code=course_code,
        transport=local_transport,
    )
    shared_res = await retrieve_course_material(
        db, user=user, payload=payload, allow_unverified=allow_unverified
    )
    merged, truncated = merge_retrieval_chunks(
        shared_chunks=shared_res.results,
        local_chunks=local_res.results,
        top_k=payload.top_k,
        max_chars=payload.max_chars,
    )
    return RetrievalQueryResponse(
        course_id=shared_res.course_id,
        query=payload.query,
        detected_intent=shared_res.detected_intent,
        intent_confidence=shared_res.intent_confidence,
        mode=shared_res.mode,
        source="both",
        sources_searched=["shared", "local"],
        reranked=shared_res.reranked,
        truncated_by_budget=truncated or shared_res.truncated_by_budget,
        total_returned=len(merged),
        topic_context=shared_res.topic_context,
        results=merged,
        timing=shared_res.timing,
    )


def _extract_mcp_json(call_result: Any) -> dict[str, Any]:
    structured = getattr(call_result, "structured_content", None) or getattr(
        call_result, "structuredContent", None
    )
    if structured and isinstance(structured, dict):
        return structured
    text_parts = [
        getattr(blk, "text", "")
        for blk in getattr(call_result, "content", [])
        if getattr(blk, "text", None)
    ]
    return json.loads("\n".join(text_parts))


async def query_shared_from_local_bridge(
    *,
    shared_url: str,
    shared_token: str,
    query: str,
    course_id: UUID | None = None,
    course_code: str | None = None,
    intent: str | None = None,
    content_types: list[str] | None = None,
    top_k: int = 6,
    max_chars: int = 10000,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> list[RetrievedChunkRead]:
    """Query central shared StudyOS MCP/REST endpoint from a local Mode B runtime."""
    base = shared_url.strip().rstrip("/")
    headers = {"Authorization": f"Bearer {shared_token.strip()}"}
    try:
        async with httpx2.AsyncClient(
            base_url=base,
            headers=headers,
            transport=transport,
            timeout=8.0,
        ) as http_client:
            # Prefer Streamable HTTP MCP endpoint for stu_live_ / OAuth tokens
            mcp_url = f"{base}/mcp" if not base.endswith("/mcp") else base
            async with streamable_http_client(mcp_url, http_client=http_client) as (
                read_stream,
                write_stream,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    target_cid = str(course_id) if course_id else None
                    if target_cid is None and course_code:
                        listed = _extract_mcp_json(
                            await session.call_tool(
                                "list_courses",
                                {"query": course_code, "scope": "all_semesters"},
                            )
                        )
                        for c in listed.get("courses", []):
                            if str(c.get("code", "")).upper() == course_code.strip().upper():
                                target_cid = str(c["id"])
                                break
                    if target_cid is None:
                        return []
                    search_args: dict[str, Any] = {
                        "course_id": target_cid,
                        "query": query,
                        "top_k": top_k,
                        "max_chars": max_chars,
                        "source": "shared",
                    }
                    if intent:
                        search_args["intent"] = intent
                    if content_types:
                        search_args["content_types"] = content_types
                    payload = _extract_mcp_json(
                        await session.call_tool("search_course_material", search_args)
                    )
                    if "error" in payload:
                        err = payload["error"]
                        raise build_source_unavailable_exception(
                            unavailable_source="shared",
                            message=str(err.get("message", "Shared MCP error")),
                            suggested_action=str(
                                err.get("suggested_action")
                                or "Check shared StudyOS credentials and course access."
                            ),
                        )
                    converted: list[RetrievedChunkRead] = []
                    for item in payload.get("results", []):
                        cit = item["citation"]
                        c_uuid = UUID(str(cit["course"]["id"]))
                        converted.append(
                            RetrievedChunkRead(
                                chunk_id=UUID(str(item["chunk_id"])),
                                text=str(item["text"]),
                                pedagogical_type=str(item.get("pedagogical_type", "concept")),
                                token_count=max(1, len(str(item["text"]).split())),
                                knowledge_source="shared",
                                is_adjacent_expansion=bool(
                                    item.get("is_adjacent_expansion", False)
                                ),
                                citation=CitationRead(
                                    chunk_id=UUID(str(cit["chunk_id"])),
                                    document_id=UUID(str(cit["document_id"])),
                                    document_title=str(cit["document_title"]),
                                    content_type=str(cit["content_type"]),
                                    attribution_author=cit.get("attribution_author"),
                                    course=CourseRef(
                                        id=c_uuid,
                                        code=str(cit["course"]["code"]),
                                        title=str(cit["course"]["title"]),
                                    ),
                                    page_number=cit.get("page_number"),
                                    slide_number=cit.get("slide_number"),
                                    lecture_number=cit.get("lecture_number"),
                                    heading_path=cit.get("heading_path"),
                                    asset_ids=list(cit.get("asset_ids", [])),
                                    knowledge_source="shared",
                                    source_origin="shared_university_library",
                                    contributor_name=cit.get("contributor_name")
                                    or cit.get("attribution_author"),
                                ),
                                scores=RetrievalScoreBreakdown(
                                    rrf_score=float(item.get("score", 0.0)),
                                    final_score=float(item.get("score", 0.0)),
                                ),
                            )
                        )
                    return converted
    except HTTPException:
        raise
    except Exception as exc:
        raise build_source_unavailable_exception(
            unavailable_source="shared",
            message=f"Could not reach shared StudyOS server at '{base}': {exc}",
            suggested_action=(
                "Verify --shared-url, --shared-token, and network connectivity, "
                "or switch source to 'local'."
            ),
        ) from exc


async def execute_local_runtime_retrieval(
    store: LocalKnowledgeStore,
    *,
    query: str,
    source: KnowledgeSource = "local",
    course_id: UUID | None = None,
    course_code: str | None = None,
    intent: str | None = None,
    content_types: list[str] | None = None,
    top_k: int = 6,
    max_chars: int = 10000,
    shared_url: str | None = None,
    shared_token: str | None = None,
    shared_transport: httpx2.AsyncBaseTransport | None = None,
    use_selected_scope: bool = True,
) -> LocalQueryResponse:
    """Execute explicit local/shared/both retrieval across SQLite packages and remote bridges."""
    if source == "local":
        return store.query(
            query=query,
            course_id=course_id,
            course_code=course_code,
            content_types=content_types,
            top_k=top_k,
            max_chars=max_chars,
            intent=intent,
            source_scope="local",
            use_selected_scope=use_selected_scope,
        )

    has_local_packages = store.has_installed_packages()
    has_shared_bridge = bool(shared_url and shared_token)

    if not has_local_packages and not has_shared_bridge:
        raise build_source_unavailable_exception(
            unavailable_source="shared",
            message=(
                f"Requested source '{source}' requires downloaded course packages or connection "
                "to the central shared university StudyOS server."
            ),
            suggested_action=(
                "Download shared course packages with Add to MCP, configure --shared-url and "
                "--shared-token, or query private local knowledge with source='local'."
            ),
        )

    # Prefer local installed shared course packages (Desktop-First offline-capable retrieval!)
    target_shared_installed = False
    if has_local_packages:
        if course_id is not None or course_code is not None:
            target_shared_installed = (
                store.resolve_shared_package(course_id=course_id, course_code=course_code)
                is not None
            )
        else:
            target_shared_installed = True

    if target_shared_installed or not has_shared_bridge:
        return store.query(
            query=query,
            course_id=course_id,
            course_code=course_code,
            content_types=content_types,
            top_k=top_k,
            max_chars=max_chars,
            intent=intent,
            source_scope=source,
            use_selected_scope=use_selected_scope,
        )

    # Fall back cleanly to Mode C central shared HTTP/MCP bridge if course isn't downloaded locally
    local_course = store.resolve_course(course_id=course_id, course_code=course_code)
    effective_code = course_code or (
        str(local_course["code"]) if local_course is not None else None
    )
    shared_target_cid = None if local_course is not None else course_id

    shared_chunks = await query_shared_from_local_bridge(
        shared_url=shared_url or "",
        shared_token=shared_token or "",
        query=query,
        course_id=shared_target_cid,
        course_code=effective_code,
        intent=intent,
        content_types=content_types,
        top_k=top_k,
        max_chars=max_chars,
        transport=shared_transport,
    )

    if source == "shared":
        return LocalQueryResponse(
            course_id=course_id,
            course_code=effective_code,
            query=query,
            source="shared",
            sources_searched=["shared"],
            total_returned=len(shared_chunks),
            results=shared_chunks,
        )

    local_res = store.query(
        query=query,
        course_id=UUID(str(local_course["id"])) if local_course is not None else course_id,
        course_code=effective_code,
        content_types=content_types,
        top_k=top_k,
        max_chars=max_chars,
        intent=intent,
        source_scope="local",
        use_selected_scope=use_selected_scope,
    )
    merged, _ = merge_retrieval_chunks(
        shared_chunks=shared_chunks,
        local_chunks=local_res.results,
        top_k=top_k,
        max_chars=max_chars,
    )
    return LocalQueryResponse(
        course_id=course_id or local_res.course_id,
        course_code=effective_code,
        query=query,
        source="both",
        sources_searched=["shared", "local"],
        total_returned=len(merged),
        results=merged,
    )
