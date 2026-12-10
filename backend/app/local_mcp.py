from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import httpx2
from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer

from app.schemas.local_kb import LocalNoteCreate
from app.schemas.retrieval import KnowledgeSource
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.retrieval.intent import classify_query_intent
from app.services.source_router import (
    build_source_unavailable_exception,
    execute_local_runtime_retrieval,
)


def _mcp_err(
    code: str,
    message: str,
    suggested_action: str | None = None,
    unavailable_source: str | None = None,
) -> dict[str, Any]:
    err: dict[str, Any] = {
        "code": code,
        "message": message,
        "suggested_action": suggested_action,
    }
    if unavailable_source is not None:
        err["unavailable_source"] = unavailable_source
    return {"error": err}


def _parse_uuid(value: str, field_name: str) -> UUID:
    try:
        return UUID(value.strip())
    except Exception as exc:
        raise ValueError(f"Invalid UUID for '{field_name}': {value}") from exc


def _local_mcp_guarded(fn: Callable[..., Awaitable[dict[str, Any]]]):
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return await fn(*args, **kwargs)
        except HTTPException as exc:
            if isinstance(exc.detail, dict):
                return {"error": exc.detail}
            return _mcp_err("LOCAL_MCP_ERROR", str(exc.detail))
        except ValueError as exc:
            return _mcp_err("VALIDATION_ERROR", str(exc))
        except Exception as exc:
            return _mcp_err("LOCAL_MCP_ERROR", str(exc))

    return wrapper


def _format_local_mcp_result(
    res: Any, *, max_chars: int = 10000, detected_intent: str | None = None
) -> dict[str, Any]:
    selected_results: list[dict[str, Any]] = []
    used_chars = 0
    truncated = False
    for item in res.results:
        item_text = str(item.text)
        if selected_results and used_chars + len(item_text) > max_chars:
            truncated = True
            break
        selected_results.append(
            {
                "chunk_id": str(item.chunk_id),
                "knowledge_source": item.knowledge_source,
                "text": item_text,
                "pedagogical_type": item.pedagogical_type,
                "score": item.scores.final_score,
                "citation": item.citation.model_dump(mode="json"),
            }
        )
        used_chars += len(item_text)

    return {
        "course_id": str(res.course_id) if res.course_id else None,
        "course_code": res.course_code,
        "query": res.query,
        "detected_intent": detected_intent,
        "source": res.source,
        "sources_searched": list(res.sources_searched),
        "truncated_by_budget": truncated,
        "total_returned": len(selected_results),
        "results": selected_results,
    }


