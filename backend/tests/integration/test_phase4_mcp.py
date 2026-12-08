from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from typing import Any

import httpx2
import pptx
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


def _make_automata_pptx() -> bytes:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1: DFA Minimization"
    s1.placeholders[1].text = (
        "Definition: DFA minimization merges equivalent states using Myhill-Nerode "
        "equivalence classes to obtain the unique minimal DFA."
    )
    s1.notes_slide.notes_text_frame.text = (
        "Professor note: Remove unreachable states first, "
        "then partition accepting vs non-accepting."
    )

    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Solved Example: Minimize 4-State DFA"
    s2.placeholders[1].text = (
        "Solved Example 1: Minimize DFA over {a,b}. Initial partition {q3}, {q0,q1,q2}. "
        "Formula: delta*(q, w) equivalence."
    )

    s3 = prs.slides.add_slide(prs.slide_layouts[1])
    s3.shapes.title.text = "Unit 3: Chomsky Normal Form Theorem"
    s3.placeholders[
        1
    ].text = "Theorem and Proof: Every CFG without epsilon derives CNF rules A -> BC or A -> a."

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
async def test_phase4_remote_mcp_streamable_http_and_auth_lifecycle(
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
        # 1. Seed Admin + Automata Theory course + Draft hidden course + PPTX + PYQ
        await create_or_promote_admin(
            db_session,
            email="admin@bennett.edu.in",
            password="AdminPassword123!",
            full_name="Prof. Admin",
        )
        admin_login = await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
        )
        admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

        c_auto = (
            await client.post(
                "/api/v1/courses",
                json={"code": "CS301", "title": "Automata Theory", "is_published": True},
                headers=admin_headers,
            )
        ).json()
        await client.post(
            "/api/v1/courses",
            json={"code": "CS999", "title": "Draft Internal Course", "is_published": False},
            headers=admin_headers,
        )

        u1 = (
            await client.post(
                f"/api/v1/courses/{c_auto['id']}/units",
                json={"unit_number": 1, "title": "Finite Automata"},
                headers=admin_headers,
            )
        ).json()
        u3 = (
            await client.post(
                f"/api/v1/courses/{c_auto['id']}/units",
                json={"unit_number": 3, "title": "Context-Free Grammars"},
                headers=admin_headers,
            )
        ).json()
        t_dfa = (
            await client.post(
                f"/api/v1/units/{u1['id']}/topics",
                json={"title": "DFA Minimization", "summary_text": "Myhill-Nerode state reduction"},
                headers=admin_headers,
            )
        ).json()
        t_cfg = (
            await client.post(
                f"/api/v1/units/{u3['id']}/topics",
                json={"title": "CFG Simplification"},
                headers=admin_headers,
            )
        ).json()
        await client.post(
            f"/api/v1/topics/{t_cfg['id']}/subtopics",
            json={"title": "Chomsky Normal Form"},
            headers=admin_headers,
        )
        await client.put(
            f"/api/v1/topics/{t_cfg['id']}/prerequisites",
            json={
                "prerequisites": [{"prerequisite_topic_id": t_dfa["id"], "strength": "required"}]
            },
            headers=admin_headers,
        )

        await client.post(
            f"/api/v1/courses/{c_auto['id']}/documents",
            files={
                "file": (
                    "automata_slides.pptx",
                    _make_automata_pptx(),
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                )
            },
            data={"title": "Prof. Automata Slides", "content_type": "professor_ppt"},
            headers=admin_headers,
        )
        await client.post(
            f"/api/v1/courses/{c_auto['id']}/documents",
            files={
                "file": (
                    "pyqs.txt",
                    b"Q.1 [10 Marks] (2024): Minimize the DFA and convert grammar to CNF.",
                    "text/plain",
                )
            },
            data={"title": "Unit 3 PYQ Paper", "content_type": "pyq", "unit_id": u3["id"]},
            headers=admin_headers,
        )
        assert await process_next_job(db_session, worker_id="test-worker") is True
        assert await process_next_job(db_session, worker_id="test-worker") is True

        # 2. Student registers & generates PAT
        stu_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "student@bennett.edu.in",
                "password": "StrongPassword123!",
                "full_name": "Student One",
            },
        )
        stu_headers = {"Authorization": f"Bearer {stu_reg.json()['access_token']}"}

        pat_res = await client.post(
            "/api/v1/mcp-tokens",
            json={"name": "Cursor Laptop", "scopes": ["mcp:read", "mcp:progress"]},
            headers=stu_headers,
        )
        assert pat_res.status_code == 201
        raw_pat = pat_res.json()["raw_token"]
        pat_id = pat_res.json()["token"]["id"]
        assert raw_pat.startswith("stu_live_")

        # 3. Verify unauthenticated /mcp is rejected with 401 before Streamable HTTP
        mcp_app = create_app()
        async with mcp_app.router.lifespan_context(mcp_app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_app),
                base_url="http://testserver",
            ) as unauth_http:
                unauth_resp = await unauth_http.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}
                )
                assert unauth_resp.status_code == 401
                assert "resource_metadata" in unauth_resp.headers.get("www-authenticate", "")

            # 4. Connect real MCP ClientSession over Streamable HTTP with student PAT
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {raw_pat}"},
            ) as authed_http:
                async with streamable_http_client(
                    "http://testserver/mcp", http_client=authed_http
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        init = await session.initialize()
                        assert init.server_info.name == "StudyOS"

                        tools_resp = await session.list_tools()
                        tool_names = {t.name for t in tools_resp.tools}
                        assert {
                            "list_courses",
                            "get_course_details",
                            "get_course_outline",
                            "get_unit_outline",
                            "get_topic_outline",
                            "get_topic_prerequisites",
                            "search_course_material",
                            "get_concept",
                            "get_formula_and_derivation",
                            "get_solved_examples",
                            "get_pyqs",
                            "get_topic_summary",
                            "get_learning_progress",
                            "update_learning_progress",
                            "get_next_learning_topic",
                            "get_revision_topics",
                        }.issubset(tool_names)
                        assert len(tool_names) == 16

                        # Course discovery
                        courses_data = _extract_tool_json(
                            await session.call_tool("list_courses", {})
                        )
                        assert courses_data["total"] == 1
                        assert courses_data["courses"][0]["code"] == "CS301"

                        details_data = _extract_tool_json(
                            await session.call_tool(
                                "get_course_details", {"course_id": c_auto["id"]}
                            )
                        )
                        assert "professor_ppt" in details_data["available_content_types"]
                        assert "pyq" in details_data["available_content_types"]

                        outline_data = _extract_tool_json(
                            await session.call_tool(
                                "get_course_outline",
                                {"course_id": c_auto["id"], "include_subtopics": True},
                            )
                        )
                        assert len(outline_data["units"]) == 2
                        assert (
                            outline_data["units"][1]["topics"][0]["subtopics"][0]["title"]
                            == "Chomsky Normal Form"
                        )

                        # Academic structure tools
                        unit_data = _extract_tool_json(
                            await session.call_tool(
                                "get_unit_outline", {"course_id": c_auto["id"], "unit_id": u1["id"]}
                            )
                        )
                        assert unit_data["unit"]["title"] == "Finite Automata"

                        topic_data = _extract_tool_json(
                            await session.call_tool(
                                "get_topic_outline",
                                {"course_id": c_auto["id"], "topic_id": t_dfa["id"]},
                            )
                        )
                        assert topic_data["topic"]["title"] == "DFA Minimization"

                        prereq_data = _extract_tool_json(
                            await session.call_tool(
                                "get_topic_prerequisites",
                                {"course_id": c_auto["id"], "topic_id": t_cfg["id"]},
                            )
                        )
                        assert prereq_data["prerequisites"][0]["title"] == "DFA Minimization"

                        # Retrieval tools with citations
                        concept_data = _extract_tool_json(
                            await session.call_tool(
                                "get_concept",
                                {
                                    "course_id": c_auto["id"],
                                    "concept_query": (
                                        "Explain DFA minimization using professor notes"
                                    ),
                                },
                            )
                        )
                        assert concept_data["total_returned"] >= 1
                        assert (
                            concept_data["results"][0]["citation"]["document_title"]
                            == "Prof. Automata Slides"
                        )
                        assert concept_data["results"][0]["citation"]["slide_number"] == 1

                        pyq_data = _extract_tool_json(
                            await session.call_tool(
                                "get_pyqs",
                                {"course_id": c_auto["id"], "unit_id": u3["id"]},
                            )
                        )
                        assert pyq_data["total_returned"] >= 1
                        assert (
                            pyq_data["results"][0]["citation"]["document_title"]
                            == "Unit 3 PYQ Paper"
                        )
                        assert pyq_data["results"][0]["citation"]["page_number"] is None

                        summary_data = _extract_tool_json(
                            await session.call_tool(
                                "get_topic_summary",
                                {"course_id": c_auto["id"], "topic_id": t_dfa["id"]},
                            )
                        )
                        assert summary_data["curated_summary"] == "Myhill-Nerode state reduction"

                        # Invalid input returns structured MCP error
                        bad_data = _extract_tool_json(
                            await session.call_tool(
                                "get_course_details", {"course_id": "not-a-uuid"}
                            )
                        )
                        assert bad_data["error"]["code"] == "VALIDATION_ERROR"

            # 5. Revoke PAT and assert immediate 401 on /mcp
            revoke = await client.delete(f"/api/v1/mcp-tokens/{pat_id}", headers=stu_headers)
            assert revoke.status_code == 200
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {raw_pat}"},
            ) as revoked_http:
                revoked_resp = await revoked_http.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}
                )
                assert revoked_resp.status_code == 401

            # 6. OAuth 2.1 + PKCE discovery & token flow check
            prm = await client.get("/.well-known/oauth-protected-resource")
            assert prm.status_code == 200
            assert prm.json()["resource"].endswith("/mcp")

            asm = await client.get("/.well-known/oauth-authorization-server")
            assert asm.status_code == 200
            assert "S256" in asm.json()["code_challenge_methods_supported"]

            reg_cli = await client.post(
                "/oauth/register",
                json={"client_name": "Web AI", "redirect_uris": ["https://client.example/cb"]},
            )
            assert reg_cli.status_code == 201
            oauth_client_id = reg_cli.json()["client_id"]

            verifier = "studyos_pkce_verifier_secret_string_for_testing_123456"
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                .rstrip(b"=")
                .decode("ascii")
            )
            authz = await client.post(
                "/oauth/authorize",
                json={
                    "client_id": oauth_client_id,
                    "redirect_uri": "https://client.example/cb",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "scope": "mcp:read",
                    "state": "xyz",
                },
                headers=stu_headers,
            )
            assert authz.status_code == 200
            code = authz.json()["code"]

            tok_res = await client.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": oauth_client_id,
                    "redirect_uri": "https://client.example/cb",
                    "code_verifier": verifier,
                },
            )
            assert tok_res.status_code == 200
            oauth_jwt = tok_res.json()["access_token"]

            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {oauth_jwt}"},
            ) as oauth_http:
                async with streamable_http_client(
                    "http://testserver/mcp", http_client=oauth_http
                ) as (read_s, write_s):
                    async with ClientSession(read_s, write_s) as oauth_session:
                        await oauth_session.initialize()
                        res_courses = _extract_tool_json(
                            await oauth_session.call_tool("list_courses", {})
                        )
                        assert res_courses["total"] == 1
    finally:
        set_mcp_session_factory(None)
        await mcp_engine.dispose()
