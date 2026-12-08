from __future__ import annotations

import io
import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pptx
import pytest
from httpx import AsyncClient
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_engine_and_sessionmaker
from app.local_app import create_local_app
from app.main import create_app
from app.mcp.context import set_mcp_session_factory
from app.models.academic import AcademicYear
from app.models.documents import Document, DocumentChunk
from app.schemas.local_kb import LocalNoteCreate
from app.services.auth_service import create_or_promote_admin
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.ml.embeddings import get_embedding_provider
from app.services.retrieval.query_cache import get_query_embedding_cache
from app.services.source_router import set_local_gateway_transport
from app.worker import process_next_job


def _make_shared_automata_ppt() -> bytes:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1: Myhill-Nerode Theorem"
    s1.placeholders[1].text = (
        "Professor shared slides: Myhill-Nerode theorem characterizes regular languages "
        "using distinguishable equivalence classes to construct minimal DFAs."
    )
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def _extract_tool_json(call_result: Any) -> dict[str, Any]:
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


@pytest.mark.asyncio
async def test_phase12_test_b_mode_b_private_local_stdio_mcp_and_strict_availability(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Test B: Mode B private local store + real stdio MCP + strict SOURCE_UNAVAILABLE checks."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("EMBEDDING_MODEL_NAME", "BAAI/bge-small-en-v1.5")
    monkeypatch.setenv("EMBEDDING_MODEL_VERSION", "v1.5")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    monkeypatch.setenv("OCR_ENABLED", "false")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()
    get_query_embedding_cache().clear()

    mcp_engine = None
    try:
        # 1. Seed shared university course CS301 + Student B (no local docs on central DB!)
        admin = await create_or_promote_admin(
            db_session,
            email="admin@bennett.edu.in",
            password="AdminPassword123!",
            full_name="Bennett Admin",
        )
        admin_token = (
            await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
            )
        ).json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        prog = (
            await client.post(
                "/api/v1/programs",
                json={"name": "B.Tech CSE", "code": "BTECH-CSE", "degree_type": "B.Tech"},
                headers=admin_headers,
            )
        ).json()
        yr = AcademicYear(
            university_id=admin.university_id,
            label="2026-27",
            start_date=date(2026, 7, 15),
            end_date=date(2027, 5, 30),
            is_current=True,
        )
        db_session.add(yr)
        await db_session.commit()
        await db_session.refresh(yr)

        sem5 = (
            await client.post(
                "/api/v1/semesters",
                json={
                    "program_id": prog["id"],
                    "academic_year_id": str(yr.id),
                    "number": 5,
                    "label": "Semester 5",
                },
                headers=admin_headers,
            )
        ).json()
        cs301 = (
            await client.post(
                "/api/v1/courses",
                json={
                    "program_id": prog["id"],
                    "semester_id": sem5["id"],
                    "code": "CS301",
                    "title": "Automata Theory",
                    "academic_session": "Monsoon 2026",
                    "is_published": True,
                },
                headers=admin_headers,
            )
        ).json()

        student_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "student.b@bennett.edu.in",
                "password": "StudentPassword123!",
                "full_name": "Student B",
                "program_id": prog["id"],
                "admission_batch_year": 2024,
                "current_academic_year": 3,
                "current_semester": 5,
            },
        )
        student_headers = {"Authorization": f"Bearer {student_reg.json()['access_token']}"}
        mcp_tok_res = await client.post(
            "/api/v1/mcp-tokens",
            json={"name": "Student B Remote", "scopes": ["mcp:read", "mcp:progress"]},
            headers=student_headers,
        )
        raw_token = mcp_tok_res.json()["raw_token"]

        # 2. Student Mode B private local ingestion into isolated tmp KB dir (strictly private!)
        local_kb_dir = tmp_path / "student_mode_b_kb"
        store = LocalKnowledgeStore(kb_dir=local_kb_dir)
        private_txt = (
            b"Personal Exam Trick for Pumping Lemma: Choose string s = a^p b^p "
            b"inside private notebook notes only."
        )
        local_doc = store.ingest_document(
            course_code="CS301",
            course_title="Automata Theory",
            filename="personal_pumping_notes.txt",
            raw_bytes=private_txt,
            content_type="lecture_notes",
            title="Private Pumping Lemma Notes",
        )
        assert local_doc.knowledge_source == "local"
        assert local_doc.chunk_count >= 1

        local_note = store.create_note(
            LocalNoteCreate(
                course_code="CS301",
                title="Secret Parity Mnemonic",
                content_md="Private note: Remember odd-parity DFA transitions toggle state on 1.",
            )
        )
        assert local_note.knowledge_source == "local"

        # Assert ZERO leakage to shared central PostgreSQL tables
        shared_doc_count = await db_session.scalar(select(func.count(Document.id)))
        shared_chunk_count = await db_session.scalar(select(func.count(DocumentChunk.id)))
        assert shared_doc_count == 0
        assert shared_chunk_count == 0

        # 3. Remote server MUST strictly reject source='local' or 'both' when local unavailable
        for missing_src in ("local", "both"):
            unavail = await client.post(
                "/api/v1/retrieval/query",
                headers=student_headers,
                json={
                    "course_id": cs301["id"],
                    "query": "Pumping Lemma trick",
                    "source": missing_src,
                },
            )
            assert unavail.status_code == 503
            err_body = unavail.json()["error"]
            assert err_body["code"] == "SOURCE_UNAVAILABLE"
            assert err_body["unavailable_source"] == "local"

        # Remote MCP MUST ALSO fail with SOURCE_UNAVAILABLE (never faking results)
        test_async_url = os.environ.get(
            "TEST_DATABASE_URL",
            "postgresql+asyncpg://studyos:studyos_dev@localhost:5432/studyos_test",
        )
        mcp_engine, sessionmaker = create_engine_and_sessionmaker(test_async_url)
        set_mcp_session_factory(sessionmaker)
        remote_app = create_app()
        async with remote_app.router.lifespan_context(remote_app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=remote_app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {raw_token}"},
            ) as mcp_http:
                async with streamable_http_client(
                    "http://testserver/mcp", http_client=mcp_http
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as remote_session:
                        await remote_session.initialize()
                        for bad_src in ("local", "both"):
                            mcp_res = _extract_tool_json(
                                await remote_session.call_tool(
                                    "search_course_material",
                                    {
                                        "course_id": cs301["id"],
                                        "query": "Pumping Lemma",
                                        "source": bad_src,
                                    },
                                )
                            )
                            assert mcp_res["error"]["code"] == "SOURCE_UNAVAILABLE"
                        list_unavail = _extract_tool_json(
                            await remote_session.call_tool("list_courses", {"source": "local"})
                        )
                        assert list_unavail["error"]["code"] == "SOURCE_UNAVAILABLE"

        # 4. Real MCP stdio subprocess client compatibility test against Mode B local server!
        backend_root = str(Path(__file__).resolve().parents[2])
        sub_env = {
            **os.environ,
            "PYTHONPATH": backend_root,
            "EMBEDDING_PROVIDER": "deterministic",
            "EMBEDDING_MODEL_NAME": "BAAI/bge-small-en-v1.5",
            "EMBEDDING_MODEL_VERSION": "v1.5",
            "EMBEDDING_DIMENSION": "384",
        }
        server_params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "app.cli", "local-mcp-stdio", "--kb-dir", str(local_kb_dir)],
            env=sub_env,
        )
        async with stdio_client(server_params) as (stdio_read, stdio_write):
            async with ClientSession(stdio_read, stdio_write) as local_session:
                init_res = await local_session.initialize()
                assert "Local Mode B" in init_res.server_info.name

                listed = _extract_tool_json(
                    await local_session.call_tool("list_courses", {"source": "local"})
                )
                assert listed["total"] == 1
                assert listed["courses"][0]["code"] == "CS301"
                assert listed["courses"][0]["knowledge_source"] == "local"

                local_hits = _extract_tool_json(
                    await local_session.call_tool(
                        "search_course_material",
                        {
                            "course_code": "CS301",
                            "query": "Pumping Lemma private notebook parity mnemonic",
                            "source": "local",
                        },
                    )
                )
                assert local_hits["source"] == "local"
                assert local_hits["sources_searched"] == ["local"]
                assert local_hits["total_returned"] >= 1
                assert all(r["knowledge_source"] == "local" for r in local_hits["results"])
                assert any("pumping lemma" in r["text"].lower() for r in local_hits["results"])

                # Mode B standalone without --shared-url must reject 'shared' and 'both'
                shared_unavail = _extract_tool_json(
                    await local_session.call_tool(
                        "search_course_material",
                        {"course_code": "CS301", "query": "anything", "source": "shared"},
                    )
                )
                assert shared_unavail["error"]["code"] == "SOURCE_UNAVAILABLE"
                assert shared_unavail["error"]["unavailable_source"] == "shared"
    finally:
        set_mcp_session_factory(None)
        if mcp_engine is not None:
            await mcp_engine.dispose()
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
        get_query_embedding_cache().clear()


