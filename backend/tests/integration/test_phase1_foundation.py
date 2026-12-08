from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.auth_service import create_or_promote_admin


@pytest.mark.asyncio
async def test_health_endpoints(client: AsyncClient) -> None:
    live = await client.get("/api/v1/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"

    ready = await client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["pgvector"]


@pytest.mark.asyncio
async def test_student_registration_refresh_rotation_and_reuse_detection(
    client: AsyncClient,
) -> None:
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "student1@bennett.edu.in",
            "password": "StrongPassword123!",
            "full_name": "Aarav Sharma",
            "student_roll_no": "E22CSEU001",
        },
    )
    assert reg.status_code == 201
    body = reg.json()
    assert body["user"]["roles"] == ["student"]
    access_token = body["access_token"]
    refresh_1 = body["refresh_token"]

    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "student1@bennett.edu.in"

    # Rotate refresh token cleanly
    rot = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert rot.status_code == 200
    refresh_2 = rot.json()["refresh_token"]
    assert refresh_2 != refresh_1

    # Reusing refresh_1 must trigger reuse detection and revoke refresh_2 too
    reused = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert reused.status_code == 401
    assert reused.json()["error"]["code"] == "TOKEN_REUSE_DETECTED"

    revoked_next = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_2})
    assert revoked_next.status_code == 401


@pytest.mark.asyncio
async def test_rbac_blocks_student_from_admin_and_course_creation(
    client: AsyncClient,
) -> None:
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "student2@bennett.edu.in",
            "password": "StrongPassword123!",
            "full_name": "Priya Nair",
        },
    )
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    prog_res = await client.post(
        "/api/v1/programs",
        json={"name": "B.Tech CSE", "code": "BTECH-CSE"},
        headers=headers,
    )
    assert prog_res.status_code == 403

    course_res = await client.post(
        "/api/v1/courses",
        json={"code": "CS301", "title": "Automata Theory"},
        headers=headers,
    )
    assert course_res.status_code == 403

    students_res = await client.get("/api/v1/admin/students", headers=headers)
    assert students_res.status_code == 403


