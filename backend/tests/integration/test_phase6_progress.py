from __future__ import annotations

import json
import os
from typing import Any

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


def _extract_json(res: Any) -> dict[str, Any]:
    structured = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if structured and isinstance(structured, dict):
        return structured
    return json.loads(
        "\n".join(getattr(b, "text", "") for b in res.content if getattr(b, "text", ""))
    )


@pytest.mark.asyncio
async def test_phase6_two_students_isolated_progress_notes_and_mcp_recommendations(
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
            full_name="Admin",
        )
        admin_login = await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
        )
        admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

        # Create Automata Theory course with 3 topics and prerequisite chain T1 -> T2 -> T3
        course = (
            await client.post(
                "/api/v1/courses",
                json={"code": "CS301", "title": "Automata Theory", "is_published": True},
                headers=admin_headers,
            )
        ).json()
        cid = course["id"]

        u1 = (
            await client.post(
                f"/api/v1/courses/{cid}/units",
                json={"unit_number": 1, "title": "Finite Automata"},
                headers=admin_headers,
            )
        ).json()
        t1 = (
            await client.post(
                f"/api/v1/units/{u1['id']}/topics",
                json={"title": "DFA Basics"},
                headers=admin_headers,
            )
        ).json()
        t2 = (
            await client.post(
                f"/api/v1/units/{u1['id']}/topics",
                json={"title": "DFA Minimization"},
                headers=admin_headers,
            )
        ).json()
        t3 = (
            await client.post(
                f"/api/v1/units/{u1['id']}/topics",
                json={"title": "Myhill-Nerode Theorem"},
                headers=admin_headers,
            )
        ).json()

        await client.put(
            f"/api/v1/topics/{t2['id']}/prerequisites",
            json={"prerequisites": [{"prerequisite_topic_id": t1["id"], "strength": "required"}]},
            headers=admin_headers,
        )
        await client.put(
            f"/api/v1/topics/{t3['id']}/prerequisites",
            json={"prerequisites": [{"prerequisite_topic_id": t2["id"], "strength": "required"}]},
            headers=admin_headers,
        )

        # Upload & ingest course material
        await client.post(
            f"/api/v1/courses/{cid}/documents",
            files={
                "file": (
                    "dfa.txt",
                    b"# DFA Basics\n\nDeterministic finite automata basics and transitions.",
                    "text/plain",
                )
            },
            data={"content_type": "lecture_notes"},
            headers=admin_headers,
        )
        assert await process_next_job(db_session, worker_id="test-worker") is True

        # Register two students sharing the exact same course
        s1_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@bennett.edu.in",
                "password": "StrongPassword123!",
                "full_name": "Alice",
            },
        )
        s1_headers = {"Authorization": f"Bearer {s1_reg.json()['access_token']}"}

        s2_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "bob@bennett.edu.in",
                "password": "StrongPassword123!",
                "full_name": "Bob",
            },
        )
        s2_headers = {"Authorization": f"Bearer {s2_reg.json()['access_token']}"}

        # 1. Retrieving/reading material must NOT auto-mark Alice's topic as completed
        q_res = await client.post(
            "/api/v1/retrieval/query",
            json={"course_id": cid, "query": "Explain DFA basics"},
            headers=s1_headers,
        )
        assert q_res.status_code == 200
        prog_before = (
            await client.get(f"/api/v1/courses/{cid}/progress", headers=s1_headers)
        ).json()
        assert prog_before["stats"]["completed"] == 0
        assert prog_before["stats"]["in_progress"] == 0

        # 2. Implicit completion (confirm_explicit=False) must be rejected
        implicit_fail = await client.put(
            f"/api/v1/courses/{cid}/topics/{t1['id']}/progress",
            json={"status": "completed", "confirm_explicit": False},
            headers=s1_headers,
        )
        assert implicit_fail.status_code == 422
        assert implicit_fail.json()["error"]["code"] == "EXPLICIT_CONFIRMATION_REQUIRED"

        # 3. Alice updates progress via MCP tools (completes T1, marks T2 in_progress & hard)
        pat_alice = (
            await client.post(
                "/api/v1/mcp-tokens",
                json={"name": "Alice MCP"},
                headers=s1_headers,
            )
        ).json()["raw_token"]

        mcp_app = create_app()
        async with mcp_app.router.lifespan_context(mcp_app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {pat_alice}"},
            ) as alice_http:
                async with streamable_http_client(
                    "http://testserver/mcp", http_client=alice_http
                ) as (r_s, w_s):
                    async with ClientSession(r_s, w_s) as sess:
                        await sess.initialize()

                        # Next topic initially is T1 (T2 and T3 are blocked by prerequisites)
                        rec1 = _extract_json(
                            await sess.call_tool("get_next_learning_topic", {"course_id": cid})
                        )
                        assert rec1["recommended_topic"]["title"] == "DFA Basics"
                        assert rec1["blocked_topics_count"] == 2

                        # Explicitly complete T1
                        upd1 = _extract_json(
                            await sess.call_tool(
                                "update_learning_progress",
                                {
                                    "course_id": cid,
                                    "topic_id": t1["id"],
                                    "status": "completed",
                                    "difficulty": "easy",
                                    "confirm_explicit": True,
                                },
                            )
                        )
                        assert upd1["status"] == "completed"

                        # Mark T2 in_progress + hard + marked_for_revision
                        await sess.call_tool(
                            "update_learning_progress",
                            {
                                "course_id": cid,
                                "topic_id": t2["id"],
                                "status": "in_progress",
                                "difficulty": "hard",
                                "marked_for_revision": True,
                            },
                        )

                        rec2 = _extract_json(
                            await sess.call_tool("get_next_learning_topic", {"course_id": cid})
                        )
                        assert rec2["recommended_topic"]["title"] == "DFA Minimization"
                        assert rec2["reason"] == "continuation"
                        assert rec2["blocked_topics_count"] == 1
                        assert rec2["revision_due_count"] == 1

                        rev = _extract_json(
                            await sess.call_tool("get_revision_topics", {"course_id": cid})
                        )
                        assert len(rev["revision_topics"]) == 1
                        assert rev["revision_topics"][0]["title"] == "DFA Minimization"

                        alice_prog = _extract_json(
                            await sess.call_tool("get_learning_progress", {"course_id": cid})
                        )
                        assert alice_prog["stats"]["completed"] == 1
                        assert alice_prog["stats"]["in_progress"] == 1

            # 4. Bob's progress on the SAME shared course must still be 0 completed, 0 in_progress
            bob_prog = (
                await client.get(f"/api/v1/courses/{cid}/progress", headers=s2_headers)
            ).json()
            assert bob_prog["stats"]["completed"] == 0
            assert bob_prog["stats"]["in_progress"] == 0
            assert bob_prog["stats"]["not_started"] == 3

            bob_next = (
                await client.get(f"/api/v1/courses/{cid}/progress/next-topic", headers=s2_headers)
            ).json()
            assert bob_next["recommended_topic"]["title"] == "DFA Basics"

            # 5. Private Student Notes isolation: Alice creates note -> Bob cannot read/edit/delete
            alice_note = await client.post(
                f"/api/v1/courses/{cid}/notes",
                json={
                    "topic_id": t2["id"],
                    "title": "Alice Secret Exam Trick",
                    "content_md": "Remember Myhill-Nerode equivalence pairs.",
                },
                headers=s1_headers,
            )
            assert alice_note.status_code == 201
            note_id = alice_note.json()["id"]

            bob_notes = (
                await client.get(f"/api/v1/courses/{cid}/notes", headers=s2_headers)
            ).json()
            assert bob_notes == []

            bob_del = await client.delete(f"/api/v1/notes/{note_id}", headers=s2_headers)
            assert bob_del.status_code == 404

            # Even admin cannot view or delete Alice's private note
            admin_del = await client.delete(f"/api/v1/notes/{note_id}", headers=admin_headers)
            assert admin_del.status_code == 404

            # 6. Read-only MCP token (missing mcp:progress) cannot mutate progress
            ro_pat = (
                await client.post(
                    "/api/v1/mcp-tokens",
                    json={"name": "Read Only", "scopes": ["mcp:read"]},
                    headers=s2_headers,
                )
            ).json()["raw_token"]
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {ro_pat}"},
            ) as ro_http:
                async with streamable_http_client("http://testserver/mcp", http_client=ro_http) as (
                    r_s,
                    w_s,
                ):
                    async with ClientSession(r_s, w_s) as sess:
                        await sess.initialize()
                        denied = _extract_json(
                            await sess.call_tool(
                                "update_learning_progress",
                                {"course_id": cid, "topic_id": t1["id"], "status": "completed"},
                            )
                        )
                        assert denied["error"]["code"] == "UNAUTHORIZED"
    finally:
        set_mcp_session_factory(None)
        await mcp_engine.dispose()
