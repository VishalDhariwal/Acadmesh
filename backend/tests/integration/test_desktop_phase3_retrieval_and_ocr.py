from __future__ import annotations

import io
import uuid
from pathlib import Path

import pptx
import pymupdf as fitz
import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image, ImageDraw, ImageFont

from app.core.config import get_settings
from app.local_app import create_local_app
from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageHierarchy,
    PackageTopicEntry,
    PackageUnitEntry,
)
from app.schemas.retrieval import RetrievalQueryRequest
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.ml.embeddings import (
    DeterministicEmbeddingProvider,
    ONNXBGEEmbeddingProvider,
    get_desktop_embedding_provider,
    get_embedding_provider,
)
from app.services.ml.ocr import RapidOCRProvider
from app.services.package_service import build_course_package
from app.services.storage.knowledge_base import (
    CourseDiscoveryFilter,
    KnowledgeStoreBackend,
    LocalSQLiteKnowledgeBackend,
    RetrievalBackend,
)


def _make_dsa_pptx() -> bytes:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1: Stack vs Queue"
    s1.placeholders[1].text = (
        "Definition: A Stack is a LIFO linear data structure supporting push and pop in O(1). "
        "A Queue is a FIFO structure supporting enqueue at rear and dequeue at front in O(1)."
    )
    s1.notes_slide.notes_text_frame.text = "University slide: Stack uses DFS; Queue uses BFS."

    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Unit 2: Previous Year Questions"
    s2.placeholders[1].text = (
        "PYQ End-Sem 2025 (10 Marks): Compare stack and queue using array implementation."
    )
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def _make_scanned_image_only_pdf(lines: list[str]) -> bytes:
    """Create a 1-page PDF containing ONLY a rasterized PNG (zero embedded text layer)."""
    img = Image.new("RGB", (1400, 520), color=(255, 255, 255))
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
    page = pdf_doc.new_page(width=1400, height=520)
    page.insert_image(page.rect, stream=png_buf.getvalue())
    out = pdf_doc.tobytes()
    pdf_doc.close()
    assert fitz.open(stream=out, filetype="pdf")[0].get_text("text").strip() == ""
    return out


