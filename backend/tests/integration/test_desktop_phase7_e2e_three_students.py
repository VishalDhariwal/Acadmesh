from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx2
import pptx
import pymupdf as fitz
import pytest
from httpx import ASGITransport, AsyncClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from PIL import Image, ImageDraw, ImageFont

from app.core.config import get_settings
from app.local_app import create_local_app
from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageCourseOffering,
    PackageHierarchy,
    PackageTopicEntry,
    PackageUnitEntry,
)
from app.services.catalog_service import publish_static_catalog
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.ml.embeddings import (
    ONNXBGEEmbeddingProvider,
    get_desktop_embedding_provider,
    get_embedding_provider,
)
from app.services.package_service import build_course_package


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


def _make_dsa_pptx(include_v2_graph_slide: bool = False) -> bytes:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1: Stack vs Queue"
    s1.placeholders[1].text = (
        "University Definition: Stack is LIFO with push and pop in O(1). "
        "Queue is FIFO with enqueue and dequeue in O(1)."
    )
    if include_v2_graph_slide:
        s2 = prs.slides.add_slide(prs.slide_layouts[1])
        s2.shapes.title.text = "Unit 2: Graph Traversals BFS & DFS"
        s2.placeholders[1].text = (
            "Version 2 Addition: BFS explores level-order using a queue; "
            "DFS explores depth-first using a stack or recursion."
        )
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def _make_scanned_pdf(lines: list[str]) -> bytes:
    img = Image.new("RGB", (1400, 460), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=36)
    except TypeError:
        font = ImageFont.load_default()
    y = 48
    for line in lines:
        draw.text((48, y), line, fill=(10, 10, 10), font=font)
        y += 80
    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    pdf_doc = fitz.open()
    page = pdf_doc.new_page(width=1400, height=460)
    page.insert_image(page.rect, stream=png_buf.getvalue())
    out = pdf_doc.tobytes()
    pdf_doc.close()
    return out


