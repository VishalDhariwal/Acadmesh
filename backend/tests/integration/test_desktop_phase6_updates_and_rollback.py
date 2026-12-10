from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.local_app import create_local_app
from app.schemas.local_kb import LocalNoteCreate
from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageHierarchy,
    PackageTopicEntry,
    PackageUnitEntry,
)
from app.services.catalog_service import publish_static_catalog
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.ml.embeddings import DeterministicEmbeddingProvider, get_embedding_provider
from app.services.package_service import build_course_package


@pytest.mark.asyncio
async def test_desktop_phase6_dsa_v1_to_v2_upgrade_preserves_personal_notes_and_progress(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify v1 -> v2 upgrade preserves personal notes/PDFs + progress and supports rollback."""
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
        dsa_v1_doc = src / "dsa_v1.txt"
        dsa_v1_doc.write_text(
            "Stack and Queue Basics\nStack is LIFO and Queue is FIFO.\n",
            encoding="utf-8",
        )
        dsa_v2_doc = src / "dsa_v2.txt"
        dsa_v2_doc.write_text(
            "Stack and Queue Basics\nStack is LIFO and Queue is FIFO.\n\n"
            "Graph Traversals\nBFS uses a queue while DFS uses a stack or recursion.\n",
            encoding="utf-8",
        )
        os_doc = src / "os.txt"
        os_doc.write_text("Operating Systems\nProcess states and scheduling.\n", encoding="utf-8")

        dsa_cls_v1 = PackageAcademicClassification(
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
            course_version_label="v1.0",
            changelog="Initial release",
        )
        hier_v1 = PackageHierarchy(
            units=[PackageUnitEntry(unit_key="u1", unit_number=1, title="Linear Structures")],
            topics=[
                PackageTopicEntry(
                    topic_key="t1",
                    unit_key="u1",
                    title="Stack and Queue",
                    slug="stack-and-queue",
                )
            ],
        )
        os_cls = PackageAcademicClassification(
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
            course_version_label="v1.0",
        )

        pkg_v1_dir = tmp_path / "pkgs_v1"
        pkg_v1_dir.mkdir()
        dsa_v1_zip = pkg_v1_dir / "dsa_v1.studyos.zip"
        os_zip = pkg_v1_dir / "os.studyos.zip"
        build_course_package(
            classification=dsa_cls_v1,
            documents=[LocalDocumentInput(file_path=str(dsa_v1_doc), content_type="lecture_notes")],
            output_path=dsa_v1_zip,
            hierarchy=hier_v1,
            vector_encoding="float16",
            embedder=embedder,
        )
        build_course_package(
            classification=os_cls,
            documents=[LocalDocumentInput(file_path=str(os_doc), content_type="lecture_notes")],
            output_path=os_zip,
            vector_encoding="float16",
            embedder=embedder,
        )

        static_dir = tmp_path / "static_catalog"
        cat_v1 = publish_static_catalog(package_paths=[dsa_v1_zip, os_zip], output_dir=static_dir)
        cs201_id = str(next(c.course_id for c in cat_v1.courses if c.course_code == "CS201"))
        cs202_id = str(next(c.course_id for c in cat_v1.courses if c.course_code == "CS202"))

        arjun_kb = tmp_path / "arjun_kb"
        app = create_local_app(
            kb_dir=arjun_kb,
            catalog_url=str(static_dir),
            check_package_model_compatibility=False,
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://arjun.local"
        ) as client:
            # Arjun installs CS201 v1.0 & CS202 v1.0
            dl = await client.post(
                "/local/mcp-courses/download-all",
                json={"course_ids": [cs201_id, cs202_id]},
            )
            assert dl.status_code == 200
            assert dl.json()["succeeded_count"] == 2

            # Arjun adds private personal document + note + marks t1 completed
            personal_res = await client.post(
                "/local/documents",
                files={"file": ("arjun_notes.txt", b"Arjun secret stack mnemonic.", "text/plain")},
                data={"course_id": cs201_id, "title": "Arjun Personal DSA Doc"},
            )
            assert personal_res.status_code == 201
            store = LocalKnowledgeStore(kb_dir=arjun_kb)
            store.create_note(
                LocalNoteCreate(
                    course_code="CS201",
                    title="Arjun Revision Trick",
                    content_md="Always check empty stack before pop.",
                ),
                embedder=embedder,
            )
            outline = store.get_local_course_outline(__import__("uuid").UUID(cs201_id))
            assert outline is not None
            t1_id = outline["units"][0]["topics"][0]["id"]  # type: ignore[index]
            store.update_local_learning_progress(
                course_id=__import__("uuid").UUID(cs201_id),
                topic_id=__import__("uuid").UUID(t1_id),
                status="completed",
                difficulty="hard",
                marked_for_revision=True,
                confirm_explicit=True,
            )

            # Professor publishes CS201 v2.0 (OS stays v1.0)
            dsa_v2_zip = tmp_path / "dsa_v2.studyos.zip"
            build_course_package(
                classification=dsa_cls_v1.model_copy(
                    update={
                        "course_version_label": "v2.0",
                        "changelog": "Added Graph Traversals (BFS & DFS).",
                    }
                ),
                documents=[
                    LocalDocumentInput(file_path=str(dsa_v2_doc), content_type="lecture_notes")
                ],
                output_path=dsa_v2_zip,
                hierarchy=PackageHierarchy(
                    units=[
                        PackageUnitEntry(unit_key="u1", unit_number=1, title="Linear Structures"),
                        PackageUnitEntry(unit_key="u2", unit_number=2, title="Graphs"),
                    ],
                    topics=[
                        PackageTopicEntry(
                            topic_key="t1",
                            unit_key="u1",
                            title="Stack and Queue",
                            slug="stack-and-queue",
                        ),
                        PackageTopicEntry(
                            topic_key="t2",
                            unit_key="u2",
                            title="Graph Traversals",
                            slug="graph-traversals",
                        ),
                    ],
                ),
                vector_encoding="float16",
                embedder=embedder,
            )
            publish_static_catalog(package_paths=[dsa_v2_zip, os_zip], output_dir=static_dir)

            # Check updates -> ONLY CS201 shows update available v1.0 -> v2.0
            upd_res = await client.get("/local/updates")
            assert upd_res.status_code == 200
            upd_body = upd_res.json()
            assert upd_body["updates_available_count"] == 1
            assert upd_body["updates"][0]["course_code"] == "CS201"
            assert upd_body["updates"][0]["installed_version_label"] == "v1.0"
            assert upd_body["updates"][0]["latest_version_label"] == "v2.0"
            assert "Graph Traversals" in upd_body["updates"][0]["changelog"]

            # Upgrade all outdated packages
            upg_all = await client.post("/local/updates/upgrade-all")
            assert upg_all.status_code == 200
            assert upg_all.json()["upgraded_count"] == 1
            pkg_after = upg_all.json()["items"][0]["installed_package"]
            assert pkg_after["version_label"] == "v2.0"
            assert pkg_after["has_rollback_backup"] is True
            assert pkg_after["backup_version_label"] == "v1.0"

            # New v2.0 Graph Traversals content is searchable
            q_v2 = await client.post(
                "/local/query",
                json={"query": "Graph Traversals BFS DFS", "source": "both"},
            )
            assert q_v2.status_code == 200
            assert any("Graph Traversals" in r["text"] for r in q_v2.json()["results"])

            # Personal doc, note, and learning progress remain 100% preserved!
            docs_after = (await client.get("/local/documents")).json()
            notes_after = (await client.get("/local/notes")).json()
            assert len(docs_after) == 1
            assert len(notes_after) == 1
            prog_after = store.get_local_learning_progress(__import__("uuid").UUID(cs201_id))
            assert prog_after is not None
            assert prog_after["completed_count"] == 1
            assert prog_after["topics"][0]["difficulty"] == "hard"  # type: ignore[index]

            # Rollback CS201 v2.0 -> v1.0 cleanly
            rb_res = await client.post(f"/local/packages/{cs201_id}/rollback")
            assert rb_res.status_code == 200
            assert rb_res.json()["version_label"] == "v1.0"
            assert rb_res.json()["has_rollback_backup"] is False
            assert len((await client.get("/local/documents")).json()) == 1
            assert len((await client.get("/local/notes")).json()) == 1
            prog_rb = store.get_local_learning_progress(__import__("uuid").UUID(cs201_id))
            assert prog_rb is not None
            assert prog_rb["completed_count"] == 1
    finally:
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
