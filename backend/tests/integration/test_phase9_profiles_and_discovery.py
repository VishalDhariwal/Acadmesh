from __future__ import annotations

from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import AcademicYear, Course, University
from app.services.auth_service import create_or_promote_admin


@pytest.mark.asyncio
async def test_phase9_test_d_academic_profiles_and_semester_discovery(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Test D: Student academic profile & semester-aware course discovery."""
    await create_or_promote_admin(
        db_session,
        email="admin@bennett.edu.in",
        password="AdminPassword123!",
        full_name="Bennett Admin",
    )
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
    )
    assert login_res.status_code == 200
    admin_headers = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

    # Seed another university tenant with its own published course (must never leak)
    other_uni = University(
        name="Other Institute",
        slug="other-inst",
        email_domains=["other.edu"],
        is_active=True,
    )
    db_session.add(other_uni)
    await db_session.flush()
    other_course = Course(
        university_id=other_uni.id,
        code="EXT501",
        title="External Foreign Course",
        slug="ext501-external",
        is_published=True,
        approval_status="approved",
    )
    db_session.add(other_course)
    await db_session.commit()

    # Create B.Tech CSE & B.Tech AI-ML programs + 2026-27 academic year
    cse_prog = (
        await client.post(
            "/api/v1/programs",
            json={
                "name": "B.Tech CSE",
                "code": "BTECH-CSE",
                "degree_type": "B.Tech",
                "duration_years": 4,
            },
            headers=admin_headers,
        )
    ).json()
    aiml_prog = (
        await client.post(
            "/api/v1/programs",
            json={
                "name": "B.Tech AI-ML",
                "code": "BTECH-AIML",
                "degree_type": "B.Tech",
                "duration_years": 4,
            },
            headers=admin_headers,
        )
    ).json()

    yr_26_27 = AcademicYear(
        university_id=cse_prog["university_id"],
        label="2026-27",
        start_date=date(2026, 7, 15),
        end_date=date(2027, 5, 30),
        is_current=True,
        progression_order=1,
    )
    db_session.add(yr_26_27)
    await db_session.commit()
    await db_session.refresh(yr_26_27)

    # Create Semesters 1, 3, 5, 6, 7 under B.Tech CSE and Semester 5 under B.Tech AI-ML
    cse_sems: dict[int, str] = {}
    for num in (1, 3, 5, 6, 7):
        sem = (
            await client.post(
                "/api/v1/semesters",
                json={
                    "program_id": cse_prog["id"],
                    "academic_year_id": str(yr_26_27.id),
                    "number": num,
                    "label": f"Semester {num}",
                },
                headers=admin_headers,
            )
        ).json()
        cse_sems[num] = sem["id"]

    aiml_sem5 = (
        await client.post(
            "/api/v1/semesters",
            json={
                "program_id": aiml_prog["id"],
                "academic_year_id": str(yr_26_27.id),
                "number": 5,
                "label": "Semester 5",
            },
            headers=admin_headers,
        )
    ).json()

    # Sample courses across Sem 1, 3, 5, 6 (year 3 pair), 7 + AI-ML Sem 5
    created_courses = {}
    for code, title, p_id, s_id, session_lbl in [
        ("CS101", "Programming Fundamentals", cse_prog["id"], cse_sems[1], "Monsoon 2026"),
        ("CS201", "Data Structures", cse_prog["id"], cse_sems[3], "Monsoon 2026"),
        ("CS301", "Automata Theory", cse_prog["id"], cse_sems[5], "Monsoon 2026"),
        ("CS302", "Software Engineering", cse_prog["id"], cse_sems[6], "Spring 2027"),
        ("CS401", "Compiler Design", cse_prog["id"], cse_sems[7], "Monsoon 2026"),
        ("AI301", "Deep Learning", aiml_prog["id"], aiml_sem5["id"], "Monsoon 2026"),
    ]:
        res = await client.post(
            "/api/v1/courses",
            json={
                "code": code,
                "title": title,
                "program_id": p_id,
                "semester_id": s_id,
                "academic_session": session_lbl,
                "is_published": True,
            },
            headers=admin_headers,
        )
        assert res.status_code == 201
        created_courses[code] = res.json()

    # Public onboarding academic options endpoint exposes university hierarchy cleanly
    opts_res = await client.get("/api/v1/auth/academic-options")
    assert opts_res.status_code == 200
    opts_json = opts_res.json()
    assert len(opts_json["programs"]) == 2
    assert len(opts_json["academic_years"]) == 1

    # Register Student B: B.Tech CSE, admission batch 2024, Third Year (3), Semester 5
    stu_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "studentb@bennett.edu.in",
            "password": "StrongPassword123!",
            "full_name": "Student B",
            "program_id": cse_prog["id"],
            "admission_batch_year": 2024,
            "current_academic_year_id": str(yr_26_27.id),
            "current_year_of_study": 3,
            "current_semester_number": 5,
        },
    )
    assert stu_reg.status_code == 201
    stu_headers = {"Authorization": f"Bearer {stu_reg.json()['access_token']}"}

    prof_res = await client.get("/api/v1/auth/profile", headers=stu_headers)
    assert prof_res.status_code == 200
    prof_json = prof_res.json()
    assert prof_json["program_code"] == "BTECH-CSE"
    assert prof_json["user"]["admission_batch_year"] == 2024
    assert prof_json["user"]["current_year_of_study"] == 3
    assert prof_json["user"]["current_semester_number"] == 5
    assert prof_json["year_of_study_label"] == "Third Year"

    # 1. Default library prioritizes Sem 5 in B.Tech CSE only (no other sems/programs/unis)
    default_list = (await client.get("/api/v1/courses", headers=stu_headers)).json()
    assert [c["code"] for c in default_list] == ["CS301"]

    # 2. My Academic Year shows Third Year B.Tech CSE courses (Semesters 5 & 6)
    yr_list = (
        await client.get("/api/v1/courses?scope=my_academic_year", headers=stu_headers)
    ).json()
    assert [c["code"] for c in yr_list] == ["CS301", "CS302"]

    # 3. All Semesters shows all published courses in Bennett (excluding Other Institute)
    all_list = (await client.get("/api/v1/courses?scope=all_semesters", headers=stu_headers)).json()
    assert [c["code"] for c in all_list] == ["AI301", "CS101", "CS201", "CS301", "CS302", "CS401"]

    # 5. Cross-university filter returns empty; explicit program filter excludes non-match
    foreign_filter = (
        await client.get(f"/api/v1/courses?university_id={other_uni.id}", headers=stu_headers)
    ).json()
    assert foreign_filter == []

    aiml_filter = (
        await client.get(
            f"/api/v1/courses?scope=all_semesters&program_id={aiml_prog['id']}",
            headers=stu_headers,
        )
    ).json()
    assert [c["code"] for c in aiml_filter] == ["AI301"]

    # 6. Student can still access & explore courses in other semesters (e.g. Sem 7 CS401)
    sem7_detail = await client.get(
        f"/api/v1/courses/{created_courses['CS401']['id']}", headers=stu_headers
    )
    assert sem7_detail.status_code == 200
    assert sem7_detail.json()["code"] == "CS401"

    # 4. Changing student's semester immediately changes default library results
    upd_prof = await client.patch(
        "/api/v1/auth/profile",
        json={"current_year_of_study": 4, "current_semester_number": 7},
        headers=stu_headers,
    )
    assert upd_prof.status_code == 200
    assert upd_prof.json()["year_of_study_label"] == "Fourth Year"
    assert upd_prof.json()["user"]["current_semester_number"] == 7

    new_default = (await client.get("/api/v1/courses", headers=stu_headers)).json()
    assert [c["code"] for c in new_default] == ["CS401"]

    # Verify recomputing from admission batch (2024 vs 2026-27) restores computed progression
    recomputed = await client.patch(
        "/api/v1/auth/profile",
        json={"admission_batch_year": 2025, "recompute_progression": True},
        headers=stu_headers,
    )
    assert recomputed.status_code == 200
    assert recomputed.json()["is_progression_overridden"] is False
    assert recomputed.json()["user"]["current_year_of_study"] == 2