def create_local_mcp_server(
    *,
    kb_dir: str | Path | None = None,
    shared_url: str | None = None,
    shared_token: str | None = None,
    shared_transport: httpx2.AsyncBaseTransport | None = None,
) -> MCPServer:
    """Create Desktop-First / Mode B local StudyOS MCP server with full 18-tool parity."""
    store = LocalKnowledgeStore(kb_dir=kb_dir)
    server = MCPServer(
        name="StudyOS Local Mode B",
        title="StudyOS — Academic Knowledge Local MCP",
        description=(
            "Local-first academic knowledge MCP server searching downloaded university course "
            "packages and private personal notes/PDFs with strict source provenance."
        ),
        version="0.2.0",
    )

    def _default_source(explicit: KnowledgeSource | None) -> KnowledgeSource:
        if explicit is not None:
            return explicit
        if store.has_installed_packages() or (shared_url and shared_token):
            return "both"
        return "local"

    async def _run_retrieval(
        *,
        query: str,
        course_id: str | None,
        course_code: str | None,
        source: KnowledgeSource | None,
        intent: str | None,
        content_types: list[str] | None,
        top_k: int,
        max_chars: int,
    ) -> dict[str, Any]:
        parsed_cid = _parse_uuid(course_id, "course_id") if course_id else None
        effective_source = _default_source(source)
        bounded_chars = max(1000, min(max_chars, 20000))
        res = await execute_local_runtime_retrieval(
            store,
            query=query,
            source=effective_source,
            course_id=parsed_cid,
            course_code=course_code,
            intent=intent,
            content_types=content_types,
            top_k=max(1, min(top_k, 15)),
            max_chars=bounded_chars,
            shared_url=shared_url,
            shared_token=shared_token,
            shared_transport=shared_transport,
        )
        detected, _ = classify_query_intent(query, explicit_intent=intent)
        return _format_local_mcp_result(
            res, max_chars=bounded_chars, detected_intent=detected
        )

    # --- A. Course Discovery ---

    @server.tool(
        description=(
            "List downloaded university courses and/or private local courses filtered by "
            "program, branch, academic_year, semester, academic_session, or query."
        )
    )
    @_local_mcp_guarded
    async def list_courses(
        university: str | None = None,
        program: str | None = None,
        branch: str | None = None,
        academic_year: str | None = None,
        semester: int | None = None,
        academic_session: str | None = None,
        query: str | None = None,
        source: KnowledgeSource | None = None,
    ) -> dict[str, Any]:
        del university
        effective_source = _default_source(source)
        has_local_pkgs = store.has_installed_packages()
        has_bridge = bool(shared_url and shared_token)

        if effective_source in {"shared", "both"} and not has_local_pkgs and not has_bridge:
            raise build_source_unavailable_exception(
                unavailable_source="shared",
                message=(
                    f"Source '{effective_source}' requires downloaded shared course packages "
                    "or shared server configuration (--shared-url and --shared-token)."
                ),
                suggested_action=(
                    "Add courses to MCP in StudyOS Desktop, configure shared bridge credentials, "
                    "or use source='local'."
                ),
            )

        if effective_source == "local":
            local_items = store.list_courses(
                program=program,
                branch=branch,
                academic_year=academic_year,
                semester_number=semester,
                academic_session=academic_session,
                query=query,
            )
            return {
                "source": "local",
                "sources_searched": ["local"],
                "total": len(local_items),
                "courses": [
                    {
                        "id": str(c.id),
                        "code": c.code,
                        "title": c.title,
                        "program": c.program_name,
                        "branch": c.branch_code,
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

        unified = store.list_unified_courses(
            program=program,
            branch=branch,
            academic_year=academic_year,
            semester_number=semester,
            academic_session=academic_session,
            query=query,
        )
        if effective_source == "shared":
            unified = [c for c in unified if bool(c.get("shared_package_installed"))]
        return {
            "source": effective_source,
            "sources_searched": ["shared"] if effective_source == "shared" else ["shared", "local"],
            "total": len(unified),
            "courses": unified,
        }

    @server.tool(
        description="Get detailed metadata, content types, and units summary for a course."
    )
    @_local_mcp_guarded
    async def get_course_details(course_id: str) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        detail = store.get_local_course_details(cid)
        if detail is None:
            return _mcp_err("NOT_FOUND", "Course not found in local StudyOS store.")
        return detail

    @server.tool(
        description=(
            "Get the ordered curriculum outline (Units -> Topics -> optional Subtopics) "
            "for a downloaded or local course."
        )
    )
    @_local_mcp_guarded
    async def get_course_outline(course_id: str, include_subtopics: bool = False) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        outline = store.get_local_course_outline(cid, include_subtopics=include_subtopics)
        if outline is None:
            return _mcp_err("NOT_FOUND", "Course not found in local StudyOS store.")
        return outline

    # --- B. Academic Structure ---

    @server.tool(description="Get topics, subtopics, and details for a specific unit.")
    @_local_mcp_guarded
    async def get_unit_outline(course_id: str, unit_id: str) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        uid = _parse_uuid(unit_id, "unit_id")
        unit_out = store.get_local_unit_outline(cid, uid)
        if unit_out is None:
            return _mcp_err("NOT_FOUND", "Unit not found in this local course.")
        return unit_out

    @server.tool(
        description=(
            "Get detailed outline, subtopics, material types, and source documents for a topic."
        )
    )
    @_local_mcp_guarded
    async def get_topic_outline(course_id: str, topic_id: str) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        tid = _parse_uuid(topic_id, "topic_id")
        topic_out = store.get_local_topic_outline(cid, tid)
        if topic_out is None:
            return _mcp_err("NOT_FOUND", "Topic not found in this local course.")
        return topic_out

    @server.tool(
        description=(
            "Get prerequisite topics required before studying a given topic, including "
            "the student's local completion status."
        )
    )
    @_local_mcp_guarded
    async def get_topic_prerequisites(
        course_id: str, topic_id: str, recursive_depth: int = 1
    ) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        tid = _parse_uuid(topic_id, "topic_id")
        prereqs = store.get_local_topic_prerequisites(
            cid, tid, recursive_depth=recursive_depth
        )
        if prereqs is None:
            return _mcp_err("NOT_FOUND", "Topic not found in this local course.")
        return prereqs

    # --- C. Intent-Routed Retrieval (Auto-Scoped to Selected MCP Courses) ---

    @server.tool(
        description=(
            "Search academic materials across selected courses ('shared', 'local', or 'both') "
            "with distinct provenance per chunk. Omit course_id/course_code to search all active "
            "selected MCP courses."
        )
    )
    @_local_mcp_guarded
    async def search_course_material(
        query: str,
        course_id: str | None = None,
        course_code: str | None = None,
        intent: str | None = None,
        source: KnowledgeSource | None = None,
        content_types: list[str] | None = None,
        top_k: int = 6,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        return await _run_retrieval(
            query=query,
            course_id=course_id,
            course_code=course_code,
            source=source,
            intent=intent,
            content_types=content_types,
            top_k=top_k,
            max_chars=max_chars,
        )

    @server.tool(
        description=(
            "Retrieve conceptual explanations and definitions across selected courses "
            "with strict source citations."
        )
    )
    @_local_mcp_guarded
    async def get_concept(
        concept_query: str,
        course_id: str | None = None,
        course_code: str | None = None,
        source: KnowledgeSource | None = None,
        top_k: int = 5,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        return await _run_retrieval(
            query=concept_query,
            course_id=course_id,
            course_code=course_code,
            source=source,
            intent="learn_concept",
            content_types=None,
            top_k=top_k,
            max_chars=max_chars,
        )

    @server.tool(
        description=(
            "Retrieve formulas, theorems, identities, and step-by-step derivations "
            "across selected courses with citations."
        )
    )
    @_local_mcp_guarded
    async def get_formula_and_derivation(
        query: str,
        course_id: str | None = None,
        course_code: str | None = None,
        include_derivation: bool = True,
        source: KnowledgeSource | None = None,
        top_k: int = 5,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        return await _run_retrieval(
            query=query,
            course_id=course_id,
            course_code=course_code,
            source=source,
            intent="learn_derivation" if include_derivation else "learn_formula",
            content_types=None,
            top_k=top_k,
            max_chars=max_chars,
        )

    @server.tool(
        description="Retrieve worked examples and solved numericals with source citations."
    )
    @_local_mcp_guarded
    async def get_solved_examples(
        query: str,
        course_id: str | None = None,
        course_code: str | None = None,
        source: KnowledgeSource | None = None,
        top_k: int = 5,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        return await _run_retrieval(
            query=query,
            course_id=course_id,
            course_code=course_code,
            source=source,
            intent="solve_numerical",
            content_types=None,
            top_k=top_k,
            max_chars=max_chars,
        )

    @server.tool(
        description=(
            "Retrieve previous-year exam questions (PYQs) filtered by optional course/query "
            "with source citations."
        )
    )
    @_local_mcp_guarded
    async def get_pyqs(
        query: str | None = None,
        course_id: str | None = None,
        course_code: str | None = None,
        source: KnowledgeSource | None = None,
        top_k: int = 8,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        effective_query = (query or "").strip() or "previous year exam questions"
        return await _run_retrieval(
            query=effective_query,
            course_id=course_id,
            course_code=course_code,
            source=source,
            intent="find_pyqs",
            content_types=None,
            top_k=top_k,
            max_chars=max_chars,
        )

    @server.tool(
        description="Get a concise revision summary, key subtopics, and excerpts for a topic."
    )
    @_local_mcp_guarded
    async def get_topic_summary(
        course_id: str,
        topic_id: str,
        source: KnowledgeSource | None = None,
        max_chars: int = 8000,
    ) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        tid = _parse_uuid(topic_id, "topic_id")
        topic_out = store.get_local_topic_outline(cid, tid)
        if topic_out is None:
            return _mcp_err("NOT_FOUND", "Topic not found in this local course.")
        topic_info: dict[str, Any] = topic_out["topic"]  # type: ignore[assignment]
        excerpts = await _run_retrieval(
            query=str(topic_info["title"]),
            course_id=course_id,
            course_code=None,
            source=source,
            intent="revise_topic",
            content_types=None,
            top_k=4,
            max_chars=max_chars,
        )
        return {
            "source": excerpts.get("source"),
            "sources_searched": excerpts.get("sources_searched", []),
            "topic": {
                "id": topic_info["id"],
                "title": topic_info["title"],
                "unit_title": topic_info.get("unit_title"),
            },
            "curated_summary": topic_info.get("summary_text") or topic_info.get("description"),
            "key_subtopics": [s["title"] for s in topic_out.get("subtopics", [])],  # type: ignore[union-attr]
            "supporting_excerpts": excerpts.get("results", []),
        }

    # --- D. Local Student Learning Progress ---

    @server.tool(
        description="Get local learning progress for a course (completed, in-progress, revision)."
    )
    @_local_mcp_guarded
    async def get_learning_progress(course_id: str) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        prog = store.get_local_learning_progress(cid)
        if prog is None:
            return _mcp_err("NOT_FOUND", "Course not found in local StudyOS store.")
        return prog

    @server.tool(
        description=(
            "Update local learning progress for a topic (status, difficulty, revision flag). "
            "Setting status='completed' requires confirm_explicit=True."
        )
    )
    @_local_mcp_guarded
    async def update_learning_progress(
        course_id: str,
        topic_id: str,
        status: str | None = None,
        difficulty: str | None = None,
        marked_for_revision: bool | None = None,
        increment_revision_count: bool = False,
        confirm_explicit: bool = True,
    ) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        tid = _parse_uuid(topic_id, "topic_id")
        return store.update_local_learning_progress(
            course_id=cid,
            topic_id=tid,
            status=status,
            difficulty=difficulty,
            marked_for_revision=marked_for_revision,
            increment_revision_count=increment_revision_count,
            confirm_explicit=confirm_explicit,
        )

    @server.tool(
        description="Recommend the next topic to study locally based on prerequisite completions."
    )
    @_local_mcp_guarded
    async def get_next_learning_topic(course_id: str) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        rec = store.get_local_next_learning_topic(cid)
        if rec is None:
            return _mcp_err("NOT_FOUND", "No topics found for this local course.")
        return rec

    @server.tool(
        description="List topics marked for revision or rated hard in local learning progress."
    )
    @_local_mcp_guarded
    async def get_revision_topics(
        course_id: str, include_hard_topics: bool = True
    ) -> dict[str, Any]:
        cid = _parse_uuid(course_id, "course_id")
        return store.get_local_revision_topics(
            cid, include_hard_topics=include_hard_topics
        )

    # --- E. Private Personal Notes ---

    @server.tool(
        description=(
            "Save a private personal study note directly into local storage (never published "
            "to shared university servers)."
        )
    )
    @_local_mcp_guarded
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

    @server.tool(description="List personal private study notes stored in local storage.")
    @_local_mcp_guarded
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
