from __future__ import annotations

import os

import httpx2
import pytest
from httpx import AsyncClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_engine_and_sessionmaker
from app.main import create_app
from app.mcp.context import set_mcp_session_factory
from app.services.auth_service import create_or_promote_admin
from app.services.ml.embeddings import get_embedding_provider
from app.services.retrieval.query_cache import get_query_embedding_cache
from app.worker import process_next_job


@pytest.mark.asyncio
async def test_phase5_shared_library_contributor_verification_multi_student_and_reports(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("OCR_ENABLED", "false")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()
    get_query_embedding_cache().clear()

    test_async_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://studyos:studyos_dev@localhost:5432/studyos_test",
    )
    mcp_engine, mcp_session_factory = create_engine_and_sessionmaker(test_async_url)
    set_mcp_session_factory(mcp_session_factory)

    try:
        await create_or_promote_admin(
            db_session,
            email="admin@bennett.edu.in",
            password="AdminPassword123!",
            full_name="Course Admin",
        )
        admin_login = await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
        )
        admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

        # Create enrollment-required Automata Theory course
        course = (
            await client.post(
                "/api/v1/courses",
                json={
                    "code": "CS301",
                    "title": "Automata Theory",
                    "access_policy": "enrollment_required",
                    "is_published": True,
                },
                headers=admin_headers,
            )
        ).json()
        course_id = course["id"]

        # Register Contributor, Student A, and Student B
        contrib_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "ta@bennett.edu.in",
                "password": "StrongPassword123!",
                "full_name": "Teaching Assistant",
            },
        )
        contrib_headers = {"Authorization": f"Bearer {contrib_reg.json()['access_token']}"}

        stu_a_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "studenta@bennett.edu.in",
                "password": "StrongPassword123!",
                "full_name": "Student A",
            },
        )
        stu_a_headers = {"Authorization": f"Bearer {stu_a_reg.json()['access_token']}"}

        stu_b_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "studentb@bennett.edu.in",
                "password": "StrongPassword123!",
                "full_name": "Student B",
            },
        )
        stu_b_headers = {"Authorization": f"Bearer {stu_b_reg.json()['access_token']}"}

        # Admin assigns TA as course uploader contributor
        assign_res = await client.post(
            f"/api/v1/courses/{course_id}/contributors",
            json={"email": "ta@bennett.edu.in", "permission_level": "uploader"},
            headers=admin_headers,
        )
        assert assign_res.status_code == 201
        assert assign_res.json()["permission_level"] == "uploader"

        # Re-login TA so JWT carries newly granted contributor role
        ta_login = await client.post(
            "/api/v1/auth/login",
            json={"email": "ta@bennett.edu.in", "password": "StrongPassword123!"},
        )
        contrib_headers = {"Authorization": f"Bearer {ta_login.json()['access_token']}"}

        # Contributor cannot share without confirming permission_confirmed
        unconfirmed = await client.post(
            f"/api/v1/courses/{course_id}/documents",
            files={"file": ("dfa.txt", b"DFA notes content", "text/plain")},
            data={"content_type": "lecture_notes", "permission_confirmed": "false"},
            headers=contrib_headers,
        )
        assert unconfirmed.status_code == 422
        assert unconfirmed.json()["error"]["code"] == "PERMISSION_CONFIRMATION_REQUIRED"

        # Contributor uploads shared lecture notes -> starts as pending_review
        shared_up = await client.post(
            f"/api/v1/courses/{course_id}/documents",
            files={
                "file": (
                    "dfa_notes.txt",
                    b"# DFA Minimization\n\nMyhill-Nerode equivalence classes yield minimal DFA.",
                    "text/plain",
                )
            },
            data={
                "title": "TA DFA Minimization Notes",
                "content_type": "lecture_notes",
                "attribution_author": "Prof. Verma",
                "license_type": "University Shared",
                "permission_confirmed": "true",
            },
            headers=contrib_headers,
        )
        assert shared_up.status_code == 202
        shared_doc_id = shared_up.json()["document"]["id"]
        assert shared_up.json()["document"]["verification_status"] == "pending_review"

        # Contributor uploads private_personal note ->
        # must NEVER be publishable or visible to others.
        priv_up = await client.post(
            f"/api/v1/courses/{course_id}/documents",
            files={"file": ("my_diary.txt", b"PRIVATE_PERSONAL_STUDY_SECRET", "text/plain")},
            data={
                "title": "My Private Notes",
                "content_type": "supplementary",
                "visibility": "private_personal",
            },
            headers=contrib_headers,
        )
        assert priv_up.status_code == 202
        priv_doc_id = priv_up.json()["document"]["id"]

        # Worker processes both documents once
        assert await process_next_job(db_session, worker_id="test-worker") is True
        assert await process_next_job(db_session, worker_id="test-worker") is True

        # Admin cannot auto-publish private_personal upload
        bad_pub = await client.patch(
            f"/api/v1/documents/{priv_doc_id}",
            json={"verification_status": "approved"},
            headers=admin_headers,
        )
        assert bad_pub.status_code == 422
        assert bad_pub.json()["error"]["code"] == "PRIVATE_DOCUMENT_NOT_PUBLISHABLE"

        # Student A discovers course, must enroll first for enrollment_required policy
        pre_enroll_q = await client.post(
            "/api/v1/retrieval/query",
            json={"course_id": course_id, "query": "DFA minimization"},
            headers=stu_a_headers,
        )
        assert pre_enroll_q.status_code == 403
        assert pre_enroll_q.json()["error"]["code"] == "ENROLLMENT_REQUIRED"

        assert (
            await client.post(f"/api/v1/courses/{course_id}/enroll", headers=stu_a_headers)
        ).status_code == 200

        # Before admin verification, Student A sees 0 chunks
        pending_q = await client.post(
            "/api/v1/retrieval/query",
            json={"course_id": course_id, "query": "DFA minimization"},
            headers=stu_a_headers,
        )
        assert pending_q.status_code == 200
        assert pending_q.json()["total_returned"] == 0

        # Admin reviews queue, approves shared document, and publishes course version v1.1
        queue = (await client.get("/api/v1/library/review-queue", headers=admin_headers)).json()
        assert any(item["document_id"] == shared_doc_id for item in queue)

        approve_res = await client.patch(
            f"/api/v1/documents/{shared_doc_id}",
            json={"verification_status": "approved"},
            headers=admin_headers,
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["verification_status"] == "approved"

        ver_res = await client.post(
            f"/api/v1/courses/{course_id}/versions",
            json={"label": "v1.1", "changelog": "Added DFA notes", "publish_now": True},
            headers=admin_headers,
        )
        assert ver_res.status_code == 201
        assert ver_res.json()["status"] == "published"

        # Student B enrolls and queries already-processed course via Remote MCP (zero re-upload!)
        assert (
            await client.post(f"/api/v1/courses/{course_id}/enroll", headers=stu_b_headers)
        ).status_code == 200
        pat_b = (
            await client.post(
                "/api/v1/mcp-tokens",
                json={"name": "Student B Client"},
                headers=stu_b_headers,
            )
        ).json()["raw_token"]

        mcp_app = create_app()
        async with mcp_app.router.lifespan_context(mcp_app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {pat_b}"},
            ) as b_http:
                async with streamable_http_client("http://testserver/mcp", http_client=b_http) as (
                    read_s,
                    write_s,
                ):
                    async with ClientSession(read_s, write_s) as sess:
                        await sess.initialize()
                        res = await sess.call_tool(
                            "get_concept",
                            {"course_id": course_id, "concept_query": "DFA minimization"},
                        )
                        text_out = str(res)
                        assert "Myhill-Nerode equivalence classes" in text_out
                        assert "PRIVATE_PERSONAL_STUDY_SECRET" not in text_out

        # Student B cannot view contributor's private_personal document
        priv_get = await client.get(f"/api/v1/documents/{priv_doc_id}", headers=stu_b_headers)
        assert priv_get.status_code == 404

        # Report & Takedown workflow: Student B reports document -> Admin removes it
        rep = await client.post(
            f"/api/v1/documents/{shared_doc_id}/reports",
            json={"reason": "Outdated syllabus content", "details": "Needs revision"},
            headers=stu_b_headers,
        )
        assert rep.status_code == 201
        report_id = rep.json()["id"]

        resolved = await client.patch(
            f"/api/v1/admin/reports/{report_id}",
            json={"action": "remove_document", "resolution_note": "Removed for update"},
            headers=admin_headers,
        )
        assert resolved.status_code == 200
        assert resolved.json()["status"] == "resolved"

        # After takedown, Student A retrieval must return 0 chunks
        after_takedown = await client.post(
            "/api/v1/retrieval/query",
            json={"course_id": course_id, "query": "DFA minimization"},
            headers=stu_a_headers,
        )
        assert after_takedown.status_code == 200
        assert after_takedown.json()["total_returned"] == 0
    finally:
        set_mcp_session_factory(None)
        await mcp_engine.dispose()
