from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import date
from pathlib import Path
from uuid import UUID

import numpy as np
import pptx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import main as cli_main
from app.core.config import get_settings
from app.core.database import get_db
from app.local_app import create_local_app
from app.main import create_app
from app.models.academic import AcademicYear, Course, CourseUnit
from app.schemas.local_kb import LocalNoteCreate
from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageCourseOffering,
    PackageHierarchy,
    PackageTopicEntry,
    PackageUnitEntry,
)
from app.services.auth_service import create_or_promote_admin
from app.services.catalog_service import publish_static_catalog
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.ml.embeddings import DeterministicEmbeddingProvider
from app.services.package_service import (
    _load_package_archive,
    build_course_package,
    export_db_course_package,
    inspect_and_self_check_package,
)


def _make_sample_pptx(title: str, slide_heading: str, body: str, extra_slides: int = 0) -> bytes:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = slide_heading
    s1.placeholders[1].text = body
    s1.notes_slide.notes_text_frame.text = f"{title}: key exam concept and complexity."
    for idx in range(extra_slides):
        s_extra = prs.slides.add_slide(prs.slide_layouts[1])
        s_extra.shapes.title.text = f"Topic {idx + 2}: Asymptotic Traversal {idx * 17 + 3}"
        words = " ".join(f"token{idx}_{j}_algorithm_{j * 31}" for j in range(28))
        s_extra.placeholders[1].text = (
            f"Lecture slide {idx + 2} covers amortized time bound O(log n) and pointer invariants. "
            f"{words}"
        )
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


