from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import httpx2
import pptx
import pytest
from httpx import AsyncClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import main as cli_main
from app.core.config import get_settings
from app.core.database import create_engine_and_sessionmaker
from app.main import create_app
from app.mcp.context import set_mcp_session_factory
from app.models.academic import AcademicYear
from app.services.auth_service import create_or_promote_admin
from app.services.ml.embeddings import (
    BGEEmbeddingProvider,
    DeterministicEmbeddingProvider,
    get_embedding_provider,
)
from app.services.package_service import compute_manifest_package_checksum
from app.services.retrieval.query_cache import get_query_embedding_cache


def _make_os_pptx() -> bytes:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1: Coffman Deadlock Conditions"
    s1.placeholders[1].text = (
        "Definition: A deadlock requires four Coffman necessary conditions simultaneously: "
        "mutual exclusion, hold and wait, no preemption, and circular wait."
    )
    s1.notes_slide.notes_text_frame.text = (
        "Professor note: Breaking any one of the four Coffman conditions prevents deadlock."
    )

    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Banker Safety Algorithm"
    s2.placeholders[1].text = (
        "Algorithm: Banker safety checks Need[i] <= Work before simulating resource release "
        "to verify whether the system remains in a safe state."
    )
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


def _rewrite_zip_with_tampered_manifest_or_chunk(
    src_zip: Path,
    dest_zip: Path,
    *,
    mutate_manifest: Any = None,
    mutate_first_chunk: Any = None,
    recompute_checksums: bool = True,
) -> None:
    with zipfile.ZipFile(src_zip, "r") as zin:
        manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
        chunks_lines = zin.read("chunks.jsonl").decode("utf-8").splitlines()
        extra_files = {
            name: zin.read(name)
            for name in zin.namelist()
            if name not in {"manifest.json", "chunks.jsonl"}
        }

    if mutate_first_chunk is not None:
        first = json.loads(chunks_lines[0])
        mutate_first_chunk(first)
        chunks_lines[0] = json.dumps(first)

    chunks_bytes = ("\n".join(chunks_lines) + "\n").encode("utf-8")
    if mutate_manifest is not None:
        mutate_manifest(manifest)

    if recompute_checksums:
        manifest["checksums"]["chunks.jsonl"] = hashlib.sha256(chunks_bytes).hexdigest()
        manifest["package_checksum"] = compute_manifest_package_checksum(manifest)

    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
    with zipfile.ZipFile(dest_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        zout.writestr("manifest.json", manifest_bytes)
        zout.writestr("chunks.jsonl", chunks_bytes)
        for name, raw in extra_files.items():
            zout.writestr(name, raw)


@pytest.mark.asyncio
async def test_phase11_test_a_contributor_packages_validation_zero_recompute_and_mcp(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Test A: Offline export-package -> validate/import zero recompute -> Student B + MCP."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("EMBEDDING_MODEL_NAME", "BAAI/bge-small-en-v1.5")
    monkeypatch.setenv("EMBEDDING_MODEL_VERSION", "v1.5")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    monkeypatch.setenv("OCR_ENABLED", "false")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")

    get_settings.cache_clear()
    get_embedding_provider.cache_clear()
    get_query_embedding_cache().clear()

    mcp_engine = None
    try:
        # 1. Offline contributor workflow (NO database needed during local export + check!)
        docs_dir = tmp_path / "contributor_local"
        docs_dir.mkdir()
        ppt_path = docs_dir / "deadlocks_slides.pptx"
        ppt_path.write_bytes(_make_os_pptx())
        notes_path = docs_dir / "deadlock_notes.txt"
        notes_path.write_text(
            "Operating Systems Lecture Notes\n\n"
            "Deadlock prevention eliminates circular wait by imposing a total ordering on "
            "resource acquisition. Coffman conditions must all hold for deadlock.\n",
            encoding="utf-8",
        )
        hierarchy_path = docs_dir / "hierarchy.json"
        hierarchy_path.write_text(
            json.dumps(
                {
                    "units": [
                        {
                            "unit_key": "u1",
                            "unit_number": 1,
                            "title": "Process Synchronization & Deadlocks",
                            "sequence_order": 1,
                        }
                    ],
                    "topics": [
                        {
                            "topic_key": "t-deadlock",
                            "unit_key": "u1",
                            "title": "Coffman Deadlock Conditions",
                            "sequence_order": 1,
                            "subtopics": [{"title": "Circular Wait", "sequence_order": 1}],
                        },
                        {
                            "topic_key": "t-banker",
                            "unit_key": "u1",
                            "title": "Banker Safety Algorithm",
                            "sequence_order": 2,
                            "prerequisite_topic_keys": ["t-deadlock"],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        docs_spec = docs_dir / "docs.json"
        docs_spec.write_text(
            json.dumps(
                [
                    {
                        "file_path": str(ppt_path),
                        "content_type": "professor_ppt",
                        "title": "Deadlock Lecture Slides",
                        "instructor_name": "Prof. Rao",
                        "unit_key": "u1",
                    },
                    {
                        "file_path": str(notes_path),
                        "content_type": "lecture_notes",
                        "title": "Deadlock Summary Notes",
                        "instructor_name": "Prof. Rao",
                        "unit_key": "u1",
                        "topic_key": "t-deadlock",
                    },
                ]
            ),
            encoding="utf-8",
        )

        processed_zip = tmp_path / "cs302_processed.zip"
        assert (
            cli_main(
                [
                    "export-package",
                    "--university-slug",
                    "bennett-university",
                    "--university-name",
                    "Bennett University",
                    "--program-code",
                    "BTECH-CSE",
                    "--program-name",
                    "B.Tech CSE",
                    "--academic-year",
                    "2026-27",
                    "--semester",
                    "5",
                    "--course-code",
                    "CS302",
                    "--course-title",
                    "Operating Systems",
                    "--academic-session",
                    "Monsoon 2026",
                    "--package-mode",
                    "processed",
                    "--hierarchy-json",
                    str(hierarchy_path),
                    "--docs-json",
                    str(docs_spec),
                    "--contributor-name",
                    "Contributor A",
                    "--output",
                    str(processed_zip),
                ]
            )
            == 0
        )
        assert processed_zip.is_file()

        # Verify processed package excludes original binary files & includes valid manifest/chunks
        with zipfile.ZipFile(processed_zip, "r") as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names
            assert "chunks.jsonl" in names
            assert not any(n.startswith("originals/") for n in names)
            manifest_data = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest_data["package_mode"] == "processed"
            assert manifest_data["embedding_provenance"]["dimension"] == 384
            assert manifest_data["embedding_provenance"]["model_name"] == "BAAI/bge-small-en-v1.5"
            assert all(d["include_original"] is False for d in manifest_data["documents"])

        # Local offline retrieval self-check CLI succeeds with zero DB connection
        assert (
            cli_main(
                [
                    "check-package",
                    "--package",
                    str(processed_zip),
                    "--query",
                    "four Coffman necessary conditions deadlock circular wait",
                ]
            )
            == 0
        )

        # 2. Seed server Admin, Contributor A, Student B, and B.Tech CSE Semester 5 hierarchy
        admin = await create_or_promote_admin(
            db_session,
            email="admin@bennett.edu.in",
            password="AdminPassword123!",
            full_name="Bennett Admin",
        )
        admin_token = (
            await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
            )
        ).json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        prog = (
            await client.post(
                "/api/v1/programs",
                json={"name": "B.Tech CSE", "code": "BTECH-CSE", "degree_type": "B.Tech"},
                headers=admin_headers,
            )
        ).json()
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
                    "program_id": prog["id"],
                    "academic_year_id": str(yr.id),
                    "number": 5,
                    "label": "Semester 5",
                },
                headers=admin_headers,
            )
        ).json()

        contrib_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "contrib@bennett.edu.in",
                "password": "Password123!",
                "full_name": "Contributor A",
            },
        )
        contrib_id = contrib_reg.json()["user"]["id"]
        role_res = await client.patch(
            f"/api/v1/admin/users/{contrib_id}/roles",
            json={"roles": ["student", "contributor"]},
            headers=admin_headers,
        )
        assert role_res.status_code == 200, role_res.text
        contrib_token = (
            await client.post(
                "/api/v1/auth/login",
                json={"email": "contrib@bennett.edu.in", "password": "Password123!"},
            )
        ).json()["access_token"]
        contrib_headers = {"Authorization": f"Bearer {contrib_token}"}

        # Unauthorized contributor cannot auto-create courses via package import
        unauth_val = await client.post(
            "/api/v1/packages/validate",
            headers=contrib_headers,
            data={"create_course_if_missing": "true"},
            files={"package_file": ("cs302.zip", processed_zip.read_bytes(), "application/zip")},
        )
        assert unauth_val.status_code == 200
        assert unauth_val.json()["valid"] is False
        assert any(i["code"] == "COURSE_CREATION_FORBIDDEN" for i in unauth_val.json()["issues"])

        unauth_imp = await client.post(
            "/api/v1/packages/import",
            headers=contrib_headers,
            data={"create_course_if_missing": "true"},
            files={"package_file": ("cs302.zip", processed_zip.read_bytes(), "application/zip")},
        )
        assert unauth_imp.status_code == 403

        # Admin creates empty approved CS302 course & assigns Contributor A as maintainer
        cs302 = (
            await client.post(
                "/api/v1/courses",
                json={
                    "program_id": prog["id"],
                    "semester_id": sem5["id"],
                    "code": "CS302",
                    "title": "Operating Systems",
                    "academic_session": "Monsoon 2026",
                },
                headers=admin_headers,
            )
        ).json()
        assign_res = await client.post(
            f"/api/v1/courses/{cs302['id']}/contributors",
            json={"email": "contrib@bennett.edu.in", "permission_level": "maintainer"},
            headers=admin_headers,
        )
        assert assign_res.status_code == 201

        # 3. Verify strict rejection of mismatched dimension, model, and tampered chunk hash
        bad_dim_zip = tmp_path / "bad_dim.zip"
        _rewrite_zip_with_tampered_manifest_or_chunk(
            processed_zip,
            bad_dim_zip,
            mutate_manifest=lambda m: m["embedding_provenance"].update({"dimension": 768}),
            mutate_first_chunk=lambda c: c.update({"vector": c["vector"] * 2}),
        )
        bad_dim_res = await client.post(
            "/api/v1/packages/validate",
            headers=contrib_headers,
            files={"package_file": ("bad_dim.zip", bad_dim_zip.read_bytes(), "application/zip")},
        )
        assert bad_dim_res.status_code == 200
        assert bad_dim_res.json()["valid"] is False
        assert any(
            i["code"] == "EMBEDDING_DIMENSION_MISMATCH" for i in bad_dim_res.json()["issues"]
        )

        bad_model_zip = tmp_path / "bad_model.zip"
        _rewrite_zip_with_tampered_manifest_or_chunk(
            processed_zip,
            bad_model_zip,
            mutate_manifest=lambda m: m["embedding_provenance"].update(
                {"model_name": "BAAI/bge-large-en-v1.5"}
            ),
        )
        bad_model_imp = await client.post(
            "/api/v1/packages/import",
            headers=contrib_headers,
            files={
                "package_file": (
                    "bad_model.zip",
                    bad_model_zip.read_bytes(),
                    "application/zip",
                )
            },
        )
        assert bad_model_imp.status_code == 422
        assert bad_model_imp.json()["error"]["code"] == "EMBEDDING_MODEL_MISMATCH"

        bad_hash_zip = tmp_path / "bad_hash.zip"
        _rewrite_zip_with_tampered_manifest_or_chunk(
            processed_zip,
            bad_hash_zip,
            mutate_first_chunk=lambda c: c.update({"chunk_text": c["chunk_text"] + " tampered"}),
        )
        bad_hash_res = await client.post(
            "/api/v1/packages/validate",
            headers=contrib_headers,
            files={"package_file": ("bad_hash.zip", bad_hash_zip.read_bytes(), "application/zip")},
        )
        assert bad_hash_res.json()["valid"] is False
        assert any(i["code"] == "CHUNK_HASH_MISMATCH" for i in bad_hash_res.json()["issues"])

        # 4. Valid validate + import with MATHEMATICAL proof that embed_documents is NEVER called
        val_res = await client.post(
            "/api/v1/packages/validate",
            headers=contrib_headers,
            files={"package_file": ("cs302.zip", processed_zip.read_bytes(), "application/zip")},
        )
        assert val_res.status_code == 200, val_res.text
        val_body = val_res.json()
        assert val_body["valid"] is True
        assert val_body["auto_publish_eligible"] is True
        assert val_body["target_course_id"] == cs302["id"]

        def _forbid_recompute(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError(
                "Central server MUST NOT recompute embeddings during package import!"
            )

        with monkeypatch.context() as mp:
            mp.setattr(DeterministicEmbeddingProvider, "embed_documents", _forbid_recompute)
            mp.setattr(BGEEmbeddingProvider, "embed_documents", _forbid_recompute)

            imp_res = await client.post(
                "/api/v1/packages/import",
                headers=contrib_headers,
                data={"publish_now": "true", "version_label": "v1.0-pkg"},
                files={
                    "package_file": (
                        "cs302.zip",
                        processed_zip.read_bytes(),
                        "application/zip",
                    )
                },
            )
            assert imp_res.status_code == 201, imp_res.text
            imp_body = imp_res.json()
            assert imp_body["course_id"] == cs302["id"]
            assert imp_body["published"] is True
            assert imp_body["version_label"] == "v1.0-pkg"
            assert imp_body["documents_imported"] == 2
            assert imp_body["chunks_imported"] >= 3
            assert imp_body["embeddings_recomputed"] == 0
            assert imp_body["embeddings_imported"] == imp_body["chunks_imported"]
            assert imp_body["units_upserted"] == 1
            assert imp_body["topics_upserted"] == 2

        # Processed-mode document excludes original file download cleanly
        docs_list = (
            await client.get(f"/api/v1/courses/{cs302['id']}/documents", headers=contrib_headers)
        ).json()
        assert len(docs_list) == 2
        assert all(d["course_code"] == "CS302" for d in docs_list)
        dl_proc = await client.get(
            f"/api/v1/documents/{docs_list[0]['id']}/download", headers=contrib_headers
        )
        assert dl_proc.status_code == 404
        assert dl_proc.json()["error"]["code"] == "ORIGINAL_FILE_NOT_INCLUDED"

        # 5. Also verify `full` package mode preserves downloadable original file
        full_zip = tmp_path / "cs302_full.zip"
        assert (
            cli_main(
                [
                    "export-package",
                    "--university-slug",
                    "bennett-university",
                    "--university-name",
                    "Bennett University",
                    "--program-code",
                    "BTECH-CSE",
                    "--program-name",
                    "B.Tech CSE",
                    "--academic-year",
                    "2026-27",
                    "--semester",
                    "5",
                    "--course-code",
                    "CS302",
                    "--course-title",
                    "Operating Systems",
                    "--package-mode",
                    "full",
                    "--hierarchy-json",
                    str(hierarchy_path),
                    "--doc",
                    f"{ppt_path}::professor_ppt::Deadlock Lecture Slides",
                    "--output",
                    str(full_zip),
                ]
            )
            == 0
        )
        full_imp = await client.post(
            "/api/v1/packages/import",
            headers=contrib_headers,
            data={"publish_now": "true", "version_label": "v2.0-full"},
            files={"package_file": ("cs302_full.zip", full_zip.read_bytes(), "application/zip")},
        )
        assert full_imp.status_code == 201, full_imp.text
        assert full_imp.json()["embeddings_recomputed"] == 0

        docs_after_full = (
            await client.get(f"/api/v1/courses/{cs302['id']}/documents", headers=contrib_headers)
        ).json()
        slides_doc = next(d for d in docs_after_full if d["file_extension"] == "pptx")
        dl_full = await client.get(
            f"/api/v1/documents/{slides_doc['id']}/download", headers=contrib_headers
        )
        assert dl_full.status_code == 200
        assert dl_full.content == ppt_path.read_bytes()

        # 6. Student B discovers published CS302, queries backend retrieval, AND queries Remote MCP
        student_reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "student.b@bennett.edu.in",
                "password": "StudentPassword123!",
                "full_name": "Student B",
                "program_id": prog["id"],
                "admission_batch_year": 2024,
                "current_academic_year": 3,
                "current_semester": 5,
            },
        )
        assert student_reg.status_code == 201
        student_headers = {"Authorization": f"Bearer {student_reg.json()['access_token']}"}

        discovered = (await client.get("/api/v1/courses", headers=student_headers)).json()
        assert any(c["id"] == cs302["id"] for c in discovered)

        ret_res = await client.post(
            "/api/v1/retrieval/query",
            headers=student_headers,
            json={
                "course_id": cs302["id"],
                "query": "Coffman deadlock mutual exclusion hold and wait",
                "top_k": 5,
            },
        )
        assert ret_res.status_code == 200, ret_res.text
        ret_body = ret_res.json()
        assert ret_body["total_returned"] >= 1
        combined_text = " ".join(r["text"] for r in ret_body["results"]).lower()
        assert "coffman" in combined_text or "deadlock" in combined_text

        # Real Remote MCP Streamable HTTP session query over the imported course
        mcp_tok_res = await client.post(
            "/api/v1/mcp-tokens",
            json={"name": "Student B MCP", "scopes": ["mcp:read", "mcp:progress"]},
            headers=student_headers,
        )
        assert mcp_tok_res.status_code == 201, mcp_tok_res.text
        raw_mcp_token = mcp_tok_res.json()["raw_token"]

        test_async_url = os.environ.get(
            "TEST_DATABASE_URL",
            "postgresql+asyncpg://studyos:studyos_dev@localhost:5432/studyos_test",
        )
        mcp_engine, sessionmaker = create_engine_and_sessionmaker(test_async_url)
        set_mcp_session_factory(sessionmaker)
        app = create_app()

        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {raw_mcp_token}"},
            ) as mcp_http:
                async with streamable_http_client(
                    "http://testserver/mcp",
                    http_client=mcp_http,
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        search_res = await session.call_tool(
                            "search_course_material",
                            {
                                "course_id": cs302["id"],
                                "query": "Banker safety algorithm safe state",
                                "top_k": 4,
                            },
                        )
                        mcp_payload = _extract_tool_json(search_res)
                        assert mcp_payload["total_returned"] >= 1
                        assert any(
                            "banker" in item["text"].lower() or "safe" in item["text"].lower()
                            for item in mcp_payload["results"]
                        )
    finally:
        set_mcp_session_factory(None)
        if mcp_engine is not None:
            await mcp_engine.dispose()
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
        get_query_embedding_cache().clear()