@pytest.mark.asyncio
async def test_phase12_test_c_mode_c_combined_sources_provenance_and_mcp_filters(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Test C: Combined shared + local retrieval with preserved provenance & MCP filters."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("EMBEDDING_MODEL_NAME", "BAAI/bge-small-en-v1.5")
    monkeypatch.setenv("EMBEDDING_MODEL_VERSION", "v1.5")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    monkeypatch.setenv("OCR_ENABLED", "false")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()
    get_query_embedding_cache().clear()

    mcp_engine = None
    try:
        # 1. Seed Shared University CS301 with Prof. Mehta's verified PPTX
        admin = await create_or_promote_admin(
            db_session,
            email="admin@bennett.edu.in",
            password="AdminPassword123!",
            full_name="Bennett Admin",
        )
        admin_token = (
            await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
            )
        ).json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        prog = (
            await client.post(
                "/api/v1/programs",
                json={"name": "B.Tech CSE", "code": "BTECH-CSE", "degree_type": "B.Tech"},
                headers=admin_headers,
            )
        ).json()
        yr = AcademicYear(
            university_id=admin.university_id,
            label="2026-27",
            start_date=date(2026, 7, 15),
            end_date=date(2027, 5, 30),
            is_current=True,
        )
        db_session.add(yr)
        await db_session.commit()
        await db_session.refresh(yr)

        sem5 = (
            await client.post(
                "/api/v1/semesters",
                json={
                    "program_id": prog["id"],
                    "academic_year_id": str(yr.id),
                    "number": 5,
                    "label": "Semester 5",
                },
                headers=admin_headers,
            )
        ).json()
        cs301 = (
            await client.post(
                "/api/v1/courses",
                json={
                    "program_id": prog["id"],
                    "semester_id": sem5["id"],
                    "code": "CS301",
                    "title": "Automata Theory",
                    "academic_session": "Monsoon 2026",
                    "is_published": True,
                },
                headers=admin_headers,
            )
        ).json()

        up_res = await client.post(
            f"/api/v1/courses/{cs301['id']}/documents",
            headers=admin_headers,
            data={
                "content_type": "professor_ppt",
                "title": "Prof. Mehta Automata Slides",
                "instructor_name": "Prof. Mehta",
                "attribution_author": "Prof. Mehta",
                "classification_confirmed": "true",
            },
            files={
                "file": (
                    "mehta_myhill.pptx",
                    _make_shared_automata_ppt(),
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                )
            },
        )
        assert up_res.status_code == 202, up_res.text
        await process_next_job(db_session, worker_id="test-phase12-worker")

        student_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "student.b@bennett.edu.in",
                "password": "StudentPassword123!",
                "full_name": "Student B",
                "program_id": prog["id"],
                "admission_batch_year": 2024,
                "current_academic_year": 3,
                "current_semester": 5,
            },
        )
        student_headers = {"Authorization": f"Bearer {student_reg.json()['access_token']}"}
        mcp_tok_res = await client.post(
            "/api/v1/mcp-tokens",
            json={"name": "Mode C Bridge", "scopes": ["mcp:read", "mcp:progress"]},
            headers=student_headers,
        )
        raw_token = mcp_tok_res.json()["raw_token"]

        # 2. Seed Mode B Local KB for CS301 with personal class notes + supplementary reference
        local_kb_dir = tmp_path / "student_mode_c_kb"
        store = LocalKnowledgeStore(kb_dir=local_kb_dir)
        store.create_or_get_course(
            __import__("app.schemas.local_kb", fromlist=["LocalCourseCreate"]).LocalCourseCreate(
                code="CS301",
                title="Automata Theory",
                program_name="B.Tech CSE",
                academic_year_label="2026-27",
                semester_number=5,
                academic_session="Monsoon 2026",
            )
        )
        store.create_note(
            LocalNoteCreate(
                course_code="CS301",
                title="My Personal Myhill-Nerode Class Notes",
                content_md=(
                    "Personal class notes: Myhill-Nerode table-filling trick splits "
                    "distinguishable state pairs step by step during DFA minimization homework."
                ),
            )
        )

        # Spin up in-process shared app & Mode B local app bridged together
        test_async_url = os.environ.get(
            "TEST_DATABASE_URL",
            "postgresql+asyncpg://studyos:studyos_dev@localhost:5432/studyos_test",
        )
        mcp_engine, sessionmaker = create_engine_and_sessionmaker(test_async_url)
        set_mcp_session_factory(sessionmaker)
        shared_app = create_app()
        local_app = create_local_app(
            kb_dir=local_kb_dir,
            shared_url="http://testserver",
            shared_token=raw_token,
            shared_transport=httpx2.ASGITransport(app=shared_app),
        )
        set_local_gateway_transport(httpx.ASGITransport(app=local_app))

        # 3A. Test REST /api/v1/retrieval/query with source='both' + explicit gateway URL
        combined_rest = await client.post(
            "/api/v1/retrieval/query",
            headers=student_headers,
            json={
                "course_id": cs301["id"],
                "query": "Myhill-Nerode equivalence classes DFA minimization",
                "source": "both",
                "local_gateway_url": "http://local-mode-b.test",
                "top_k": 6,
            },
        )
        assert combined_rest.status_code == 200, combined_rest.text
        rest_body = combined_rest.json()
        assert rest_body["source"] == "both"
        assert rest_body["sources_searched"] == ["shared", "local"]
        shared_hits = [r for r in rest_body["results"] if r["knowledge_source"] == "shared"]
        local_hits = [r for r in rest_body["results"] if r["knowledge_source"] == "local"]
        assert len(shared_hits) >= 1
        assert len(local_hits) >= 1
        assert shared_hits[0]["citation"]["source_origin"] == "shared_university_library"
        assert shared_hits[0]["citation"]["contributor_name"] == "Prof. Mehta"
        assert local_hits[0]["citation"]["source_origin"] == "personal_local_knowledge"
        assert local_hits[0]["citation"]["contributor_name"] == "Personal Local (Private)"

        # 3B. Remote MCP Streamable HTTP tools (`list_courses` + `search_course_material`)
        async with shared_app.router.lifespan_context(shared_app):
            async with local_app.router.lifespan_context(local_app):
                async with httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=shared_app),
                    base_url="http://testserver",
                    headers={"Authorization": f"Bearer {raw_token}"},
                ) as mcp_http:
                    async with streamable_http_client(
                        "http://testserver/mcp", http_client=mcp_http
                    ) as (read_stream, write_stream):
                        async with ClientSession(read_stream, write_stream) as session:
                            await session.initialize()

                            filtered_courses = _extract_tool_json(
                                await session.call_tool(
                                    "list_courses",
                                    {
                                        "university": "bennett-university",
                                        "program": "BTECH-CSE",
                                        "academic_year": "2026-27",
                                        "semester": 5,
                                        "academic_session": "Monsoon 2026",
                                        "source": "both",
                                        "local_gateway_url": "http://local-mode-b.test",
                                    },
                                )
                            )
                            assert filtered_courses["source"] == "both"
                            assert filtered_courses["sources_searched"] == ["shared", "local"]
                            srcs = {c["knowledge_source"] for c in filtered_courses["courses"]}
                            assert srcs == {"shared", "local"}

                            mcp_both = _extract_tool_json(
                                await session.call_tool(
                                    "search_course_material",
                                    {
                                        "course_id": cs301["id"],
                                        "query": "Myhill-Nerode equivalence classes table-filling",
                                        "source": "both",
                                        "local_gateway_url": "http://local-mode-b.test",
                                        "top_k": 6,
                                    },
                                )
                            )
                            assert mcp_both["source"] == "both"
                            assert mcp_both["sources_searched"] == ["shared", "local"]
                            mcp_sources = {r["knowledge_source"] for r in mcp_both["results"]}
                            assert mcp_sources == {"shared", "local"}

                # 3C. Mode B Local Runtime querying shared Remote MCP via bridge (`source='both'`)
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=local_app),
                    base_url="http://local-mode-b.test",
                ) as local_http:
                    bridge_q = await local_http.post(
                        "/local/query",
                        json={
                            "course_code": "CS301",
                            "query": "Myhill-Nerode equivalence classes minimal DFA table-filling",
                            "source": "both",
                            "top_k": 6,
                        },
                    )
                    assert bridge_q.status_code == 200, bridge_q.text
                    bridge_body = bridge_q.json()
                    assert bridge_body["source"] == "both"
                    assert bridge_body["sources_searched"] == ["shared", "local"]
                    assert {r["knowledge_source"] for r in bridge_body["results"]} == {
                        "shared",
                        "local",
                    }
    finally:
        set_local_gateway_transport(None)
        set_mcp_session_factory(None)
        if mcp_engine is not None:
            await mcp_engine.dispose()
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
        get_query_embedding_cache().clear()