@pytest.mark.asyncio
async def test_phase1_admin_creates_automata_course_and_academic_hierarchy(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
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
    assert login.status_code == 200
    admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    # 1. Configure University & Hierarchy (Program -> Year -> Semester)
    prog = await client.post(
        "/api/v1/programs",
        json={
            "name": "B.Tech Computer Science and Engineering",
            "code": "BTECH-CSE",
            "degree_type": "B.Tech",
            "duration_years": 4,
        },
        headers=admin_headers,
    )
    assert prog.status_code == 201
    program_id = prog.json()["id"]

    year = await client.post(
        "/api/v1/academic-years",
        json={"label": "2026-27", "is_current": True},
        headers=admin_headers,
    )
    assert year.status_code == 201
    year_id = year.json()["id"]

    sem = await client.post(
        "/api/v1/semesters",
        json={
            "program_id": program_id,
            "academic_year_id": year_id,
            "number": 5,
            "label": "Semester 5",
        },
        headers=admin_headers,
    )
    assert sem.status_code == 201
    semester_id = sem.json()["id"]

    # 2. Create Automata Theory course
    course = await client.post(
        "/api/v1/courses",
        json={
            "code": "CS301",
            "title": "Automata Theory",
            "description": "Formal languages, finite automata, CFGs, PDA, and Turing machines",
            "program_id": program_id,
            "semester_id": semester_id,
            "access_policy": "university_open",
            "is_published": True,
        },
        headers=admin_headers,
    )
    assert course.status_code == 201
    course_id = course.json()["id"]

    # Duplicate course code in same semester should 409
    dup_course = await client.post(
        "/api/v1/courses",
        json={
            "code": "CS301",
            "title": "Automata Theory Duplicate",
            "program_id": program_id,
            "semester_id": semester_id,
        },
        headers=admin_headers,
    )
    assert dup_course.status_code == 409

    # 3. Create Units and reorder
    u3 = await client.post(
        f"/api/v1/courses/{course_id}/units",
        json={"unit_number": 3, "title": "Context-Free Grammars"},
        headers=admin_headers,
    )
    u1 = await client.post(
        f"/api/v1/courses/{course_id}/units",
        json={"unit_number": 1, "title": "Finite Automata"},
        headers=admin_headers,
    )
    assert u3.status_code == 201 and u1.status_code == 201
    u3_id, u1_id = u3.json()["id"], u1.json()["id"]

    reorder = await client.post(
        f"/api/v1/courses/{course_id}/units/reorder",
        json={"ordered_ids": [u1_id, u3_id]},
        headers=admin_headers,
    )
    assert reorder.status_code == 200

    # 4. Create Topics, Subtopic, and Prerequisite DAG
    t_dfa = await client.post(
        f"/api/v1/units/{u1_id}/topics",
        json={
            "title": "DFA Minimization",
            "difficulty_level": "intermediate",
            "estimated_minutes": 45,
        },
        headers=admin_headers,
    )
    t_cfg = await client.post(
        f"/api/v1/units/{u3_id}/topics",
        json={
            "title": "CFG Simplification",
            "difficulty_level": "intermediate",
            "estimated_minutes": 50,
        },
        headers=admin_headers,
    )
    assert t_dfa.status_code == 201 and t_cfg.status_code == 201
    dfa_id, cfg_id = t_dfa.json()["id"], t_cfg.json()["id"]

    sub = await client.post(
        f"/api/v1/topics/{cfg_id}/subtopics",
        json={"title": "Chomsky Normal Form"},
        headers=admin_headers,
    )
    assert sub.status_code == 201

    prereq = await client.put(
        f"/api/v1/topics/{cfg_id}/prerequisites",
        json={"prerequisites": [{"prerequisite_topic_id": dfa_id, "strength": "required"}]},
        headers=admin_headers,
    )
    assert prereq.status_code == 200
    assert prereq.json()[0]["title"] == "DFA Minimization"

    # Attempting to add reverse prerequisite (cycle) must fail with 422
    cycle = await client.put(
        f"/api/v1/topics/{dfa_id}/prerequisites",
        json={"prerequisites": [{"prerequisite_topic_id": cfg_id, "strength": "required"}]},
        headers=admin_headers,
    )
    assert cycle.status_code == 422
    assert cycle.json()["error"]["code"] == "PREREQUISITE_CYCLE"

    # 5. Verify full hierarchy read and dashboard summary
    detail = await client.get(f"/api/v1/courses/{course_id}", headers=admin_headers)
    assert detail.status_code == 200
    detail_json = detail.json()
    assert detail_json["unit_count"] == 2
    assert detail_json["topic_count"] == 2
    assert detail_json["units"][0]["title"] == "Finite Automata"
    assert detail_json["units"][1]["title"] == "Context-Free Grammars"
    assert detail_json["units"][1]["topics"][0]["subtopics"][0]["title"] == "Chomsky Normal Form"

    # 6. Verify student can see published course and enroll
    stu_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "learner@bennett.edu.in",
            "password": "StrongPassword123!",
            "full_name": "Rohan Gupta",
        },
    )
    stu_headers = {"Authorization": f"Bearer {stu_reg.json()['access_token']}"}
    enroll = await client.post(f"/api/v1/courses/{course_id}/enroll", headers=stu_headers)
    assert enroll.status_code == 200

    stu_courses = await client.get("/api/v1/courses", headers=stu_headers)
    assert stu_courses.status_code == 200
    assert len(stu_courses.json()) == 1
    assert stu_courses.json()[0]["is_enrolled"] is True

    summary = await client.get("/api/v1/dashboard/summary", headers=admin_headers)
    assert summary.status_code == 200
    s_json = summary.json()
    assert s_json["total_courses"] == 1
    assert s_json["published_courses"] == 1
    assert s_json["total_units"] == 2
    assert s_json["total_topics"] == 2
    assert s_json["active_students"] == 1

    # 7. Admin settings check
    settings_res = await client.get("/api/v1/admin/settings", headers=admin_headers)
    assert settings_res.status_code == 200
    assert settings_res.json()["embedding_model_name"] == "BAAI/bge-small-en-v1.5"
    assert settings_res.json()["embedding_dimension"] == 384
    assert settings_res.json()["embedding_normalize"] is True
    assert settings_res.json()["pipeline_version"] == "1.0.0"

    # 8. Prerequisite self-reference and cross-course isolation checks
    self_prereq = await client.put(
        f"/api/v1/topics/{dfa_id}/prerequisites",
        json={"prerequisites": [{"prerequisite_topic_id": dfa_id, "strength": "required"}]},
        headers=admin_headers,
    )
    assert self_prereq.status_code == 422
    assert self_prereq.json()["error"]["code"] == "SELF_PREREQUISITE"

    other_course = await client.post(
        "/api/v1/courses",
        json={"code": "CS302", "title": "Compiler Design", "is_published": True},
        headers=admin_headers,
    )
    other_unit = await client.post(
        f"/api/v1/courses/{other_course.json()['id']}/units",
        json={"title": "Lexical Analysis"},
        headers=admin_headers,
    )
    other_topic = await client.post(
        f"/api/v1/units/{other_unit.json()['id']}/topics",
        json={"title": "Tokenization"},
        headers=admin_headers,
    )
    cross_prereq = await client.put(
        f"/api/v1/topics/{dfa_id}/prerequisites",
        json={
            "prerequisites": [
                {"prerequisite_topic_id": other_topic.json()["id"], "strength": "required"}
            ]
        },
        headers=admin_headers,
    )
    assert cross_prereq.status_code == 422
    assert cross_prereq.json()["error"]["code"] == "INVALID_PREREQUISITE"


@pytest.mark.asyncio
async def test_email_domain_enforcement_and_admin_user_management(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    await create_or_promote_admin(
        db_session,
        email="admin@bennett.edu.in",
        password="AdminPassword123!",
        full_name="Admin User",
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
    )
    admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    # Restrict registration to bennett.edu.in
    uni_patch = await client.patch(
        "/api/v1/university",
        json={"email_domains": ["bennett.edu.in"]},
        headers=admin_headers,
    )
    assert uni_patch.status_code == 200

    blocked = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "outsider@gmail.com",
            "password": "StrongPassword123!",
            "full_name": "Outsider",
        },
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "EMAIL_DOMAIN_NOT_ALLOWED"

    allowed = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "contributor@bennett.edu.in",
            "password": "StrongPassword123!",
            "full_name": "Student Contributor",
        },
    )
    assert allowed.status_code == 201
    user_id = allowed.json()["user"]["id"]

    # Admin promotes to contributor and checks suspension
    promoted = await client.patch(
        f"/api/v1/admin/users/{user_id}/roles",
        json={"roles": ["student", "contributor"]},
        headers=admin_headers,
    )
    assert promoted.status_code == 200
    assert sorted(promoted.json()["roles"]) == ["contributor", "student"]

    suspended = await client.patch(
        f"/api/v1/admin/users/{user_id}/status",
        json={"is_active": False},
        headers=admin_headers,
    )
    assert suspended.status_code == 200

    blocked_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "contributor@bennett.edu.in", "password": "StrongPassword123!"},
    )
    assert blocked_login.status_code == 403