@pytest.mark.asyncio
async def test_desktop_phase2_compact_float16_and_static_catalog_three_students(
    tmp_path: Path,
) -> None:
    """Verify float16 packaging, static catalog publishing, and Rahul/Priya/Arjun workflows."""
    src_dir = tmp_path / "sources"
    src_dir.mkdir()
    dsa_pptx = src_dir / "dsa_stacks.pptx"
    dsa_pptx.write_bytes(
        _make_sample_pptx(
            "DSA",
            "Unit 1: Stack vs Queue",
            (
                "A Stack is LIFO (Last In First Out) supporting push and pop in O(1) time. "
                "A Queue is FIFO (First In First Out) supporting enqueue and dequeue in O(1) time. "
                "Stacks are used for recursion and DFS; queues are used for BFS scheduling."
            ),
            extra_slides=15,
        )
    )
    os_txt = src_dir / "os_deadlocks.txt"
    os_txt.write_text(
        "Coffman Deadlock Conditions\n"
        "Mutual exclusion, hold and wait, no preemption, and circular wait.\n"
        "Banker algorithm checks safe sequences dynamically.\n",
        encoding="utf-8",
    )
    dbms_txt = src_dir / "dbms_normalization.txt"
    dbms_txt.write_text(
        "BCNF and Third Normal Form\n"
        "Every determinant in BCNF must be a superkey to avoid update anomalies.\n",
        encoding="utf-8",
    )
    ml_txt = src_dir / "ml_gradient_descent.txt"
    ml_txt.write_text(
        "Gradient Descent Optimization\n"
        "Parameters update iteratively against the negative gradient of the loss surface.\n",
        encoding="utf-8",
    )

    embedder = DeterministicEmbeddingProvider(
        model_name="BAAI/bge-small-en-v1.5",
        version="v1.5",
        dimension=384,
    )
    pkg_dir = tmp_path / "built_packages"
    pkg_dir.mkdir()

    # 1. Compare float32 vs compact float16 vector encoding on DSA
    dsa_cls = PackageAcademicClassification(
        university_slug="example-university",
        university_name="Example University",
        program_code="BTECH",
        program_name="Bachelor of Technology",
        degree_type="B.Tech",
        branch_code="CSE",
        branch_name="Computer Science and Engineering",
        academic_year_label="2026-27",
        semester_number=3,
        semester_label="Semester 3",
        course_code="CS201",
        course_title="Data Structures and Algorithms",
        course_version_label="v1.0",
    )
    dsa_hier = PackageHierarchy(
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
    dsa_f32_path = pkg_dir / "dsa_f32.studyos.zip"
    dsa_f16_path = pkg_dir / "dsa_f16.studyos.zip"
    build_course_package(
        classification=dsa_cls,
        documents=[
            LocalDocumentInput(
                file_path=str(dsa_pptx),
                content_type="professor_ppt",
                title="DSA Lecture 1 - Stacks and Queues",
                instructor_name="Prof. Sharma",
                unit_key="u1",
                topic_key="t1",
            )
        ],
        output_path=dsa_f32_path,
        hierarchy=dsa_hier,
        package_mode="processed",
        vector_encoding="float32",
        created_by_name="Prof. Sharma",
        embedder=embedder,
    )
    f16_manifest = build_course_package(
        classification=dsa_cls,
        documents=[
            LocalDocumentInput(
                file_path=str(dsa_pptx),
                content_type="professor_ppt",
                title="DSA Lecture 1 - Stacks and Queues",
                instructor_name="Prof. Sharma",
                unit_key="u1",
                topic_key="t1",
            )
        ],
        output_path=dsa_f16_path,
        hierarchy=dsa_hier,
        package_mode="processed",
        vector_encoding="float16",
        created_by_name="Prof. Sharma",
        embedder=embedder,
    )
    assert f16_manifest.vectors_file == "vectors.f16"
    assert dsa_f16_path.stat().st_size < dsa_f32_path.stat().st_size

    loaded_f32 = _load_package_archive(dsa_f32_path)
    loaded_f16 = _load_package_archive(dsa_f16_path)
    v32 = np.asarray(loaded_f32.chunks[0].vector, dtype=np.float32)
    v16 = np.asarray(loaded_f16.chunks[0].vector, dtype=np.float32)
    cos_err = float(np.dot(v32, v16) / (np.linalg.norm(v32) * np.linalg.norm(v16)))
    assert cos_err >= 0.9999

    self_check = inspect_and_self_check_package(
        dsa_f16_path, query="difference between stack and queue", embedder=embedder
    )
    assert self_check.valid is True
    assert self_check.hashes_valid is True
    assert self_check.norms_valid is True

    # Build OS (CSE Sem 3), DBMS (CSE Sem 3 + cross-listed AI-ML Sem 5), ML (AI-ML Sem 5)
    os_pkg_path = pkg_dir / "os.studyos.zip"
    build_course_package(
        classification=PackageAcademicClassification(
            university_slug="example-university",
            university_name="Example University",
            program_code="BTECH",
            program_name="Bachelor of Technology",
            branch_code="CSE",
            branch_name="Computer Science and Engineering",
            academic_year_label="2026-27",
            semester_number=3,
            course_code="CS202",
            course_title="Operating Systems",
            course_version_label="v1.0",
        ),
        documents=[LocalDocumentInput(file_path=str(os_txt), content_type="lecture_notes")],
        output_path=os_pkg_path,
        vector_encoding="float16",
        embedder=embedder,
    )

    dbms_pkg_path = pkg_dir / "dbms.studyos.zip"
    build_course_package(
        classification=PackageAcademicClassification(
            university_slug="example-university",
            university_name="Example University",
            program_code="BTECH",
            program_name="Bachelor of Technology",
            branch_code="CSE",
            branch_name="Computer Science and Engineering",
            academic_year_label="2026-27",
            semester_number=3,
            course_code="CS301",
            course_title="Database Management Systems",
            course_version_label="v1.0",
            additional_offerings=[
                PackageCourseOffering(
                    program_code="BTECH",
                    program_name="Bachelor of Technology",
                    branch_code="AI-ML",
                    branch_name="Artificial Intelligence and Machine Learning",
                    academic_year_label="2026-27",
                    semester_number=5,
                )
            ],
        ),
        documents=[LocalDocumentInput(file_path=str(dbms_txt), content_type="lecture_notes")],
        output_path=dbms_pkg_path,
        vector_encoding="float16",
        embedder=embedder,
    )

    ml_pkg_path = pkg_dir / "ml.studyos.zip"
    build_course_package(
        classification=PackageAcademicClassification(
            university_slug="example-university",
            university_name="Example University",
            program_code="BTECH",
            program_name="Bachelor of Technology",
            branch_code="AI-ML",
            branch_name="Artificial Intelligence and Machine Learning",
            academic_year_label="2026-27",
            semester_number=5,
            course_code="AI301",
            course_title="Machine Learning",
            course_version_label="v1.0",
        ),
        documents=[LocalDocumentInput(file_path=str(ml_txt), content_type="lecture_notes")],
        output_path=ml_pkg_path,
        vector_encoding="float16",
        embedder=embedder,
    )

    # 2. Publish static catalog (hostable on GitHub Releases / R2 / USB with ZERO DB server)
    static_catalog_dir = tmp_path / "static_cdn"
    catalog = publish_static_catalog(
        package_paths=[dsa_f16_path, os_pkg_path, dbms_pkg_path, ml_pkg_path],
        output_dir=static_catalog_dir,
        catalog_id="example-uni-2026",
    )
    assert len(catalog.courses) == 4
    assert (static_catalog_dir / "catalog.json").is_file()

    # 3. Student 1: Rahul (B.Tech CSE, Semester 3) - no central server login required!
    rahul_app = create_local_app(
        kb_dir=tmp_path / "rahul_kb",
        catalog_url=str(static_catalog_dir),
        check_package_model_compatibility=False,
    )
    async with AsyncClient(
        transport=ASGITransport(app=rahul_app), base_url="http://rahul.local"
    ) as rc:
        prof = await rc.put(
            "/local/profile",
            json={
                "university_slug": "example-university",
                "university_name": "Example University",
                "program_code": "BTECH",
                "program_name": "Bachelor of Technology",
                "branch_code": "CSE",
                "branch_name": "Computer Science and Engineering",
                "admission_batch_year": 2025,
                "academic_year_label": "2026-27",
                "current_semester_number": 3,
                "onboarding_completed": True,
            },
        )
        assert prof.status_code == 200
        assert prof.json()["onboarding_completed"] is True

        cat_res = await rc.get("/local/catalog", params={"use_profile_defaults": "true"})
        assert cat_res.status_code == 200
        rahul_courses = {c["course_code"]: c for c in cat_res.json()}
        assert set(rahul_courses.keys()) == {"CS201", "CS202", "CS301"}
        assert "AI301" not in rahul_courses

        # Add DSA + OS to MCP -> automatically downloads & installs locally
        add_dsa = await rc.post(
            "/local/mcp-courses/add",
            json={"course_id": rahul_courses["CS201"]["course_id"]},
        )
        assert add_dsa.status_code == 200
        assert add_dsa.json()["already_installed"] is False
        assert add_dsa.json()["installed_package"]["vector_encoding"] == "float16"

        add_os = await rc.post(
            "/local/mcp-courses/add",
            json={"course_id": rahul_courses["CS202"]["course_id"]},
        )
        assert add_os.status_code == 200

        health_r = (await rc.get("/health")).json()
        assert health_r["installed_packages_count"] == 2
        assert health_r["selected_courses_count"] == 2

    # 4. Student 2: Priya (B.Tech AI-ML, Semester 5) - sees ML + cross-listed DBMS
    priya_app = create_local_app(
        kb_dir=tmp_path / "priya_kb",
        catalog_url=str(static_catalog_dir),
        check_package_model_compatibility=False,
    )
    async with AsyncClient(
        transport=ASGITransport(app=priya_app), base_url="http://priya.local"
    ) as pc:
        await pc.put(
            "/local/profile",
            json={
                "university_slug": "example-university",
                "program_code": "BTECH",
                "branch_code": "AI-ML",
                "academic_year_label": "2026-27",
                "current_semester_number": 5,
                "onboarding_completed": True,
            },
        )
        cat_p = (await pc.get("/local/catalog", params={"use_profile_defaults": "true"})).json()
        priya_courses = {c["course_code"]: c for c in cat_p}
        assert set(priya_courses.keys()) == {"AI301", "CS301"}

        dl_all = await pc.post(
            "/local/mcp-courses/download-all",
            json={
                "course_ids": [
                    priya_courses["AI301"]["course_id"],
                    priya_courses["CS301"]["course_id"],
                ]
            },
        )
        assert dl_all.status_code == 200
        assert dl_all.json()["succeeded_count"] == 2
        assert dl_all.json()["failed_count"] == 0

    # 5. Student 3: Arjun (B.Tech CSE, Sem 3) - offline .studyos.zip import + private notes
    arjun_store = LocalKnowledgeStore(kb_dir=tmp_path / "arjun_kb")
    arjun_store.create_note(
        LocalNoteCreate(
            course_code="CS201",
            title="Arjun DSA Personal Note",
            content_md="Remember: stack overflow occurs when top == capacity - 1.",
        ),
        embedder=embedder,
    )
    arjun_app = create_local_app(
        kb_dir=tmp_path / "arjun_kb",
        catalog_url=str(static_catalog_dir),
        check_package_model_compatibility=False,
    )
    async with AsyncClient(
        transport=ASGITransport(app=arjun_app), base_url="http://arjun.local"
    ) as ac:
        imp_res = await ac.post(
            "/local/packages/import-file",
            files={
                "package_file": ("dsa.studyos.zip", dsa_f16_path.read_bytes(), "application/zip")
            },
            data={"select_for_mcp": "true"},
        )
        assert imp_res.status_code == 201
        pkg_info = imp_res.json()
        assert pkg_info["course_code"] == "CS201"
        assert pkg_info["selected_for_mcp"] is True

        # Deleting shared package must leave Arjun's private personal notes completely intact!
        del_res = await ac.delete(
            f"/local/mcp-courses/{pkg_info['course_id']}",
            params={"delete_package": "true"},
        )
        assert del_res.status_code == 200
        assert del_res.json()["package_deleted"] is True
        notes_left = (await ac.get("/local/notes")).json()
        assert len(notes_left) == 1
        assert notes_left[0]["title"] == "Arjun DSA Personal Note"


@pytest.mark.asyncio
async def test_desktop_phase2_public_db_catalog_export_and_resumable_range_sync(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify DB export, unauthenticated public catalog filtering, ETag/Range, and resume sync."""
    monkeypatch.setenv("STUDYOS_CATALOG_CACHE_DIR", str(tmp_path / "catalog_cache"))
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    get_settings.cache_clear()
    settings = get_settings()
    settings.embedding_provider = "deterministic"
    settings.embedding_dimension = 384

    app = create_app()

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db

    try:
        admin_user = await create_or_promote_admin(
            db_session,
            email="prof.catalog@studyos.edu",
            password="StrongPassword123!",
            full_name="Prof. Catalog",
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # Login admin
            tok = (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": "prof.catalog@studyos.edu", "password": "StrongPassword123!"},
                )
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {tok}"}

            # Create program, branch, academic year, semester
            prog = (
                await client.post(
                    "/api/v1/programs",
                    headers=headers,
                    json={"name": "B.Tech", "code": "BTECH", "degree_type": "B.Tech"},
                )
            ).json()
            branch = (
                await client.post(
                    "/api/v1/branches",
                    headers=headers,
                    json={"program_id": prog["id"], "name": "CSE", "code": "CSE"},
                )
            ).json()
            ay = AcademicYear(
                university_id=admin_user.university_id,
                label="2026-27",
                start_date=date(2026, 7, 1),
                end_date=date(2027, 5, 31),
                is_current=True,
                progression_order=1,
            )
            db_session.add(ay)
            await db_session.flush()
            sem = (
                await client.post(
                    "/api/v1/semesters",
                    headers=headers,
                    json={
                        "program_id": prog["id"],
                        "academic_year_id": str(ay.id),
                        "number": 3,
                        "label": "Semester 3",
                    },
                )
            ).json()

            # Build and import open package (CS401 Algorithms) + create private invite_only course
            algo_doc = tmp_path / "algo_dp.txt"
            algo_doc.write_text(
                "Dynamic Programming\nOptimal substructure and overlapping subproblems.\n",
                encoding="utf-8",
            )
            pkg_bytes_path = tmp_path / "cs401.studyos.zip"
            build_course_package(
                classification=PackageAcademicClassification(
                    university_slug=settings.default_university_slug,
                    university_name=settings.default_university_name,
                    program_code="BTECH",
                    program_name="B.Tech",
                    branch_code="CSE",
                    branch_name="CSE",
                    academic_year_label="2026-27",
                    semester_number=3,
                    course_code="CS401",
                    course_title="Design and Analysis of Algorithms",
                    course_version_label="v1.0",
                ),
                documents=[
                    LocalDocumentInput(file_path=str(algo_doc), content_type="lecture_notes")
                ],
                output_path=pkg_bytes_path,
                vector_encoding="float16",
            )

            imp = await client.post(
                "/api/v1/packages/import",
                headers=headers,
                files={
                    "package_file": (
                        "cs401.studyos.zip",
                        pkg_bytes_path.read_bytes(),
                        "application/zip",
                    )
                },
                data={"create_course_if_missing": "true", "publish_now": "true"},
            )
            assert imp.status_code == 201
            cs401_id = imp.json()["course_id"]

            # Create invite_only course that must NOT leak into public catalog
            secret_course = Course(
                university_id=admin_user.university_id,
                program_id=prog["id"],
                branch_id=branch["id"],
                semester_id=sem["id"],
                code="SEC999",
                title="Confidential Faculty Seminar",
                slug="sec999",
                approval_status="approved",
                is_local_personal=False,
                access_policy="invite_only",
                is_published=True,
                created_by=admin_user.id,
            )
            db_session.add(secret_course)
            await db_session.flush()
            db_session.add(
                CourseUnit(
                    course_id=secret_course.id,
                    unit_number=1,
                    title="Unit 1",
                    sequence_order=1,
                )
            )
            await db_session.commit()

            # Test DB export produces valid float16 archive without re-embedding
            exported_db_zip = tmp_path / "exported_cs401.studyos.zip"
            exp_manifest = await export_db_course_package(
                db_session,
                course_id=UUID(cs401_id),
                output_path=exported_db_zip,
                vector_encoding="float16",
            )
            assert exp_manifest.vectors_file == "vectors.f16"
            assert exp_manifest.academic_classification.branch_code == "CSE"
            assert zipfile.is_zipfile(exported_db_zip)

            # Unauthenticated public catalog exposes CS401 only (not SEC999)
            pub_cat = await client.get(
                "/api/v1/catalog",
                params={"branch_code": "CSE", "semester_number": 3},
            )
            assert pub_cat.status_code == 200
            codes = [c["course_code"] for c in pub_cat.json()["courses"]]
            assert "CS401" in codes
            assert "SEC999" not in codes

            # Restricted course download returns 404
            restricted_dl = await client.get(f"/api/v1/catalog/courses/{secret_course.id}/package")
            assert restricted_dl.status_code == 404

            # ETag & HTTP Range (206 Partial Content) on open course package
            full_res = await client.get(f"/api/v1/catalog/courses/{cs401_id}/package")
            assert full_res.status_code == 200
            etag = full_res.headers["ETag"]
            full_bytes = full_res.content
            expected_sha = hashlib.sha256(full_bytes).hexdigest()

            not_mod = await client.get(
                f"/api/v1/catalog/courses/{cs401_id}/package",
                headers={"If-None-Match": etag},
            )
            assert not_mod.status_code == 304

            part_a = await client.get(
                f"/api/v1/catalog/courses/{cs401_id}/package",
                headers={"Range": "bytes=0-127"},
            )
            part_b = await client.get(
                f"/api/v1/catalog/courses/{cs401_id}/package",
                headers={"Range": "bytes=128-"},
            )
            assert part_a.status_code == 206
            assert part_b.status_code == 206
            assert part_a.headers["Content-Range"] == f"bytes 0-127/{len(full_bytes)}"
            assert part_a.content + part_b.content == full_bytes

            bad_range = await client.get(
                f"/api/v1/catalog/courses/{cs401_id}/package",
                headers={"Range": f"bytes={len(full_bytes) + 100}-"},
            )
            assert bad_range.status_code == 416

            # Pre-seed interrupted download (.part with first 128 bytes) and verify Range resume!
            student_kb = tmp_path / "student_resume_kb"
            staging = student_kb / "packages" / "staging"
            staging.mkdir(parents=True)
            (staging / f"{cs401_id}.studyos.zip.part").write_bytes(full_bytes[:128])

            local_app = create_local_app(
                kb_dir=student_kb,
                catalog_url="http://testserver/api/v1/catalog",
                catalog_transport=ASGITransport(app=app),
                check_package_model_compatibility=True,
            )
            async with AsyncClient(
                transport=ASGITransport(app=local_app), base_url="http://desktop.local"
            ) as lc:
                add_res = await lc.post("/local/mcp-courses/add", json={"course_id": cs401_id})
                assert add_res.status_code == 200
                body = add_res.json()
                assert body["already_installed"] is False
                assert body["resumed_from_bytes"] == 128
                assert body["bytes_downloaded"] == len(full_bytes) - 128
                assert (
                    hashlib.sha256(
                        Path(body["installed_package"]["archive_path"]).read_bytes()
                    ).hexdigest()
                    == expected_sha
                )

                sync_rows = (await lc.get("/local/sync-status")).json()
                assert sync_rows[0]["status"] == "downloaded"
                assert sync_rows[0]["progress_pct"] == 100.0

                # Second call uses cached installed package cleanly
                second = await lc.post("/local/mcp-courses/add", json={"course_id": cs401_id})
                assert second.status_code == 200
                assert second.json()["already_installed"] is True
                assert second.json()["bytes_downloaded"] == 0
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_desktop_phase2_cli_publish_and_corrupt_archive_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify CLI export-package + publish-static-catalog and strict checksum failure cleanup."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    get_settings.cache_clear()

    notes = tmp_path / "cn.txt"
    notes.write_text(
        "TCP Three-Way Handshake\nSYN, SYN-ACK, ACK establishes reliable stream.\n",
        encoding="utf-8",
    )
    pkg_out = tmp_path / "cn.studyos.zip"
    rc = cli_main(
        [
            "export-package",
            "--university-slug",
            "example-university",
            "--university-name",
            "Example University",
            "--program-code",
            "BTECH",
            "--program-name",
            "B.Tech",
            "--branch-code",
            "CSE",
            "--branch-name",
            "CSE",
            "--academic-year",
            "2026-27",
            "--semester",
            "3",
            "--course-code",
            "CS203",
            "--course-title",
            "Computer Networks",
            "--vector-encoding",
            "float16",
            "--doc",
            f"{notes}::lecture_notes::TCP Lecture",
            "--output",
            str(pkg_out),
        ]
    )
    assert rc == 0
    exp_json = json.loads(capsys.readouterr().out)
    assert exp_json["course_code"] == "CS203"

    static_out = tmp_path / "static_out"
    rc2 = cli_main(
        [
            "publish-static-catalog",
            "--package",
            str(pkg_out),
            "--output-dir",
            str(static_out),
            "--base-url",
            "https://cdn.example.edu/studyos",
        ]
    )
    assert rc2 == 0
    pub_json = json.loads(capsys.readouterr().out)
    assert pub_json["courses_count"] == 1
    cat_payload = json.loads((static_out / "catalog.json").read_text(encoding="utf-8"))
    assert cat_payload["courses"][0]["package_url"].startswith(
        "https://cdn.example.edu/studyos/packages/"
    )

    # Tampered SHA-256 must fail installation and leave zero rows in SQLite
    store = LocalKnowledgeStore(kb_dir=tmp_path / "tamper_kb")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        store.install_shared_package(
            pkg_out,
            expected_archive_sha256="0" * 64,
            check_model_compatibility=False,
        )
    assert store.list_installed_packages() == []
    assert store.get_selected_courses() == []
    get_settings.cache_clear()
