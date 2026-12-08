from __future__ import annotations

import io
from datetime import date

import pptx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import AcademicYear
from app.services.auth_service import create_or_promote_admin
from app.worker import process_next_job


def _make_sample_ppt() -> bytes:
    prs = pptx.Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1: Finite Automata"
    s1.placeholders[1].text = "Deterministic finite automata classification slide."
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


@pytest.mark.asyncio
async def test_phase10_test_e_upload_classification_inheritance_and_course_requests(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test E: Mandatory classification, course inheritance, conflict checks & course requests."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "deterministic")
    monkeypatch.setenv("OCR_ENABLED", "false")

    try:
        admin = await create_or_promote_admin(
            db_session,
            email="admin@bennett.edu.in",
            password="AdminPassword123!",
            full_name="Bennett Admin",
        )
        login_res = await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
        )
        admin_headers = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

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

        sem1 = (
            await client.post(
                "/api/v1/semesters",
                json={
                    "program_id": prog["id"],
                    "academic_year_id": str(yr.id),
                    "number": 1,
                    "label": "Semester 1",
                },
                headers=admin_headers,
            )
        ).json()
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

        cs301 = (
            await client.post(
                "/api/v1/courses",
                json={
                    "code": "CS301",
                    "title": "Automata Theory",
                    "program_id": prog["id"],
                    "semester_id": sem5["id"],
                    "academic_session": "Monsoon 2026",
                    "section": "CSE-A",
                    "is_published": True,
                },
                headers=admin_headers,
            )
        ).json()
        unclassified = (
            await client.post(
                "/api/v1/courses",
                json={"code": "GEN001", "title": "Unclassified Course", "is_published": True},
                headers=admin_headers,
            )
        ).json()

        # Register & promote contributor + register regular student
        contrib_reg = (
            await client.post(
                "/api/v1/auth/register",
                json={
                    "email": "prof.sharma@bennett.edu.in",
                    "password": "StrongPassword123!",
                    "full_name": "Prof. A. Sharma",
                },
            )
        ).json()
        contrib_id = contrib_reg["user"]["id"]
        contrib_headers = {"Authorization": f"Bearer {contrib_reg['access_token']}"}

        await client.patch(
            f"/api/v1/admin/users/{contrib_id}/roles",
            json={"roles": ["contributor", "student"]},
            headers=admin_headers,
        )
        for cid in (cs301["id"], unclassified["id"]):
            await client.post(
                f"/api/v1/courses/{cid}/contributors",
                json={"user_id": contrib_id, "permission_level": "maintainer"},
                headers=admin_headers,
            )

        stu_reg = (
            await client.post(
                "/api/v1/auth/register",
                json={
                    "email": "student@bennett.edu.in",
                    "password": "StrongPassword123!",
                    "full_name": "Student Reader",
                },
            )
        ).json()
        stu_headers = {"Authorization": f"Bearer {stu_reg['access_token']}"}

        ppt_bytes = _make_sample_ppt()

        # 1. Ambiguous/unclassified course fails when strict classification is enforced
        bad_uncl = await client.post(
            f"/api/v1/courses/{unclassified['id']}/documents",
            files={"file": ("slides.pptx", ppt_bytes, "application/octet-stream")},
            data={"content_type": "professor_ppt", "require_classified_course": "true"},
            headers=contrib_headers,
        )
        assert bad_uncl.status_code == 422
        assert bad_uncl.json()["error"]["code"] == "COURSE_CLASSIFICATION_REQUIRED"

        # 2. Mismatched semester expectation triggers conflict guard safely
        bad_sem = await client.post(
            f"/api/v1/courses/{cs301['id']}/documents",
            files={"file": ("slides.pptx", ppt_bytes, "application/octet-stream")},
            data={
                "content_type": "professor_ppt",
                "expected_program_id": prog["id"],
                "expected_semester_id": sem1["id"],
                "require_classified_course": "true",
            },
            headers=contrib_headers,
        )
        assert bad_sem.status_code == 409
        assert bad_sem.json()["error"]["code"] == "CLASSIFICATION_CONFLICT"

        # 3. Valid classified upload into existing course inherits course metadata cleanly
        up_res = await client.post(
            f"/api/v1/courses/{cs301['id']}/documents",
            files={"file": ("automata_ppt.pptx", ppt_bytes, "application/octet-stream")},
            data={
                "title": "Automata Classification Lecture",
                "content_type": "professor_ppt",
                "instructor_name": "Prof. A. Sharma",
                "course_section": "CSE-A",
                "expected_university_id": str(admin.university_id),
                "expected_program_id": prog["id"],
                "expected_semester_id": sem5["id"],
                "require_classified_course": "true",
                "classification_confirmed": "true",
                "permission_confirmed": "true",
            },
            headers=contrib_headers,
        )
        assert up_res.status_code == 202
        up_doc = up_res.json()["document"]
        assert up_doc["course_code"] == "CS301"
        assert up_doc["program_id"] == prog["id"]
        assert up_doc["program_name"] == "B.Tech CSE"
        assert up_doc["academic_year_label"] == "2026-27"
        assert up_doc["semester_id"] == sem5["id"]
        assert up_doc["semester_number"] == 5
        assert up_doc["academic_session"] == "Monsoon 2026"
        assert up_doc["instructor_name"] == "Prof. A. Sharma"
        assert up_doc["course_section"] == "CSE-A"

        assert await process_next_job(db_session, worker_id="test-worker") is True

        # Appears under correct course & content_type filter for student
        listed = await client.get(
            f"/api/v1/courses/{cs301['id']}/documents?content_type=professor_ppt",
            headers=stu_headers,
        )
        assert listed.status_code == 200
        assert len(listed.json()) == 1
        assert listed.json()[0]["semester_label"] == "Semester 5"

        detail = (await client.get(f"/api/v1/courses/{cs301['id']}", headers=stu_headers)).json()
        assert detail["university_name"] == "Bennett University"
        assert detail["academic_session"] == "Monsoon 2026"
        assert detail["mcp_available"] is True
        assert detail["embedding_model_name"] is not None

        # 4. Duplicate course request in same semester is rejected safely
        dup_course_req = await client.post(
            "/api/v1/courses/requests",
            json={
                "code": "CS301",
                "title": "Automata Theory",
                "program_id": prog["id"],
                "semester_id": sem5["id"],
            },
            headers=contrib_headers,
        )
        assert dup_course_req.status_code == 409
        assert dup_course_req.json()["error"]["code"] == "EXISTING_COURSE_CONFLICT"

        # 5. Contributor requests a genuinely missing course -> admin reviews & approves
        new_req = await client.post(
            "/api/v1/courses/requests",
            json={
                "code": "CS305",
                "title": "Compiler Construction",
                "program_id": prog["id"],
                "semester_id": sem5["id"],
                "academic_session": "Monsoon 2026",
            },
            headers=contrib_headers,
        )
        assert new_req.status_code == 201
        req_course = new_req.json()
        assert req_course["approval_status"] == "pending_review"
        assert req_course["is_published"] is False

        # Student cannot see unapproved requested course
        assert (
            await client.get(f"/api/v1/courses/{req_course['id']}", headers=stu_headers)
        ).status_code == 404

        pending_q = (await client.get("/api/v1/courses/requests", headers=admin_headers)).json()
        assert [c["code"] for c in pending_q] == ["CS305"]

        approved = await client.patch(
            f"/api/v1/courses/requests/{req_course['id']}",
            json={"action": "approve"},
            headers=admin_headers,
        )
        assert approved.status_code == 200
        assert approved.json()["approval_status"] == "approved"
        assert approved.json()["is_published"] is True
        assert (
            await client.get(f"/api/v1/courses/{req_course['id']}", headers=stu_headers)
        ).status_code == 200
    finally:
        monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
        monkeypatch.delenv("OCR_ENABLED", raising=False)