@pytest.mark.asyncio
async def test_desktop_phase7_e2e_three_students_and_sidecar_audit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-End Steps 1-7: Rahul, Priya, Arjun + MCP + OCR/ONNX + v1->v2 + Sidecar Audit."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "bge")
    monkeypatch.setenv("EMBEDDING_MODEL_NAME", "BAAI/bge-small-en-v1.5")
    monkeypatch.setenv("EMBEDDING_MODEL_VERSION", "v1.5")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    monkeypatch.setenv("OCR_ENABLED", "true")
    monkeypatch.setenv("OCR_MIN_TEXT_CHARS", "40")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    try:
        onnx_embedder = get_desktop_embedding_provider()
        assert isinstance(onnx_embedder, ONNXBGEEmbeddingProvider)
        if not onnx_embedder.is_cached():
            pytest.skip("ONNX BGE weights not cached locally for offline acceptance run")

        # Step 7 audit: verify lean sidecar entrypoint loads NO torch / psycopg / transformers
        repo_root = Path(__file__).resolve().parents[3]
        sidecar_script = repo_root / "desktop" / "sidecar" / "studyos_sidecar.py"
        audit_proc = subprocess.run(
            [sys.executable, str(sidecar_script), "audit-imports"],
            capture_output=True,
            text=True,
            check=True,
        )
        audit_data = json.loads(audit_proc.stdout)
        assert audit_data["status"] == "ok"
        assert audit_data["loaded_forbidden"] == []

        # Step 1: Contributor processes courses ONCE using CPU ONNX + float16 compact format
        src = tmp_path / "src"
        src.mkdir()
        dsa_v1_ppt = src / "dsa_v1.pptx"
        dsa_v1_ppt.write_bytes(_make_dsa_pptx(False))
        os_txt = src / "os.txt"
        os_txt.write_text("Deadlock & Scheduling\nCoffman four conditions.", encoding="utf-8")
        dbms_txt = src / "dbms.txt"
        dbms_txt.write_text(
            "BCNF Normalization\nEvery determinant is a superkey.",
            encoding="utf-8",
        )
        ml_txt = src / "ml.txt"
        ml_txt.write_text("Gradient Descent\nMinimize loss iteratively.", encoding="utf-8")

        pkg_dir = tmp_path / "pkgs"
        pkg_dir.mkdir()
        dsa_cls = PackageAcademicClassification(
            university_slug="example-uni",
            university_name="Example University",
            program_code="BTECH",
            program_name="B.Tech",
            branch_code="CSE",
            branch_name="Computer Science and Engineering",
            academic_year_label="2026-27",
            semester_number=3,
            course_code="CS201",
            course_title="Data Structures and Algorithms",
            course_version_label="v1.0",
        )
        dsa_hier = PackageHierarchy(
            units=[PackageUnitEntry(unit_key="u1", unit_number=1, title="Linear Structures")],
            topics=[
                PackageTopicEntry(
                    topic_key="t1", unit_key="u1", title="Stack vs Queue", slug="stack-queue"
                )
            ],
        )
        dsa_v1_zip = pkg_dir / "dsa_v1.zip"
        build_course_package(
            classification=dsa_cls,
            documents=[
                LocalDocumentInput(
                    file_path=str(dsa_v1_ppt),
                    content_type="professor_ppt",
                    title="DSA University Slides",
                    instructor_name="Prof. Sharma",
                )
            ],
            output_path=dsa_v1_zip,
            hierarchy=dsa_hier,
            vector_encoding="float16",
            created_by_name="Prof. Sharma",
            embedder=onnx_embedder,
        )

        os_zip = pkg_dir / "os.zip"
        build_course_package(
            classification=PackageAcademicClassification(
                university_slug="example-uni",
                university_name="Example University",
                program_code="BTECH",
                program_name="B.Tech",
                branch_code="CSE",
                branch_name="Computer Science and Engineering",
                academic_year_label="2026-27",
                semester_number=3,
                course_code="CS202",
                course_title="Operating Systems",
            ),
            documents=[LocalDocumentInput(file_path=str(os_txt), content_type="lecture_notes")],
            output_path=os_zip,
            vector_encoding="float16",
            embedder=onnx_embedder,
        )

        dbms_zip = pkg_dir / "dbms.zip"
        build_course_package(
            classification=PackageAcademicClassification(
                university_slug="example-uni",
                university_name="Example University",
                program_code="BTECH",
                program_name="B.Tech",
                branch_code="CSE",
                branch_name="Computer Science and Engineering",
                academic_year_label="2026-27",
                semester_number=3,
                course_code="CS301",
                course_title="Database Management Systems",
                additional_offerings=[
                    PackageCourseOffering(
                        program_code="BTECH",
                        program_name="B.Tech",
                        branch_code="AI-ML",
                        branch_name="AI & ML",
                        academic_year_label="2026-27",
                        semester_number=5,
                    )
                ],
            ),
            documents=[LocalDocumentInput(file_path=str(dbms_txt), content_type="lecture_notes")],
            output_path=dbms_zip,
            vector_encoding="float16",
            embedder=onnx_embedder,
        )

        ml_zip = pkg_dir / "ml.zip"
        build_course_package(
            classification=PackageAcademicClassification(
                university_slug="example-uni",
                university_name="Example University",
                program_code="BTECH",
                program_name="B.Tech",
                branch_code="AI-ML",
                branch_name="AI & ML",
                academic_year_label="2026-27",
                semester_number=5,
                course_code="AI301",
                course_title="Machine Learning",
            ),
            documents=[LocalDocumentInput(file_path=str(ml_txt), content_type="lecture_notes")],
            output_path=ml_zip,
            vector_encoding="float16",
            embedder=onnx_embedder,
        )

        static_dir = tmp_path / "static_cdn"
        publish_static_catalog(
            package_paths=[dsa_v1_zip, os_zip, dbms_zip, ml_zip],
            output_dir=static_dir,
        )

        # Steps 2 & 3: Rahul (CSE Sem 3), Priya (AI-ML Sem 5), Arjun (CSE Sem 3)
        rahul_app = create_local_app(kb_dir=tmp_path / "rahul_kb", catalog_url=str(static_dir))
        priya_app = create_local_app(kb_dir=tmp_path / "priya_kb", catalog_url=str(static_dir))
        arjun_app = create_local_app(kb_dir=tmp_path / "arjun_kb", catalog_url=str(static_dir))

        async with AsyncClient(
            transport=ASGITransport(app=rahul_app), base_url="http://127.0.0.1:8765"
        ) as rc:
            ensure_res = await rc.post("/local/models/ensure")
            assert ensure_res.status_code == 200
            assert ensure_res.json()["status"] == "ready"

            await rc.put(
                "/local/profile",
                json={
                    "university_slug": "example-uni",
                    "program_code": "BTECH",
                    "branch_code": "CSE",
                    "academic_year_label": "2026-27",
                    "current_semester_number": 3,
                    "onboarding_completed": True,
                },
            )
            r_cat = {
                c["course_code"]: c
                for c in (
                    await rc.get("/local/catalog", params={"use_profile_defaults": "true"})
                ).json()
            }
            assert set(r_cat.keys()) == {"CS201", "CS202", "CS301"}
            await rc.post("/local/mcp-courses/add", json={"course_id": r_cat["CS201"]["course_id"]})
            await rc.post("/local/mcp-courses/add", json={"course_id": r_cat["CS202"]["course_id"]})

        async with AsyncClient(
            transport=ASGITransport(app=priya_app), base_url="http://127.0.0.1:8766"
        ) as pc:
            await pc.put(
                "/local/profile",
                json={
                    "university_slug": "example-uni",
                    "program_code": "BTECH",
                    "branch_code": "AI-ML",
                    "academic_year_label": "2026-27",
                    "current_semester_number": 5,
                    "onboarding_completed": True,
                },
            )
            p_cat = {
                c["course_code"]: c
                for c in (
                    await pc.get("/local/catalog", params={"use_profile_defaults": "true"})
                ).json()
            }
            assert set(p_cat.keys()) == {"AI301", "CS301"}
            await pc.post(
                "/local/mcp-courses/download-all",
                json={
                    "course_ids": [
                        p_cat["AI301"]["course_id"],
                        p_cat["CS301"]["course_id"],
                    ]
                },
            )

        async with AsyncClient(
            transport=ASGITransport(app=arjun_app), base_url="http://127.0.0.1:8767"
        ) as ac:
            a_cat = {c["course_code"]: c for c in (await ac.get("/local/catalog")).json()}
            cs201_id = a_cat["CS201"]["course_id"]
            await ac.post("/local/mcp-courses/add", json={"course_id": cs201_id})
            await ac.post("/local/mcp-courses/add", json={"course_id": a_cat["CS301"]["course_id"]})

            # Step 5: Arjun uploads scanned image-only handwritten PDF
            scanned = _make_scanned_pdf(
                [
                    "Arjun Personal DSA Notes",
                    "Stack is LIFO push pop O(1)",
                    "Queue is FIFO enqueue dequeue",
                ]
            )
            up = await ac.post(
                "/local/documents",
                files={"file": ("arjun_handwritten.pdf", scanned, "application/pdf")},
                data={"course_id": cs201_id, "title": "Arjun Handwritten DSA"},
            )
            assert up.status_code == 201

            arjun_store = LocalKnowledgeStore(kb_dir=tmp_path / "arjun_kb")
            outline = arjun_store.get_local_course_outline(UUID(cs201_id))
            assert outline is not None
            t1_id = outline["units"][0]["topics"][0]["id"]  # type: ignore[index]
            arjun_store.update_local_learning_progress(
                course_id=UUID(cs201_id),
                topic_id=UUID(str(t1_id)),
                status="completed",
                confirm_explicit=True,
            )

        # Step 4 & 5: Real MCP queries on Rahul, Priya, Arjun
        async with arjun_app.router.lifespan_context(arjun_app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=arjun_app),
                base_url="http://127.0.0.1:8767",
            ) as mcp_http:
                async with streamable_http_client(
                    "http://127.0.0.1:8767/mcp", http_client=mcp_http
                ) as (r_s, w_s):
                    async with ClientSession(r_s, w_s) as sess:
                        await sess.initialize()
                        comp = _extract_tool_json(
                            await sess.call_tool(
                                "get_concept",
                                {
                                    "concept_query": (
                                        "Compare stack LIFO and queue FIFO from university notes "
                                        "with my personal notes"
                                    ),
                                    "top_k": 4,
                                },
                            )
                        )
                        assert {r["knowledge_source"] for r in comp["results"]} == {
                            "shared",
                            "local",
                        }

        # Step 6: Contributor publishes DSA v2.0 -> Rahul upgrades -> Graph Traversals live via MCP
        dsa_v2_ppt = src / "dsa_v2.pptx"
        dsa_v2_ppt.write_bytes(_make_dsa_pptx(True))
        dsa_v2_zip = pkg_dir / "dsa_v2.zip"
        build_course_package(
            classification=dsa_cls.model_copy(
                update={"course_version_label": "v2.0", "changelog": "Added Graph Traversals"}
            ),
            documents=[
                LocalDocumentInput(
                    file_path=str(dsa_v2_ppt),
                    content_type="professor_ppt",
                    title="DSA University Slides",
                    instructor_name="Prof. Sharma",
                )
            ],
            output_path=dsa_v2_zip,
            hierarchy=dsa_hier,
            vector_encoding="float16",
            created_by_name="Prof. Sharma",
            embedder=onnx_embedder,
        )
        publish_static_catalog(
            package_paths=[dsa_v2_zip, os_zip, dbms_zip, ml_zip],
            output_dir=static_dir,
        )

        async with AsyncClient(
            transport=ASGITransport(app=rahul_app), base_url="http://127.0.0.1:8765"
        ) as rc:
            upds = (await rc.get("/local/updates")).json()
            assert upds["updates_available_count"] == 1
            upg = await rc.post("/local/updates/upgrade-all")
            assert upg.status_code == 200
            assert upg.json()["upgraded_count"] == 1

        async with rahul_app.router.lifespan_context(rahul_app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=rahul_app),
                base_url="http://127.0.0.1:8765",
            ) as mcp_http_r:
                async with streamable_http_client(
                    "http://127.0.0.1:8765/mcp", http_client=mcp_http_r
                ) as (r_s, w_s):
                    async with ClientSession(r_s, w_s) as sess_r:
                        await sess_r.initialize()
                        v2_hit = _extract_tool_json(
                            await sess_r.call_tool(
                                "get_concept",
                                {"concept_query": "Graph Traversals BFS DFS", "top_k": 4},
                            )
                        )
                        assert any("Graph Traversals" in r["text"] for r in v2_hit["results"])
                        assert all(r["knowledge_source"] == "shared" for r in v2_hit["results"])
    finally:
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