@pytest.mark.asyncio
async def test_desktop_phase3_rahul_priya_selected_scoping_and_zero_false_503(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify selected_mcp_courses scoping, shared-package FTS5/vector+intent, and no false 503."""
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
        os_txt = src / "os.txt"
        os_txt.write_text(
            "Deadlock Conditions\nMutual exclusion, hold and wait, no preemption, circular wait.\n",
            encoding="utf-8",
        )
        cn_txt = src / "cn.txt"
        cn_txt.write_text(
            "TCP Three-Way Handshake\n"
            "SYN, SYN-ACK, and ACK packets establish TCP socket sessions.\n",
            encoding="utf-8",
        )
        ml_txt = src / "ml.txt"
        ml_txt.write_text(
            "Gradient Descent\n"
            "Iterative optimization updates parameters using negative gradient.\n",
            encoding="utf-8",
        )

        pkgs = tmp_path / "pkgs"
        pkgs.mkdir()
        dsa_pkg = pkgs / "dsa.zip"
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
                    title="DSA Stack & Queue Lecture",
                    instructor_name="Prof. Sharma",
                )
            ],
            output_path=dsa_pkg,
            hierarchy=PackageHierarchy(
                units=[
                    PackageUnitEntry(unit_key="u1", unit_number=1, title="Linear Structures"),
                    PackageUnitEntry(unit_key="u2", unit_number=2, title="Exam Review"),
                ],
                topics=[
                    PackageTopicEntry(
                        topic_key="t1", unit_key="u1", title="Stack vs Queue", slug="stack-queue"
                    )
                ],
            ),
            vector_encoding="float16",
            created_by_name="Prof. Sharma",
            embedder=embedder,
        )

        os_pkg = pkgs / "os.zip"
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
                course_code="CS202",
                course_title="Operating Systems",
            ),
            documents=[LocalDocumentInput(file_path=str(os_txt), content_type="lecture_notes")],
            output_path=os_pkg,
            vector_encoding="float16",
            embedder=embedder,
        )

        cn_pkg = pkgs / "cn.zip"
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

        ml_pkg = pkgs / "ml.zip"
        build_course_package(
            classification=PackageAcademicClassification(
                university_slug="example-uni",
                university_name="Example Uni",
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
            output_path=ml_pkg,
            vector_encoding="float16",
            embedder=embedder,
        )

        # Rahul downloads DSA, OS, and CN, then unselects CN from selected_mcp_courses
        rahul_kb = tmp_path / "rahul_kb"
        rahul_store = LocalKnowledgeStore(kb_dir=rahul_kb)
        rahul_store.install_shared_package(dsa_pkg, select_for_mcp=True)
        rahul_store.install_shared_package(os_pkg, select_for_mcp=True)
        cn_inst = rahul_store.install_shared_package(cn_pkg, select_for_mcp=True)
        rahul_store.remove_selected_course(cn_inst.course_id)

        rahul_app = create_local_app(kb_dir=rahul_kb)
        async with AsyncClient(
            transport=ASGITransport(app=rahul_app), base_url="http://rahul.local"
        ) as rc:
            # 0 personal notes + source="both" MUST succeed (zero false 503!)
            res_dsa = await rc.post(
                "/local/query",
                json={
                    "query": "Explain the difference between stack and queue from university notes",
                    "source": "both",
                    "top_k": 4,
                },
            )
            assert res_dsa.status_code == 200
            body_dsa = res_dsa.json()
            assert body_dsa["sources_searched"] == ["shared", "local"]
            assert body_dsa["total_returned"] >= 1
            top = body_dsa["results"][0]
            assert top["knowledge_source"] == "shared"
            assert top["citation"]["source_origin"] == "shared_university_library"
            assert top["citation"]["course"]["code"] == "CS201"
            assert top["citation"]["slide_number"] is not None

            # Intent-aware Unit 2 PYQ search boosts Unit 2 PYQ slides accurately
            pyq_res = await rc.post(
                "/local/query",
                json={
                    "query": "Find PYQs from Unit 2",
                    "source": "shared",
                    "intent": "find_pyqs",
                    "top_k": 3,
                },
            )
            assert pyq_res.status_code == 200
            pyq_top = pyq_res.json()["results"][0]
            assert "pyq" in pyq_top["text"].lower() or "previous year" in pyq_top["text"].lower()

            # Querying unselected CN topic WITHOUT course_code must NOT return CN hits
            res_unselected = await rc.post(
                "/local/query",
                json={
                    "query": "TCP Three-Way Handshake SYN SYN-ACK ACK",
                    "source": "both",
                    "top_k": 5,
                },
            )
            assert res_unselected.status_code == 200
            returned_codes = {
                item["citation"]["course"]["code"] for item in res_unselected.json()["results"]
            }
            assert "CS203" not in returned_codes

        # Priya in AI-ML Sem 5 queries only ML
        priya_store = LocalKnowledgeStore(kb_dir=tmp_path / "priya_kb")
        priya_store.install_shared_package(ml_pkg, select_for_mcp=True)
        priya_res = priya_store.query(query="gradient descent optimization", source_scope="both")
        assert priya_res.total_returned >= 1
        assert {r.citation.course.code for r in priya_res.results} == {"AI301"}
    finally:
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()


@pytest.mark.asyncio
async def test_desktop_phase3_scanned_ocr_onnx_and_comparative_both_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify real ONNX + RapidOCR on scanned handwritten PDF, course attach & balanced merge."""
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
            pytest.skip("ONNX BGE model weights not cached locally for offline run")

        src = tmp_path / "src"
        src.mkdir()
        dsa_pptx = src / "dsa_shared.pptx"
        dsa_pptx.write_bytes(_make_dsa_pptx())
        dsa_pkg = tmp_path / "dsa_onnx.studyos.zip"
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
                    title="DSA University Slides",
                    instructor_name="Prof. Sharma",
                )
            ],
            output_path=dsa_pkg,
            vector_encoding="float16",
            created_by_name="Prof. Sharma",
            embedder=onnx_embedder,
        )

        # Arjun downloads DSA shared package
        arjun_kb = tmp_path / "arjun_kb"
        arjun_store = LocalKnowledgeStore(kb_dir=arjun_kb)
        inst_dsa = arjun_store.install_shared_package(dsa_pkg, select_for_mcp=True)

        # Arjun uploads a scanned image-only handwritten-style PDF attached to shared course_id
        scanned_pdf_bytes = _make_scanned_image_only_pdf(
            [
                "Arjun Personal Handwritten Notes",
                "Stack follows LIFO push pop order",
                "Queue follows FIFO enqueue dequeue",
                "Array stack overflow when top reaches max",
            ]
        )
        assert RapidOCRProvider().extract_text(b"") == ""

        arjun_app = create_local_app(kb_dir=arjun_kb)
        async with AsyncClient(
            transport=ASGITransport(app=arjun_app), base_url="http://arjun.local"
        ) as ac:
            up_res = await ac.post(
                "/local/documents",
                files={
                    "file": (
                        "arjun_handwritten_dsa.pdf",
                        scanned_pdf_bytes,
                        "application/pdf",
                    )
                },
                data={
                    "course_id": str(inst_dsa.course_id),
                    "content_type": "lecture_notes",
                    "title": "Arjun Personal DSA Notes",
                },
            )
            assert up_res.status_code == 201
            doc_body = up_res.json()
            # Uploaded personal doc cleanly shares exact course_id with installed CS201 package!
            assert doc_body["course_id"] == str(inst_dsa.course_id)
            assert doc_body["course_code"] == "CS201"
            assert doc_body["chunk_count"] >= 1

            # Comparative query searches BOTH university slides AND Arjun's scanned personal PDF
            comp_res = await ac.post(
                "/local/query",
                json={
                    "query": (
                        "Compare stack and queue from university slides with my personal notes"
                    ),
                    "source": "both",
                    "top_k": 4,
                },
            )
            assert comp_res.status_code == 200
            comp_body = comp_res.json()
            sources_present = {r["knowledge_source"] for r in comp_body["results"]}
            assert sources_present == {"shared", "local"}
            origins_present = {r["citation"]["source_origin"] for r in comp_body["results"]}
            assert origins_present == {"shared_university_library", "personal_local_knowledge"}
            for item in comp_body["results"]:
                if item["knowledge_source"] == "local":
                    assert item["citation"]["document_title"] == "Arjun Personal DSA Notes"
                    assert item["citation"]["contributor_name"] == "Personal Local (Private)"
                    assert item["citation"]["page_number"] == 1
                    assert "lifo" in item["text"].lower() or "fifo" in item["text"].lower()
                else:
                    assert item["citation"]["document_title"] == "DSA University Slides"
                    assert item["citation"]["contributor_name"] == "Prof. Sharma"

        # 0% personal note leakage onto Rahul's separate store
        rahul_store = LocalKnowledgeStore(kb_dir=tmp_path / "rahul_isolated_kb")
        rahul_store.install_shared_package(dsa_pkg, select_for_mcp=True)
        leak_check = rahul_store.query(
            query="Arjun Personal Handwritten Notes overflow",
            source_scope="both",
            embedder=onnx_embedder,
        )
        assert all(r.knowledge_source != "local" for r in leak_check.results)
        assert all("Arjun Personal" not in r.text for r in leak_check.results)

        # Verify KnowledgeStoreBackend & RetrievalBackend Protocol Parity on SQLite backend
        sqlite_backend = LocalSQLiteKnowledgeBackend(arjun_store)
        assert isinstance(sqlite_backend, KnowledgeStoreBackend)
        assert isinstance(sqlite_backend, RetrievalBackend)
        listed = await sqlite_backend.list_courses(
            CourseDiscoveryFilter(branch="CSE", selected_only=True)
        )
        assert len(listed) == 1
        assert listed[0]["code"] == "CS201"
        assert listed[0]["shared_package_installed"] is True
        assert listed[0]["personal_documents_count"] == 1

        ret_res = await sqlite_backend.retrieve(
            RetrievalQueryRequest(
                course_id=uuid.UUID(str(inst_dsa.course_id)),
                query="stack LIFO queue FIFO",
                source="both",
                top_k=4,
            )
        )
        assert ret_res.source == "both"
        assert ret_res.sources_searched == ["shared", "local"]
        assert ret_res.total_returned >= 2
    finally:
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
