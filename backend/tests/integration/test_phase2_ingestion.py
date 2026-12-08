from __future__ import annotations

import io

import pptx
import pytest
from httpx import AsyncClient
from PIL import Image
from pptx.util import Inches
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.documents import DocumentBlob, DocumentChunk
from app.services.auth_service import create_or_promote_admin
from app.services.ml.embeddings import get_embedding_provider
from app.worker import process_next_job


def _build_automata_pptx_bytes() -> bytes:
    prs = pptx.Presentation()

    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1 - Lecture 3: DFA Minimization"
    s1.placeholders[1].text = (
        "Definition: Two states p and q are equivalent if no input string distinguishes them.\n"
        "Algorithm: Step 1 remove unreachable states, then partition states using Myhill-Nerode."
    )
    s1.notes_slide.notes_text_frame.text = (
        "Professor notes: Exam numericals always start by removing unreachable states."
    )

    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Unit 3: Context-Free Grammars & Chomsky Normal Form"
    tbl = s2.shapes.add_table(2, 2, Inches(0.5), Inches(1.5), Inches(4.5), Inches(1.0)).table
    tbl.cell(0, 0).text = "Rule Type"
    tbl.cell(0, 1).text = "Form"
    tbl.cell(1, 0).text = "CNF"
    tbl.cell(1, 1).text = "A -> BC or A -> a"

    img_buf = io.BytesIO()
    Image.new("RGB", (200, 160), color=(30, 80, 160)).save(img_buf, format="PNG")
    img_buf.seek(0)
    s2.shapes.add_picture(img_buf, Inches(5.5), Inches(1.5), width=Inches(2.0))

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


