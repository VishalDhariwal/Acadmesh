from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
from uuid import UUID

import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.config import get_settings
from app.models.academic import AcademicYear
from app.schemas.local_kb import LocalCourseCreate, LocalNoteCreate, LocalStudentProfileUpdate
from app.services.auth_service import create_or_promote_admin
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.ml.embeddings import (
    BGEEmbeddingProvider,
    ONNXBGEEmbeddingProvider,
    get_embedding_model_status,
    get_embedding_provider,
)
from app.services.storage.knowledge_base import (
    CourseDiscoveryFilter,
    LocalSQLiteKnowledgeBackend,
    PostgresPGVectorBackend,
)


@pytest.mark.asyncio
async def test_desktop_phase1_branch_hierarchy_and_coexisting_backends(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Desktop Phase 1: AcademicBranch CRUD/discovery + PG & SQLite FTS5 backends."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    try:
        # 1. Seed Admin, Program (B.Tech), Branches (CSE vs AI-ML), Year, Sem 5
        admin = await create_or_promote_admin(
            db_session,
            email="admin@bennett.edu.in",
            password="AdminPassword123!",
            full_name="University Admin",
        )
        admin_token = (
            await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
            )
        ).json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        btech = (
            await client.post(
                "/api/v1/programs",
                json={"name": "Bachelor of Technology", "code": "BTECH", "degree_type": "B.Tech"},
                headers=admin_headers,
            )
        ).json()

        cse_branch = (
            await client.post(
                "/api/v1/branches",
                json={"program_id": btech["id"], "name": "Computer Science", "code": "CSE"},
                headers=admin_headers,
            )
        ).json()
        aiml_branch = (
            await client.post(
                "/api/v1/branches",
                json={"program_id": btech["id"], "name": "AI & Machine Learning", "code": "AI-ML"},
                headers=admin_headers,
            )
        ).json()

        branches_list = (
            await client.get(f"/api/v1/branches?program_id={btech['id']}", headers=admin_headers)
        ).json()
        assert {b["code"] for b in branches_list} == {"CSE", "AI-ML"}

        # Public academic-options exposes branches cleanly without requiring login
        options = (await client.get("/api/v1/auth/academic-options")).json()
        assert {b["code"] for b in options["branches"]} == {"CSE", "AI-ML"}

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
                    "program_id": btech["id"],
                    "academic_year_id": str(yr.id),
                    "number": 5,
                    "label": "Semester 5",
                },
                headers=admin_headers,
            )
        ).json()

        # CSE-specific course, AI-ML-specific course, and common core course (branch_id=None)
        cs_course = (
            await client.post(
                "/api/v1/courses",
                json={
                    "program_id": btech["id"],
                    "branch_id": cse_branch["id"],
                    "semester_id": sem5["id"],
                    "code": "CS301",
                    "title": "Operating Systems",
                    "is_published": True,
                },
                headers=admin_headers,
            )
        ).json()
        aiml_course = (
            await client.post(
                "/api/v1/courses",
                json={
                    "program_id": btech["id"],
                    "branch_id": aiml_branch["id"],
                    "semester_id": sem5["id"],
                    "code": "AI301",
                    "title": "Supervised Learning",
                    "is_published": True,
                },
                headers=admin_headers,
            )
        ).json()
        core_course = (
            await client.post(
                "/api/v1/courses",
                json={
                    "program_id": btech["id"],
                    "branch_id": None,
                    "semester_id": sem5["id"],
                    "code": "HU301",
                    "title": "Engineering Economics",
                    "is_published": True,
                },
                headers=admin_headers,
            )
        ).json()
        assert cs_course["branch_code"] == "CSE"
        assert aiml_course["branch_code"] == "AI-ML"
        assert core_course["branch_id"] is None

        # Register Rahul (B.Tech -> CSE -> Sem 5) and verify branch-aware discovery
        stu_res = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "rahul@bennett.edu.in",
                "password": "StudentPassword123!",
                "full_name": "Rahul Student",
                "program_id": btech["id"],
                "branch_id": cse_branch["id"],
                "admission_batch_year": 2024,
                "current_academic_year_id": str(yr.id),
                "current_semester_number": 5,
            },
        )
        assert stu_res.status_code == 201, stu_res.text
        rahul_headers = {"Authorization": f"Bearer {stu_res.json()['access_token']}"}
        rahul_user_id = UUID(stu_res.json()["user"]["id"])

        prof = (await client.get("/api/v1/auth/profile", headers=rahul_headers)).json()
        assert prof["branch_code"] == "CSE"
        assert prof["branch_name"] == "Computer Science"

        discovered = (await client.get("/api/v1/courses", headers=rahul_headers)).json()
        codes = {c["code"] for c in discovered}
        assert codes == {"CS301", "HU301"}

        # 2. Verify PostgresPGVectorBackend & LocalSQLiteKnowledgeBackend coexist cleanly
        rahul_ctx = CurrentUser(
            id=rahul_user_id,
            university_id=admin.university_id,
            email="rahul@bennett.edu.in",
            full_name="Rahul Student",
            roles=frozenset({"student"}),
            is_active=True,
        )
        pg_backend = PostgresPGVectorBackend(db_session, rahul_ctx)
        pg_listed = await pg_backend.list_courses(
            CourseDiscoveryFilter(branch_id=UUID(cse_branch["id"]))
        )
        assert {c["code"] for c in pg_listed} == {"CS301", "HU301"}

        # Local SQLite store: onboarding profile, course selection, FTS5+vector search,
        # reprocess, and delete (ensuring complete vector/FTS cleanup)
        kb_dir = tmp_path / "rahul_local_kb"
        store = LocalKnowledgeStore(kb_dir=kb_dir)
        saved_profile = store.save_student_profile(
            LocalStudentProfileUpdate(
                university_slug="bennett-university",
                university_name="Bennett University",
                program_code="BTECH",
                program_name="Bachelor of Technology",
                branch_code="CSE",
                branch_name="Computer Science",
                admission_batch_year=2024,
                academic_year_label="2026-27",
                current_semester_number=5,
                onboarding_completed=True,
            )
        )
        assert saved_profile.onboarding_completed is True
        assert saved_profile.branch_code == "CSE"

        lc = store.create_or_get_course(
            LocalCourseCreate(
                code="CS301",
                title="Operating Systems",
                program_name="B.Tech",
                branch_code="CSE",
                branch_name="Computer Science",
                semester_number=5,
            )
        )
        store.add_selected_course(
            course_id=lc.id,
            course_code=lc.code,
            course_title=lc.title,
            knowledge_source="local",
        )
        local_backend = LocalSQLiteKnowledgeBackend(store)
        selected = await local_backend.get_selected_courses()
        assert len(selected) == 1
        assert selected[0].course_code == "CS301"

        doc = store.ingest_document(
            course_code="CS301",
            course_title="Operating Systems",
            filename="stack_and_scheduler_notes.txt",
            raw_bytes=(
                b"CPU Scheduling & Stack Frame Notes\n\n"
                b"Multilevel feedback queue scheduling moves interactive jobs cleanly between "
                b"priority queues. Call stack frame pointer saves return address cleanly.\n"
            ),
            content_type="lecture_notes",
            title="Scheduler & Stack Notes",
        )
        store.create_note(
            LocalNoteCreate(
                course_code="CS301",
                title="Semaphore Trick",
                content_md="Binary semaphore acts like a mutex with wait and signal operations.",
            )
        )

        # Verify float32 embedding_blob AND FTS5 virtual table populated cleanly
        with sqlite3.connect(str(store.db_path)) as conn:
            blob_cnt = conn.execute(
                "SELECT COUNT(*) FROM local_chunks WHERE embedding_blob IS NOT NULL"
            ).fetchone()[0]
            fts_cnt = conn.execute("SELECT COUNT(*) FROM local_personal_chunks_fts").fetchone()[0]
            assert blob_cnt >= 2
            assert fts_cnt >= 2

        q_res = await local_backend.query_local(
            query="multilevel feedback queue priority scheduling",
            course_code="CS301",
            top_k=4,
        )
        assert q_res.total_returned >= 1
        assert q_res.results[0].scores.fts_rank is not None
        assert q_res.results[0].scores.vector_rank is not None
        assert "multilevel feedback queue" in q_res.results[0].text.lower()

        # Reprocess & Delete removes associated chunks, vectors, and FTS5 entries
        reproc = store.reprocess_document(doc.id)
        assert reproc.chunk_count >= 1
        assert store.delete_document(doc.id) is True

        after_delete = await local_backend.query_local(
            query="multilevel feedback queue", course_code="CS301", top_k=4
        )
        assert all("multilevel feedback queue" not in r.text.lower() for r in after_delete.results)

        # Legacy JSON-only migration backfill test
        with sqlite3.connect(str(store.db_path)) as conn:
            conn.execute("UPDATE local_chunks SET embedding_blob = NULL")
            conn.execute("DELETE FROM local_personal_chunks_fts")
            conn.commit()
        migrated_store = LocalKnowledgeStore(kb_dir=kb_dir)
        with sqlite3.connect(str(migrated_store.db_path)) as conn:
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM local_chunks WHERE embedding_blob IS NOT NULL"
                ).fetchone()[0]
                >= 1
            )
            assert conn.execute("SELECT COUNT(*) FROM local_personal_chunks_fts").fetchone()[0] >= 1

        health = migrated_store.get_health()
        assert health.fts5_enabled is True
        assert health.selected_courses_count == 1
        assert json.loads(health.model_dump_json())["vector_backend"] in {
            "numpy_float32",
            "sqlite_vec",
        }
    finally:
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()


