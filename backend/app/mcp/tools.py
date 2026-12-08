from __future__ import annotations

import functools
import json
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from sqlalchemy import func, select

from app.mcp.context import get_current_mcp_user, get_mcp_db_session
from app.models.academic import (
    AcademicProgram,
    CourseUnit,
    Semester,
    Subtopic,
    Topic,
    TopicPrerequisite,
)
from app.models.documents import Document, DocumentChunk
from app.models.learning import StudentTopicStatus
from app.schemas.progress import UpdateTopicProgressRequest
from app.schemas.retrieval import RetrievalQueryRequest
from app.services import academic_service, progress_service
from app.services.retrieval.engine import retrieve_course_material


def _mcp_error(code: str, message: str, suggested_action: str | None = None) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "suggested_action": suggested_action,
        }
    }


def _parse_uuid(value: str, field_name: str) -> UUID:
    try:
        return UUID(value.strip())
    except Exception as exc:
        raise ValueError(f"Invalid UUID for '{field_name}': {value}") from exc


def _http_exc_to_mcp_error(exc: HTTPException) -> dict[str, Any]:
    if isinstance(exc.detail, dict):
        code = str(exc.detail.get("code", "REQUEST_ERROR"))
        msg = str(exc.detail.get("message", "Request failed"))
    else:
        code = "REQUEST_ERROR"
        msg = str(exc.detail)
    action = (
        "Call list_courses to inspect accessible courses."
        if exc.status_code in (403, 404)
        else None
    )
    return _mcp_error(code, msg, action)


def _mcp_guarded(fn: Callable[..., Awaitable[dict[str, Any]]]):
    """Convert domain/validation/auth exceptions into structured MCP error payloads."""

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return await fn(*args, **kwargs)
        except ValueError as exc:
            return _mcp_error("VALIDATION_ERROR", str(exc))
        except HTTPException as exc:
            return _http_exc_to_mcp_error(exc)
        except PermissionError as exc:
            return _mcp_error("UNAUTHORIZED", str(exc))
        except Exception as exc:
            return _mcp_error("INTERNAL_ERROR", f"Tool execution error: {exc}")

    return wrapper


def _format_retrieval_response(
    res: Any,
    *,
    max_chars: int | None = None,
    include_prerequisites: bool = True,
) -> dict[str, Any]:
    topic_ctx = res.topic_context.model_dump(mode="json") if res.topic_context else None
    if topic_ctx is not None and not include_prerequisites:
        topic_ctx["prerequisites"] = []

    if res.total_returned == 0:
        return {
            "course_id": str(res.course_id),
            "query": res.query,
            "detected_intent": res.detected_intent,
            "total_returned": 0,
            "truncated_by_budget": False,
            "topic_context": topic_ctx,
            "results": [],
            "notice": "No verified indexed course material matched this query.",
        }

    formatted_items = [
        {
            "chunk_id": str(r.chunk_id),
            "text": r.text,
            "pedagogical_type": r.pedagogical_type,
            "is_adjacent_expansion": r.is_adjacent_expansion,
            "score": r.scores.final_score,
            "citation": r.citation.model_dump(mode="json"),
        }
        for r in res.results
    ]

    truncated_by_budget = bool(res.truncated_by_budget)
    selected_items: list[dict[str, Any]] = formatted_items
    if max_chars is not None and len(formatted_items) > 1:
        envelope_base: dict[str, Any] = {
            "course_id": str(res.course_id),
            "query": res.query,
            "detected_intent": res.detected_intent,
            "total_returned": 0,
            "truncated_by_budget": False,
            "topic_context": topic_ctx,
            "results": [],
        }
        selected_items = []
        for item in formatted_items:
            candidate_results = [*selected_items, item]
            envelope_base["results"] = candidate_results
            envelope_base["total_returned"] = len(candidate_results)
            serialized_len = len(json.dumps(envelope_base, separators=(",", ":")))
            if selected_items and serialized_len > max_chars:
                truncated_by_budget = True
                break
            selected_items = candidate_results

    return {
        "course_id": str(res.course_id),
        "query": res.query,
        "detected_intent": res.detected_intent,
        "total_returned": len(selected_items),
        "truncated_by_budget": truncated_by_budget,
        "topic_context": topic_ctx,
        "results": selected_items,
    }