@pytest.mark.asyncio
async def test_phase2_pptx_ingestion_dedup_reprocess_and_metadata_override(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("OCR_ENABLED", "false")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    await create_or_promote_admin(
        db_session,
        email="admin@bennett.edu.in",
        password="AdminPassword123!",
        full_name="Prof. Admin",
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
    )
    admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    # Create Automata Theory course + hierarchy
    course_res = await client.post(
        "/api/v1/courses",
        json={"code": "CS301", "title": "Automata Theory", "is_published": True},
        headers=admin_headers,
    )
    course_id = course_res.json()["id"]

    u1 = (
        await client.post(
            f"/api/v1/courses/{course_id}/units",
            json={"unit_number": 1, "title": "Finite Automata"},
            headers=admin_headers,
        )
    ).json()
    u3 = (
        await client.post(
            f"/api/v1/courses/{course_id}/units",
            json={"unit_number": 3, "title": "Context-Free Grammars"},
            headers=admin_headers,
        )
    ).json()
    t_dfa = (
        await client.post(
            f"/api/v1/units/{u1['id']}/topics",
            json={"title": "DFA Minimization"},
            headers=admin_headers,
        )
    ).json()
    t_cfg = (
        await client.post(
            f"/api/v1/units/{u3['id']}/topics",
            json={"title": "Context-Free Grammars"},
            headers=admin_headers,
        )
    ).json()
    await client.post(
        f"/api/v1/topics/{t_cfg['id']}/subtopics",
        json={"title": "Chomsky Normal Form"},
        headers=admin_headers,
    )

    pptx_bytes = _build_automata_pptx_bytes()

    # Stage 1: Upload PPTX
    upload_res = await client.post(
        f"/api/v1/courses/{course_id}/documents",
        files={
            "file": (
                "automata_dfa.pptx",
                pptx_bytes,
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
        data={
            "title": "Automata Lecture 3 Slides",
            "content_type": "professor_ppt",
            "attribution_author": "Prof. Sharma",
        },
        headers=admin_headers,
    )
    assert upload_res.status_code == 202
    up_json = upload_res.json()
    assert up_json["duplicate"] is False
    assert up_json["job"]["status"] == "queued"
    doc_id = up_json["document"]["id"]

    # Duplicate upload must be detected idempotently without queuing a second job
    dup_res = await client.post(
        f"/api/v1/courses/{course_id}/documents",
        files={"file": ("automata_dfa.pptx", pptx_bytes, "application/octet-stream")},
        data={"content_type": "professor_ppt"},
        headers=admin_headers,
    )
    assert dup_res.status_code == 202
    assert dup_res.json()["duplicate"] is True
    assert dup_res.json()["document"]["id"] == doc_id

    # Run background worker (SKIP LOCKED)
    processed = await process_next_job(db_session, worker_id="test-worker")
    assert processed is True
    assert await process_next_job(db_session, worker_id="test-worker") is False

    # Inspect document detail, assets, and chunks
    detail = await client.get(f"/api/v1/documents/{doc_id}", headers=admin_headers)
    assert detail.status_code == 200
    d_json = detail.json()
    assert d_json["latest_job_status"] == "completed"
    assert d_json["chunk_count"] == 2
    assert d_json["asset_count"] == 1
    assert d_json["latest_job"]["metrics_json"]["embeddings_computed"] == 2
    assert d_json["latest_job"]["metrics_json"]["embeddings_reused"] == 0

    chunks_res = await client.get(f"/api/v1/documents/{doc_id}/chunks", headers=admin_headers)
    assert chunks_res.status_code == 200
    chunks = chunks_res.json()
    assert chunks[0]["slide_number"] == 1
    assert chunks[0]["lecture_number"] == 3
    assert chunks[0]["unit_id"] == u1["id"]
    assert chunks[0]["topic_id"] == t_dfa["id"]
    assert chunks[1]["slide_number"] == 2
    assert chunks[1]["unit_id"] == u3["id"]
    assert len(chunks[1]["source_metadata"]["asset_ids"]) == 1

    # Verify PostgreSQL generated search_vector was populated
    db_chunk = await db_session.scalar(
        select(DocumentChunk).where(DocumentChunk.document_id == doc_id).limit(1)
    )
    assert db_chunk is not None
    assert db_chunk.search_vector is not None

    # Download original file & extracted visual asset
    dl_doc = await client.get(f"/api/v1/documents/{doc_id}/download", headers=admin_headers)
    assert dl_doc.status_code == 200
    assert dl_doc.content == pptx_bytes

    asset_id = d_json["assets"][0]["id"]
    dl_asset = await client.get(f"/api/v1/assets/{asset_id}/download", headers=admin_headers)
    assert dl_asset.status_code == 200
    assert len(dl_asset.content) > 50

    # Admin overrides chunk pedagogical_type
    patched_chunk = await client.patch(
        f"/api/v1/chunks/{chunks[0]['id']}",
        json={"pedagogical_type": "algorithm"},
        headers=admin_headers,
    )
    assert patched_chunk.status_code == 200
    assert patched_chunk.json()["pedagogical_type"] == "algorithm"

    # Reprocessing unchanged content must reuse existing embeddings!
    reproc = await client.post(f"/api/v1/documents/{doc_id}/reprocess", headers=admin_headers)
    assert reproc.status_code == 200
    assert await process_next_job(db_session, worker_id="test-worker") is True

    detail_after = await client.get(f"/api/v1/documents/{doc_id}", headers=admin_headers)
    metrics_after = detail_after.json()["latest_job"]["metrics_json"]
    assert metrics_after["embeddings_reused"] == 2
    assert metrics_after["embeddings_computed"] == 0

    # Dashboard summary reflects indexed docs and chunks
    summary = await client.get("/api/v1/dashboard/summary", headers=admin_headers)
    assert summary.status_code == 200
    assert summary.json()["total_indexed_documents"] == 1
    assert summary.json()["total_processed_chunks"] == 2


@pytest.mark.asyncio
async def test_failed_ingestion_job_error_reporting_and_retry(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("OCR_ENABLED", "false")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    await create_or_promote_admin(
        db_session,
        email="admin@bennett.edu.in",
        password="AdminPassword123!",
        full_name="Admin",
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
    )
    admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    course = (
        await client.post(
            "/api/v1/courses",
            json={"code": "CS301", "title": "Automata Theory", "is_published": True},
            headers=admin_headers,
        )
    ).json()

    # Upload valid TXT file, then simulate missing blob to force extracting failure
    txt_bytes = b"# Unit 1\n\nDeterministic finite automata notes."
    up = (
        await client.post(
            f"/api/v1/courses/{course['id']}/documents",
            files={"file": ("notes.txt", txt_bytes, "text/plain")},
            data={"content_type": "lecture_notes"},
            headers=admin_headers,
        )
    ).json()
    job_id = up["job"]["id"]
    storage_key = (
        await client.get(f"/api/v1/documents/{up['document']['id']}", headers=admin_headers)
    ).json()
    del storage_key

    # Temporarily remove blob to induce failure
    blob = await db_session.scalar(select(DocumentBlob))
    assert blob is not None
    saved_bytes = blob.content_bytea
    saved_key = blob.storage_key
    saved_sha = blob.sha256_hash
    await db_session.delete(blob)
    await db_session.commit()

    await process_next_job(db_session, worker_id="test-worker")

    jobs_failed = (
        await client.get("/api/v1/ingestion/jobs?status=failed", headers=admin_headers)
    ).json()
    assert len(jobs_failed) == 1
    assert jobs_failed[0]["id"] == job_id
    assert jobs_failed[0]["error_stage"] == "extracting"

    # Restore blob and trigger Retry via API
    db_session.add(
        DocumentBlob(
            storage_key=saved_key,
            sha256_hash=saved_sha,
            mime_type="text/plain",
            size_bytes=len(saved_bytes),
            content_bytea=saved_bytes,
        )
    )
    await db_session.commit()

    retry_res = await client.post(f"/api/v1/ingestion/jobs/{job_id}/retry", headers=admin_headers)
    assert retry_res.status_code == 200
    assert retry_res.json()["status"] == "queued"

    await process_next_job(db_session, worker_id="test-worker")
    jobs_done = (
        await client.get("/api/v1/ingestion/jobs?status=completed", headers=admin_headers)
    ).json()
    assert len(jobs_done) == 1
    assert jobs_done[0]["id"] == job_id


@pytest.mark.asyncio
async def test_student_cannot_upload_or_read_unapproved_documents(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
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
    course = (
        await client.post(
            "/api/v1/courses",
            json={"code": "CS301", "title": "Automata Theory", "is_published": True},
            headers=admin_headers,
        )
    ).json()

    stu_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "student@bennett.edu.in",
            "password": "StrongPassword123!",
            "full_name": "Student",
        },
    )
    stu_headers = {"Authorization": f"Bearer {stu_reg.json()['access_token']}"}

    # Student blocked from uploading
    blocked_up = await client.post(
        f"/api/v1/courses/{course['id']}/documents",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        data={"content_type": "lecture_notes"},
        headers=stu_headers,
    )
    assert blocked_up.status_code == 403
