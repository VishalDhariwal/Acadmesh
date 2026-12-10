from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx2
import pptx
import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

from app.core.config import get_settings
from app.local_app import create_local_app
from app.schemas.local_kb import LocalNoteCreate
from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageHierarchy,
    PackageSubtopicEntry,
    PackageTopicEntry,
    PackageUnitEntry,
)
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.ml.embeddings import DeterministicEmbeddingProvider, get_embedding_provider
from app.services.package_service import build_course_package

EXPECTED_LOCAL_MCP_TOOLS = {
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
    "save_personal_note",
    "list_personal_notes",
}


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


def _make_dsa_pptx() -> bytes:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1: Stack vs Queue"
    s1.placeholders[1].text = (
        "Definition: Stack is LIFO supporting O(1) push and pop. "
        "Formula: Queue circular index uses (rear + 1) % capacity. "
        "Example: Evaluate postfix expression 2 3 + using stack."
    )
    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Unit 2: PYQ Trees & Traversals"
    s2.placeholders[1].text = (
        "PYQ End-Sem 2025: Derive height bound of balanced binary search tree."
    )
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


@pytest.mark.asyncio
async def test_desktop_phase4_18_tool_parity_stdio_and_streamable_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify all 18 Local MCP tools over Streamable HTTP and stdio with real MCP SDK."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    monkeypatch.setenv("OCR_ENABLED", "false")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    try:
        embedder = DeterministicEmbeddingProvider(
            model_name="BAAI/bge-small-en-v1.5",
            version="v1.5",
            dimension=384,
        )
        src = tmp_path / "src"
        src.mkdir()
        dsa_pptx = src / "dsa.pptx"
        dsa_pptx.write_bytes(_make_dsa_pptx())
        cn_txt = src / "cn.txt"
        cn_txt.write_text(
            "TCP Three-Way Handshake\nUnselected Computer Networks packet flow.\n",
            encoding="utf-8",
        )

        dsa_pkg = tmp_path / "dsa.studyos.zip"
        build_course_package(
            classification=PackageAcademicClassification(
                university_slug="example-uni",
                university_name="Example Uni",
                program_code="BTECH",
                program_name="B.Tech",
                branch_code="CSE",
                branch_name="CSE",
                academic_year_label="2026-27",
                semester_number=3,
                course_code="CS201",
                course_title="Data Structures and Algorithms",
            ),
            documents=[
                LocalDocumentInput(
                    file_path=str(dsa_pptx),
                    content_type="professor_ppt",
                    title="DSA Core Slides",
                    instructor_name="Prof. Sharma",
                    unit_key="u1",
                    topic_key="t1",
                )
            ],
            output_path=dsa_pkg,
            hierarchy=PackageHierarchy(
                units=[
                    PackageUnitEntry(
                        unit_key="u1",
                        unit_number=1,
                        title="Linear Structures",
                        sequence_order=1,
                    ),
                    PackageUnitEntry(
                        unit_key="u2",
                        unit_number=2,
                        title="Trees & Exam PYQs",
                        sequence_order=2,
                    ),
                ],
                topics=[
                    PackageTopicEntry(
                        topic_key="t1",
                        unit_key="u1",
                        title="Stack and Queue",
                        slug="stack-and-queue",
                        summary_text="LIFO stacks and FIFO queues.",
                        sequence_order=1,
                        subtopics=[
                            PackageSubtopicEntry(title="Array Stack", sequence_order=1),
                            PackageSubtopicEntry(title="Circular Queue", sequence_order=2),
                        ],
                    ),
                    PackageTopicEntry(
                        topic_key="t2",
                        unit_key="u2",
                        title="Binary Search Trees",
                        slug="binary-search-trees",
                        summary_text="Ordered tree search and height bounds.",
                        sequence_order=2,
                        prerequisite_topic_keys=["t1"],
                    ),
                ],
            ),
            vector_encoding="float16",
            created_by_name="Prof. Sharma",
            embedder=embedder,
        )

        cn_pkg = tmp_path / "cn.studyos.zip"
        build_course_package(
            classification=PackageAcademicClassification(
                university_slug="example-uni",
                university_name="Example Uni",
                program_code="BTECH",
                program_name="B.Tech",
                branch_code="CSE",
                branch_name="CSE",
                academic_year_label="2026-27",
                semester_number=3,
                course_code="CS203",
                course_title="Computer Networks",
            ),
            documents=[LocalDocumentInput(file_path=str(cn_txt), content_type="lecture_notes")],
            output_path=cn_pkg,
            vector_encoding="float16",
            embedder=embedder,
        )

        kb_dir = tmp_path / "student_kb"
        store = LocalKnowledgeStore(kb_dir=kb_dir)
        dsa_inst = store.install_shared_package(dsa_pkg, select_for_mcp=True)
        cn_inst = store.install_shared_package(cn_pkg, select_for_mcp=True)
        store.remove_selected_course(cn_inst.course_id)
        store.create_note(
            LocalNoteCreate(
                course_code="CS201",
                title="Personal Stack Tip",
                content_md="Always check stack underflow before pop() in recursion.",
            ),
            embedder=embedder,
        )

        # 1. Local Streamable HTTP MCP Client Test
        local_app = create_local_app(kb_dir=kb_dir)
        async with local_app.router.lifespan_context(local_app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=local_app),
                base_url="http://127.0.0.1:8765",
            ) as mcp_http:
                async with streamable_http_client(
                    "http://127.0.0.1:8765/mcp", http_client=mcp_http
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        tools_resp = await session.list_tools()
                        tool_names = {t.name for t in tools_resp.tools}
                        assert EXPECTED_LOCAL_MCP_TOOLS.issubset(tool_names)
                        assert len(tool_names) >= 18

                        cid = str(dsa_inst.course_id)
                        details = _extract_tool_json(
                            await session.call_tool("get_course_details", {"course_id": cid})
                        )
                        assert details["code"] == "CS201"
                        assert details["selected_for_mcp"] is True

                        outline = _extract_tool_json(
                            await session.call_tool(
                                "get_course_outline",
                                {"course_id": cid, "include_subtopics": True},
                            )
                        )
                        u1_id = outline["units"][0]["id"]
                        t1_id = outline["units"][0]["topics"][0]["id"]
                        t2_id = outline["units"][1]["topics"][0]["id"]
                        assert len(outline["units"][0]["topics"][0]["subtopics"]) == 2

                        u_out = _extract_tool_json(
                            await session.call_tool(
                                "get_unit_outline", {"course_id": cid, "unit_id": u1_id}
                            )
                        )
                        assert u_out["unit"]["title"] == "Linear Structures"

                        t_out = _extract_tool_json(
                            await session.call_tool(
                                "get_topic_outline", {"course_id": cid, "topic_id": t1_id}
                            )
                        )
                        assert t_out["topic"]["title"] == "Stack and Queue"

                        prereq = _extract_tool_json(
                            await session.call_tool(
                                "get_topic_prerequisites", {"course_id": cid, "topic_id": t2_id}
                            )
                        )
                        assert prereq["prerequisites"][0]["topic_id"] == t1_id
                        assert prereq["prerequisites"][0]["student_status"] == "not_started"

                        # Auto-scoped search omitting course_id/course_code -> CS201 only
                        concept = _extract_tool_json(
                            await session.call_tool(
                                "get_concept",
                                {"concept_query": "stack LIFO push pop", "top_k": 4},
                            )
                        )
                        assert concept["total_returned"] >= 1
                        assert all(
                            r["citation"]["course"]["code"] == "CS201" for r in concept["results"]
                        )

                        cn_leak = _extract_tool_json(
                            await session.call_tool(
                                "search_course_material",
                                {"query": "TCP Three-Way Handshake Computer Networks"},
                            )
                        )
                        assert all(
                            r["citation"]["course"]["code"] != "CS203" for r in cn_leak["results"]
                        )

                        for tool_name, args in (
                            ("get_formula_and_derivation", {"query": "circular index capacity"}),
                            ("get_solved_examples", {"query": "evaluate postfix expression"}),
                            ("get_pyqs", {"query": "binary search tree height"}),
                        ):
                            res = _extract_tool_json(await session.call_tool(tool_name, args))
                            assert res["total_returned"] >= 1

                        t_sum = _extract_tool_json(
                            await session.call_tool(
                                "get_topic_summary", {"course_id": cid, "topic_id": t1_id}
                            )
                        )
                        assert t_sum["curated_summary"] == "LIFO stacks and FIFO queues."

                        # Explicit confirmation guardrail
                        bad_prog = _extract_tool_json(
                            await session.call_tool(
                                "update_learning_progress",
                                {
                                    "course_id": cid,
                                    "topic_id": t1_id,
                                    "status": "completed",
                                    "confirm_explicit": False,
                                },
                            )
                        )
                        assert bad_prog["error"]["code"] == "VALIDATION_ERROR"

                        ok_prog = _extract_tool_json(
                            await session.call_tool(
                                "update_learning_progress",
                                {
                                    "course_id": cid,
                                    "topic_id": t1_id,
                                    "status": "completed",
                                    "difficulty": "hard",
                                    "marked_for_revision": True,
                                    "confirm_explicit": True,
                                },
                            )
                        )
                        assert ok_prog["status"] == "completed"

                        prog_sum = _extract_tool_json(
                            await session.call_tool("get_learning_progress", {"course_id": cid})
                        )
                        assert prog_sum["completion_percentage"] == 50.0

                        nxt = _extract_tool_json(
                            await session.call_tool("get_next_learning_topic", {"course_id": cid})
                        )
                        assert nxt["recommended_topic"]["topic_id"] == t2_id

                        rev = _extract_tool_json(
                            await session.call_tool("get_revision_topics", {"course_id": cid})
                        )
                        assert rev["total"] == 1
                        assert rev["topics"][0]["topic_id"] == t1_id

                        saved = _extract_tool_json(
                            await session.call_tool(
                                "save_personal_note",
                                {
                                    "course_code": "CS201",
                                    "title": "Tree Note",
                                    "content_md": "Inorder BST traversal produces sorted sequence.",
                                },
                            )
                        )
                        assert saved["course_code"] == "CS201"
                        listed_notes = _extract_tool_json(
                            await session.call_tool("list_personal_notes", {"course_code": "CS201"})
                        )
                        assert len(listed_notes["notes"]) == 2

        # 2. Real stdio Subprocess MCP Client Test (`local-mcp-stdio` / `studyos-mcp`)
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
            args=["-m", "app.cli", "local-mcp-stdio", "--kb-dir", str(kb_dir)],
            env=sub_env,
        )
        async with stdio_client(server_params) as (stdio_read, stdio_write):
            async with ClientSession(stdio_read, stdio_write) as stdio_session:
                await stdio_session.initialize()
                stdio_tools = {t.name for t in (await stdio_session.list_tools()).tools}
                assert EXPECTED_LOCAL_MCP_TOOLS.issubset(stdio_tools)

                stdio_hit = _extract_tool_json(
                    await stdio_session.call_tool(
                        "get_concept",
                        {"concept_query": "stack underflow recursion LIFO", "top_k": 4},
                    )
                )
                assert stdio_hit["total_returned"] >= 1
                assert stdio_hit["sources_searched"] == ["shared", "local"]
    finally:
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