def register_studyos_tools(mcp: MCPServer) -> None:
    """Register all 16 StudyOS MCP tools delegating strictly to backend domain services."""

    # --- A. Course Discovery ---

    @mcp.tool(
        description=(
            "List university courses accessible to the authenticated student. "
            "Filter optionally by program_code, semester_number, only_enrolled, or query."
        )
    )
    @_mcp_guarded
    async def list_courses(
        program_code: str | None = None,
        semester_number: int | None = None,
        only_enrolled: bool = False,
        query: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        safe_limit = max(1, min(limit, 50))
        async with get_mcp_db_session() as db:
            program_id = None
            if program_code:
                prog = await db.scalar(
                    select(AcademicProgram).where(
                        AcademicProgram.university_id == user.university_id,
                        func.upper(AcademicProgram.code) == program_code.strip().upper(),
                    )
                )
                if prog is None:
                    return {"courses": [], "total": 0}
                program_id = prog.id

            courses = await academic_service.list_courses(
                db, user=user, program_id=program_id, search=query
            )
            if semester_number is not None:
                sem_ids = set(
                    await db.scalars(select(Semester.id).where(Semester.number == semester_number))
                )
                courses = [c for c in courses if c.semester_id in sem_ids]
            if only_enrolled:
                courses = [c for c in courses if c.is_enrolled]

            sliced = courses[:safe_limit]
            return {
                "total": len(courses),
                "courses": [
                    {
                        "id": str(c.id),
                        "code": c.code,
                        "title": c.title,
                        "program": c.program_name,
                        "semester": c.semester_label,
                        "access_policy": c.access_policy,
                        "is_enrolled": c.is_enrolled,
                        "unit_count": c.unit_count,
                        "topic_count": c.topic_count,
                        "document_count": c.document_count,
                    }
                    for c in sliced
                ],
            }

    @mcp.tool(
        description=(
            "Get detailed metadata for a course including available content types "
            "(syllabus, professor_ppt, pyq, etc.) and a summary of its units."
        )
    )
    @_mcp_guarded
    async def get_course_details(course_id: str) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        async with get_mcp_db_session() as db:
            detail = await academic_service.get_course_detail(db, course_id=cid, user=user)
            content_types = list(
                await db.scalars(
                    select(func.distinct(Document.content_type)).where(
                        Document.course_id == cid,
                        Document.is_deleted.is_(False),
                        Document.verification_status == "approved",
                        Document.visibility == "shared_course",
                    )
                )
            )
            return {
                "id": str(detail.id),
                "code": detail.code,
                "title": detail.title,
                "description": detail.description,
                "program": detail.program_name,
                "semester": detail.semester_label,
                "is_enrolled": detail.is_enrolled,
                "available_content_types": sorted(content_types),
                "units_summary": [
                    {
                        "id": str(u.id),
                        "unit_number": u.unit_number,
                        "title": u.title,
                        "topic_count": len(u.topics),
                    }
                    for u in detail.units
                ],
            }

    @mcp.tool(
        description=(
            "Get the full ordered curriculum outline (Units -> Topics -> optional Subtopics) "
            "for a course."
        )
    )
    @_mcp_guarded
    async def get_course_outline(course_id: str, include_subtopics: bool = False) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        async with get_mcp_db_session() as db:
            detail = await academic_service.get_course_detail(db, course_id=cid, user=user)
            return {
                "course_id": str(detail.id),
                "code": detail.code,
                "course_title": detail.title,
                "units": [
                    {
                        "id": str(u.id),
                        "unit_number": u.unit_number,
                        "title": u.title,
                        "topics": [
                            {
                                "id": str(t.id),
                                "title": t.title,
                                "difficulty_level": t.difficulty_level,
                                "sequence_order": t.sequence_order,
                                **(
                                    {
                                        "subtopics": [
                                            {"id": str(st.id), "title": st.title}
                                            for st in t.subtopics
                                        ]
                                    }
                                    if include_subtopics
                                    else {}
                                ),
                            }
                            for t in u.topics
                        ],
                    }
                    for u in detail.units
                ],
            }

    # --- B. Academic Structure ---

    @mcp.tool(description="Get topics, subtopics, and details for a specific unit.")
    @_mcp_guarded
    async def get_unit_outline(course_id: str, unit_id: str) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        uid = _parse_uuid(unit_id, "unit_id")
        async with get_mcp_db_session() as db:
            detail = await academic_service.get_course_detail(db, course_id=cid, user=user)
            unit = next((u for u in detail.units if u.id == uid), None)
            if unit is None:
                return _mcp_error("NOT_FOUND", "Unit not found in this course")
            return {
                "course_id": str(detail.id),
                "unit": {
                    "id": str(unit.id),
                    "unit_number": unit.unit_number,
                    "title": unit.title,
                    "description": unit.description,
                },
                "topics": [
                    {
                        "id": str(t.id),
                        "title": t.title,
                        "difficulty_level": t.difficulty_level,
                        "subtopics": [{"id": str(s.id), "title": s.title} for s in t.subtopics],
                    }
                    for t in unit.topics
                ],
            }

    @mcp.tool(
        description=(
            "Get detailed outline, subtopics, available material types, and source documents "
            "for a topic."
        )
    )
    @_mcp_guarded
    async def get_topic_outline(course_id: str, topic_id: str) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        tid = _parse_uuid(topic_id, "topic_id")
        async with get_mcp_db_session() as db:
            await academic_service._ensure_course_read_access(db, cid, user)
            topic = await db.get(Topic, tid)
            if topic is None or topic.course_id != cid:
                return _mcp_error("NOT_FOUND", "Topic not found in this course")
            topic_read = await academic_service.get_topic_read(db, tid)
            ped_types = list(
                await db.scalars(
                    select(func.distinct(DocumentChunk.pedagogical_type)).where(
                        DocumentChunk.course_id == cid,
                        DocumentChunk.topic_id == tid,
                        DocumentChunk.is_active.is_(True),
                    )
                )
            )
            docs = (
                await db.execute(
                    select(Document.id, Document.title, Document.content_type)
                    .join(DocumentChunk, DocumentChunk.document_id == Document.id)
                    .where(
                        DocumentChunk.course_id == cid,
                        DocumentChunk.topic_id == tid,
                        DocumentChunk.is_active.is_(True),
                        Document.verification_status == "approved",
                        Document.is_deleted.is_(False),
                    )
                    .distinct()
                )
            ).all()
            return {
                "topic": {
                    "id": str(topic_read.id),
                    "title": topic_read.title,
                    "description": topic_read.description,
                    "summary_text": topic_read.summary_text,
                    "difficulty_level": topic_read.difficulty_level,
                },
                "subtopics": [{"id": str(s.id), "title": s.title} for s in topic_read.subtopics],
                "available_material_types": sorted(ped_types),
                "source_documents": [
                    {"id": str(did), "title": dtitle, "content_type": dct}
                    for did, dtitle, dct in docs
                ],
            }

    @mcp.tool(
        description=(
            "Get prerequisite topics required or recommended before studying a given topic, "
            "including the student's completion status for each prerequisite."
        )
    )
    @_mcp_guarded
    async def get_topic_prerequisites(
        course_id: str, topic_id: str, recursive_depth: int = 1
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        tid = _parse_uuid(topic_id, "topic_id")
        max_depth = max(1, min(recursive_depth, 3))
        async with get_mcp_db_session() as db:
            await academic_service._ensure_course_read_access(db, cid, user)
            target = await db.get(Topic, tid)
            if target is None or target.course_id != cid:
                return _mcp_error("NOT_FOUND", "Topic not found in this course")

            course_topics = {
                t.id: t for t in await db.scalars(select(Topic).where(Topic.course_id == cid))
            }
            course_units = {
                u.id: u
                for u in await db.scalars(select(CourseUnit).where(CourseUnit.course_id == cid))
            }
            edges = list(
                await db.scalars(
                    select(TopicPrerequisite).where(
                        TopicPrerequisite.topic_id.in_(list(course_topics.keys()))
                    )
                )
            )
            status_map = {
                s.topic_id: s.status
                for s in await db.scalars(
                    select(StudentTopicStatus).where(
                        StudentTopicStatus.user_id == user.id,
                        StudentTopicStatus.course_id == cid,
                    )
                )
            }

            adj: dict[UUID, list[TopicPrerequisite]] = {}
            for e in edges:
                adj.setdefault(e.topic_id, []).append(e)

            results: list[dict[str, Any]] = []
            visited: set[UUID] = {tid}
            queue: deque[tuple[UUID, int]] = deque([(tid, 0)])
            while queue:
                curr_id, depth = queue.popleft()
                if depth >= max_depth:
                    continue
                for edge in adj.get(curr_id, []):
                    pid = edge.prerequisite_topic_id
                    if pid in visited or pid not in course_topics:
                        continue
                    visited.add(pid)
                    pt = course_topics[pid]
                    unit_obj = course_units.get(pt.unit_id) if pt.unit_id else None
                    results.append(
                        {
                            "topic_id": str(pt.id),
                            "title": pt.title,
                            "unit_title": unit_obj.title if unit_obj else None,
                            "strength": edge.strength,
                            "depth": depth + 1,
                            "student_status": status_map.get(pt.id, "not_started"),
                        }
                    )
                    queue.append((pid, depth + 1))

            return {
                "topic_id": str(tid),
                "topic_title": target.title,
                "prerequisites": results,
            }

    # --- C. Academic Retrieval (Delegated to Hybrid RAG Engine) ---

    @mcp.tool(
        description=(
            "Hybrid search across a course's verified professor notes, PPTs, syllabus, and PYQs. "
            "Supports optional intent override, unit/topic filtering, and strict source citations."
        )
    )
    @_mcp_guarded
    async def search_course_material(
        course_id: str,
        query: str,
        intent: str | None = None,
        unit_id: str | None = None,
        topic_id: str | None = None,
        content_types: list[str] | None = None,
        top_k: int = 6,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        req = RetrievalQueryRequest(
            course_id=_parse_uuid(course_id, "course_id"),
            query=query,
            intent=intent,  # type: ignore[arg-type]
            unit_id=_parse_uuid(unit_id, "unit_id") if unit_id else None,
            topic_id=_parse_uuid(topic_id, "topic_id") if topic_id else None,
            content_types=content_types,
            top_k=max(1, min(top_k, 12)),
            max_chars=max(1000, min(max_chars, 20000)),
        )
        async with get_mcp_db_session() as db:
            res = await retrieve_course_material(db, user=user, payload=req)
            return _format_retrieval_response(res, max_chars=req.max_chars)

    @mcp.tool(
        description=(
            "Retrieve grounded definitions, explanations, topic outline, and prerequisites "
            "for explaining an academic concept from the professor's materials."
        )
    )
    @_mcp_guarded
    async def get_concept(
        course_id: str,
        concept_query: str,
        unit_id: str | None = None,
        topic_id: str | None = None,
        include_prerequisites: bool = True,
        top_k: int = 5,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        req = RetrievalQueryRequest(
            course_id=_parse_uuid(course_id, "course_id"),
            query=concept_query,
            intent="learn_concept",
            unit_id=_parse_uuid(unit_id, "unit_id") if unit_id else None,
            topic_id=_parse_uuid(topic_id, "topic_id") if topic_id else None,
            top_k=max(1, min(top_k, 10)),
            max_chars=max(1000, min(max_chars, 20000)),
        )
        async with get_mcp_db_session() as db:
            res = await retrieve_course_material(db, user=user, payload=req)
            return _format_retrieval_response(
                res,
                max_chars=req.max_chars,
                include_prerequisites=include_prerequisites,
            )

    @mcp.tool(
        description=(
            "Retrieve course formulas, theorems, identities, and step-by-step derivations "
            "with citations."
        )
    )
    @_mcp_guarded
    async def get_formula_and_derivation(
        course_id: str,
        query: str,
        topic_id: str | None = None,
        include_derivation: bool = True,
        top_k: int = 5,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        req = RetrievalQueryRequest(
            course_id=_parse_uuid(course_id, "course_id"),
            query=query,
            intent="learn_derivation" if include_derivation else "learn_formula",
            topic_id=_parse_uuid(topic_id, "topic_id") if topic_id else None,
            include_adjacent=include_derivation,
            top_k=max(1, min(top_k, 10)),
            max_chars=max(1000, min(max_chars, 20000)),
        )
        async with get_mcp_db_session() as db:
            res = await retrieve_course_material(db, user=user, payload=req)
            return _format_retrieval_response(res, max_chars=req.max_chars)

    @mcp.tool(
        description=(
            "Retrieve worked examples and solved numerical problems from course slides and notes."
        )
    )
    @_mcp_guarded
    async def get_solved_examples(
        course_id: str,
        query: str,
        topic_id: str | None = None,
        unit_id: str | None = None,
        top_k: int = 5,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        req = RetrievalQueryRequest(
            course_id=_parse_uuid(course_id, "course_id"),
            query=query,
            intent="solve_numerical",
            topic_id=_parse_uuid(topic_id, "topic_id") if topic_id else None,
            unit_id=_parse_uuid(unit_id, "unit_id") if unit_id else None,
            top_k=max(1, min(top_k, 10)),
            max_chars=max(1000, min(max_chars, 20000)),
        )
        async with get_mcp_db_session() as db:
            res = await retrieve_course_material(db, user=user, payload=req)
            return _format_retrieval_response(res, max_chars=req.max_chars)

    @mcp.tool(
        description=(
            "Retrieve previous-year exam questions (PYQs) filtered by course, unit, or topic "
            "with source citations."
        )
    )
    @_mcp_guarded
    async def get_pyqs(
        course_id: str,
        query: str | None = None,
        unit_id: str | None = None,
        topic_id: str | None = None,
        top_k: int = 8,
        max_chars: int = 10000,
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        effective_query = (query or "").strip() or "previous year exam questions"
        req = RetrievalQueryRequest(
            course_id=_parse_uuid(course_id, "course_id"),
            query=effective_query,
            intent="find_pyqs",
            unit_id=_parse_uuid(unit_id, "unit_id") if unit_id else None,
            topic_id=_parse_uuid(topic_id, "topic_id") if topic_id else None,
            content_types=["pyq"],
            top_k=max(1, min(top_k, 15)),
            max_chars=max(1000, min(max_chars, 20000)),
        )
        async with get_mcp_db_session() as db:
            res = await retrieve_course_material(db, user=user, payload=req)
            return _format_retrieval_response(res, max_chars=req.max_chars)

    @mcp.tool(
        description=(
            "Get a concise revision summary, key subtopics, and supporting professor excerpts "
            "for a topic."
        )
    )
    @_mcp_guarded
    async def get_topic_summary(
        course_id: str,
        topic_id: str,
        max_chars: int = 8000,
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        tid = _parse_uuid(topic_id, "topic_id")
        async with get_mcp_db_session() as db:
            await academic_service._ensure_course_read_access(db, cid, user)
            topic = await db.get(Topic, tid)
            if topic is None or topic.course_id != cid:
                return _mcp_error("NOT_FOUND", "Topic not found in this course")
            unit_obj = await db.get(CourseUnit, topic.unit_id) if topic.unit_id else None
            subtopics = list(
                await db.scalars(
                    select(Subtopic.title)
                    .where(Subtopic.topic_id == tid)
                    .order_by(Subtopic.sequence_order.asc())
                )
            )
            req = RetrievalQueryRequest(
                course_id=cid,
                query=topic.title,
                intent="revise_topic",
                topic_id=tid,
                top_k=4,
                max_chars=max(1000, min(max_chars, 16000)),
            )
            res = await retrieve_course_material(db, user=user, payload=req)
            formatted = _format_retrieval_response(res, max_chars=req.max_chars)
            return {
                "topic": {
                    "id": str(topic.id),
                    "title": topic.title,
                    "unit_title": unit_obj.title if unit_obj else None,
                },
                "curated_summary": topic.summary_text or topic.description,
                "key_subtopics": subtopics,
                "supporting_excerpts": formatted["results"],
            }

    # --- D. Student Learning Progress (Strictly Student-Scoped) ---

    @mcp.tool(
        description=(
            "Get the authenticated student's own learning progress for a course, including "
            "completed/in-progress/not-started counts, difficulty ratings, and revision flags."
        )
    )
    @_mcp_guarded
    async def get_learning_progress(course_id: str) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        async with get_mcp_db_session() as db:
            prog = await progress_service.get_learning_progress(db, course_id=cid, user=user)
            return prog.model_dump(mode="json")

    @mcp.tool(
        description=(
            "Explicitly update the authenticated student's progress for a topic (status, "
            "difficulty, revision flag). Setting status='completed' requires confirm_explicit=True."
        )
    )
    @_mcp_guarded
    async def update_learning_progress(
        course_id: str,
        topic_id: str,
        status: str | None = None,
        difficulty: str | None = None,
        marked_for_revision: bool | None = None,
        increment_revision_count: bool = False,
        confirm_explicit: bool = True,
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:progress")
        cid = _parse_uuid(course_id, "course_id")
        tid = _parse_uuid(topic_id, "topic_id")
        payload = UpdateTopicProgressRequest(
            status=status,  # type: ignore[arg-type]
            difficulty=difficulty,  # type: ignore[arg-type]
            marked_for_revision=marked_for_revision,
            increment_revision_count=increment_revision_count,
            confirm_explicit=confirm_explicit,
        )
        async with get_mcp_db_session() as db:
            updated = await progress_service.update_topic_progress(
                db, course_id=cid, topic_id=tid, user=user, payload=payload
            )
            return updated.model_dump(mode="json")

    @mcp.tool(
        description=(
            "Recommend the next topic to study in a course based on the student's current progress "
            "and required prerequisite completions."
        )
    )
    @_mcp_guarded
    async def get_next_learning_topic(course_id: str) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        async with get_mcp_db_session() as db:
            rec = await progress_service.get_next_learning_topic(db, course_id=cid, user=user)
            return rec.model_dump(mode="json")

    @mcp.tool(
        description=(
            "List topics marked for revision or rated as hard by the authenticated student."
        )
    )
    @_mcp_guarded
    async def get_revision_topics(
        course_id: str, include_hard_topics: bool = True
    ) -> dict[str, Any]:
        user = get_current_mcp_user("mcp:read")
        cid = _parse_uuid(course_id, "course_id")
        async with get_mcp_db_session() as db:
            rev = await progress_service.get_revision_topics(
                db, course_id=cid, user=user, include_hard_topics=include_hard_topics
            )
            return rev.model_dump(mode="json")
