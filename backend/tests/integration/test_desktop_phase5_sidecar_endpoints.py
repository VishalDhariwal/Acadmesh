from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.local_app import create_local_app
from app.schemas.packages import LocalDocumentInput, PackageAcademicClassification
from app.services.catalog_service import publish_static_catalog
from app.services.ml.embeddings import DeterministicEmbeddingProvider, get_embedding_provider
from app.services.package_service import build_course_package


@pytest.mark.asyncio
async def test_desktop_phase5_catalog_tree_and_contributor_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify /local/catalog/tree and /local/contributor/export-package for Desktop UI."""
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
        doc_path = tmp_path / "dsa_notes.txt"
        doc_path.write_text(
            "Stack LIFO push pop O(1). Queue FIFO enqueue dequeue.", encoding="utf-8"
        )
        pkg_path = tmp_path / "dsa.studyos.zip"
        build_course_package(
            classification=PackageAcademicClassification(
                university_slug="example-uni",
                university_name="Example University",
                program_code="BTECH",
                program_name="B.Tech",
                branch_code="CSE",
                branch_name="Computer Science",
                academic_year_label="2026-27",
                semester_number=3,
                course_code="CS201",
                course_title="Data Structures",
            ),
            documents=[LocalDocumentInput(file_path=str(doc_path), content_type="lecture_notes")],
            output_path=pkg_path,
            embedder=embedder,
        )
        cat_dir = tmp_path / "cat"
        publish_static_catalog(package_paths=[pkg_path], output_dir=cat_dir)

        app = create_local_app(kb_dir=tmp_path / "desktop_kb", catalog_url=str(cat_dir))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765"
        ) as client:
            tree_res = await client.get("/local/catalog/tree")
            assert tree_res.status_code == 200
            tree_json = tree_res.json()
            assert tree_json["universities"][0]["programs"][0]["branches"][0]["code"] == "CSE"

            exp_res = await client.post(
                "/local/contributor/export-package",
                files={"files": ("dsa_notes.txt", doc_path.read_bytes(), "text/plain")},
                data={
                    "university_slug": "example-uni",
                    "university_name": "Example University",
                    "program_code": "BTECH",
                    "program_name": "B.Tech",
                    "branch_code": "CSE",
                    "academic_year_label": "2026-27",
                    "semester_number": "3",
                    "course_code": "CS201",
                    "course_title": "Data Structures",
                    "self_check_query": "Stack LIFO",
                },
            )
            assert exp_res.status_code == 200
            exp_body = exp_res.json()
            assert exp_body["self_check"]["valid"] is True
            assert Path(exp_body["output_path"]).is_file()
    finally:
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