def test_desktop_phase1_onnx_bge_vector_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify ONNX Runtime BGE-small-en-v1.5 matches PyTorch BGE normalized vectors."""
    onnx_cache = tmp_path / "model-cache"
    onnx_provider = ONNXBGEEmbeddingProvider(
        model_name="BAAI/bge-small-en-v1.5",
        version="v1.5",
        dimension=384,
        normalize=True,
        cache_dir=onnx_cache,
    )
    torch_provider = BGEEmbeddingProvider(
        model_name="BAAI/bge-small-en-v1.5",
        version="v1.5",
        dimension=384,
        normalize=True,
    )

    sample_docs = [
        "Myhill-Nerode theorem characterizes regular languages using distinguishable states.",
        "Banker safety algorithm checks whether a safe execution sequence exists.",
    ]
    sample_query = "How does Myhill-Nerode minimize a DFA?"

    onnx_docs = np.asarray(onnx_provider.embed_documents(sample_docs), dtype=np.float32)
    torch_docs = np.asarray(torch_provider.embed_documents(sample_docs), dtype=np.float32)
    assert onnx_docs.shape == (2, 384)
    for i in range(2):
        assert abs(float(np.linalg.norm(onnx_docs[i])) - 1.0) < 1e-4
        cos_sim = float(np.dot(onnx_docs[i], torch_docs[i]))
        assert cos_sim >= 0.9999

    onnx_q = np.asarray(onnx_provider.embed_query(sample_query), dtype=np.float32)
    torch_q = np.asarray(torch_provider.embed_query(sample_query), dtype=np.float32)
    assert onnx_q.shape == (384,)
    assert float(np.dot(onnx_q, torch_q)) >= 0.9999

    monkeypatch.setenv("EMBEDDING_PROVIDER", "onnx")
    monkeypatch.setenv("MODEL_CACHE_DIR", str(onnx_cache))
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()
    try:
        stat = get_embedding_model_status()
        assert stat["status"] == "ready"
        assert stat["inference_runtime"] == "onnxruntime"
        active = get_embedding_provider()
        assert active.provider_name == "bge"
    finally:
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
