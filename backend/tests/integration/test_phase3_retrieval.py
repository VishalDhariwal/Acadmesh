from __future__ import annotations

import asyncio
import io
import os

import pptx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_engine_and_sessionmaker, get_db
from app.main import create_app
from app.services.auth_service import create_or_promote_admin
from app.services.ml.embeddings import get_embedding_provider
from app.services.ml.reranker import RerankerProvider
from app.services.retrieval.query_cache import get_query_embedding_cache
from app.worker import process_next_job


def _make_automata_slides() -> bytes:
    prs = pptx.Presentation()

    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Unit 1: DFA Minimization"
    s1.placeholders[1].text = (
        "Definition: DFA minimization merges equivalent states using Myhill-Nerode equivalence "
        "classes to produce the unique minimal deterministic finite automaton."
    )
    s1.notes_slide.notes_text_frame.text = (
        "Professor notes: Always eliminate unreachable states before "
        "building the distinguishability table."
    )

    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Numerical Example: Minimize DFA M1"
    s2.placeholders[1].text = (
        "Solved Example 1: Minimize the 5-state DFA M1 over {0,1} where q2 is accepting. "
        "Partition P0 = {q2}, {q0, q1, q3, q4}. Final minimal DFA has 3 states."
    )

    s3 = prs.slides.add_slide(prs.slide_layouts[1])
    s3.shapes.title.text = "Unit 3: Context-Free Grammars & CNF Derivation"
    s3.placeholders[1].text = (
        "Theorem: Every context-free grammar without epsilon can be converted into "
        "Chomsky Normal Form (A -> BC or A -> a)."
    )

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


@pytest.mark.asyncio
async def test_phase3_hybrid_retrieval_citations_isolation_and_concurrency(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "bge")
    monkeypatch.setenv("OCR_ENABLED", "false")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()
    get_query_embedding_cache().clear()

    await create_or_promote_admin(
        db_session,
        email="admin@bennett.edu.in",
        password="AdminPassword123!",
        full_name="Prof. Admin",
    )
    admin_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
    )
    admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

    # Create Course 1: Automata Theory + Units + Topics + Prerequisite
    c_auto = (
        await client.post(
            "/api/v1/courses",
            json={"code": "CS301", "title": "Automata Theory", "is_published": True},
            headers=admin_headers,
        )
    ).json()
    u1 = (
        await client.post(
            f"/api/v1/courses/{c_auto['id']}/units",
            json={"unit_number": 1, "title": "Finite Automata"},
            headers=admin_headers,
        )
    ).json()
    u3 = (
        await client.post(
            f"/api/v1/courses/{c_auto['id']}/units",
            json={"unit_number": 3, "title": "Context-Free Grammars"},
            headers=admin_headers,
        )
    ).json()
    t_dfa = (
        await client.post(
            f"/api/v1/units/{u1['id']}/topics",
            json={
                "title": "DFA Minimization",
                "summary_text": "Equivalence partitioning of DFA states",
            },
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
    await client.put(
        f"/api/v1/topics/{t_cfg['id']}/prerequisites",
        json={"prerequisites": [{"prerequisite_topic_id": t_dfa["id"], "strength": "required"}]},
        headers=admin_headers,
    )

    # Create Course 2: Machine Learning (to assert 0% cross-course leakage)
    c_ml = (
        await client.post(
            "/api/v1/courses",
            json={"code": "CS401", "title": "Machine Learning", "is_published": True},
            headers=admin_headers,
        )
    ).json()

    # Upload & process Course 1 PPTX, Course 1 PYQ TXT, and Course 2 DBSCAN TXT
    ppt_up = await client.post(
        f"/api/v1/courses/{c_auto['id']}/documents",
        files={
            "file": (
                "automata_prof_notes.pptx",
                _make_automata_slides(),
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
        data={
            "title": "Prof. Sharma Automata Slides",
            "content_type": "professor_ppt",
            "attribution_author": "Prof. A. Sharma",
        },
        headers=admin_headers,
    )
    assert ppt_up.status_code == 202

    pyq_text = (
        b"# Unit 3 PYQs\n\n"
        b"Q.1 [10 Marks] (End-Sem 2024): Convert the following Context-Free Grammar "
        b"into Chomsky Normal Form (CNF) and eliminate unit productions."
    )
    pyq_up = await client.post(
        f"/api/v1/courses/{c_auto['id']}/documents",
        files={"file": ("unit3_pyqs.txt", pyq_text, "text/plain")},
        data={
            "title": "Automata Unit 3 PYQ Bank",
            "content_type": "pyq",
            "unit_id": u3["id"],
        },
        headers=admin_headers,
    )
    assert pyq_up.status_code == 202

    # Unapproved document in Automata Theory must NOT leak to students
    secret_up = await client.post(
        f"/api/v1/courses/{c_auto['id']}/documents",
        files={
            "file": (
                "unverified_draft.txt",
                b"UNVERIFIED_SECRET_DFA_MINIMIZATION_DRAFT_TOKEN",
                "text/plain",
            )
        },
        data={"title": "Unverified Draft", "content_type": "lecture_notes"},
        headers=admin_headers,
    )
    secret_doc_id = secret_up.json()["document"]["id"]
    await client.patch(
        f"/api/v1/documents/{secret_doc_id}",
        json={"verification_status": "pending_review"},
        headers=admin_headers,
    )

    ml_up = await client.post(
        f"/api/v1/courses/{c_ml['id']}/documents",
        files={
            "file": (
                "dbscan.txt",
                b"DBSCAN density-based spatial clustering uses eps and minPts.",
                "text/plain",
            )
        },
        data={"title": "ML Clustering Notes", "content_type": "lecture_notes"},
        headers=admin_headers,
    )
    assert ml_up.status_code == 202

    # Process all 4 queued jobs
    for _ in range(4):
        assert await process_next_job(db_session, worker_id="test-worker") is True

    # Student registers and queries Automata Theory
    stu_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "student@bennett.edu.in",
            "password": "StrongPassword123!",
            "full_name": "Student Learner",
        },
    )
    stu_headers = {"Authorization": f"Bearer {stu_reg.json()['access_token']}"}

    # Test 1: Conceptual query from professor notes -> Slide 1 + strict citation
    res1 = await client.post(
        "/api/v1/retrieval/query",
        json={
            "course_id": c_auto["id"],
            "query": "Explain DFA minimization using my professor's notes",
            "top_k": 4,
        },
        headers=stu_headers,
    )
    assert res1.status_code == 200
    r1 = res1.json()
    assert r1["detected_intent"] == "learn_concept"
    assert r1["total_returned"] >= 1
    top1 = r1["results"][0]
    assert "DFA minimization" in top1["text"]
    assert top1["citation"]["document_title"] == "Prof. Sharma Automata Slides"
    assert top1["citation"]["slide_number"] == 1
    assert top1["citation"]["page_number"] is None
    assert top1["citation"]["attribution_author"] == "Prof. A. Sharma"
    assert top1["citation"]["unit"]["unit_number"] == 1
    assert all("UNVERIFIED_SECRET" not in r["text"] for r in r1["results"])
    assert all("DBSCAN" not in r["text"] for r in r1["results"])

    # Test 2: Numerical query -> Numerical Example Slide 2
    res2 = await client.post(
        "/api/v1/retrieval/query",
        json={
            "course_id": c_auto["id"],
            "query": "Give me a numerical question on minimizing a 5-state DFA M1",
            "top_k": 4,
        },
        headers=stu_headers,
    )
    assert res2.status_code == 200
    r2 = res2.json()
    assert r2["detected_intent"] == "solve_numerical"
    assert any(item["citation"]["slide_number"] == 2 for item in r2["results"])

    # Test 3: PYQ query -> Unit 3 PYQ TXT with page_number=None (never hallucinated!)
    res3 = await client.post(
        "/api/v1/retrieval/query",
        json={
            "course_id": c_auto["id"],
            "query": "Find previous-year questions from Unit 3",
            "top_k": 4,
        },
        headers=stu_headers,
    )
    assert res3.status_code == 200
    r3 = res3.json()
    assert r3["detected_intent"] == "find_pyqs"
    assert r3["results"][0]["citation"]["document_title"] == "Automata Unit 3 PYQ Bank"
    assert r3["results"][0]["citation"]["page_number"] is None
    assert r3["results"][0]["citation"]["slide_number"] is None

    # Test 4: Query embedding cache hit on repeated query & concurrent student burst
    res_repeat = await client.post(
        "/api/v1/retrieval/query",
        json={
            "course_id": c_auto["id"],
            "query": "Explain DFA minimization using my professor's notes",
            "top_k": 3,
        },
        headers=stu_headers,
    )
    assert res_repeat.status_code == 200
    assert res_repeat.json()["timing"]["cache_hit"] is True

    # Concurrent student burst using an independent AsyncSession per request (matching production)
    test_async_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://studyos:studyos_dev@localhost:5432/studyos_test",
    )
    pool_engine, pool_session_factory = create_engine_and_sessionmaker(test_async_url)
    concurrent_app = create_app()

    async def _pooled_get_db():
        async with pool_session_factory() as sess:
            yield sess

    concurrent_app.dependency_overrides[get_db] = _pooled_get_db

    async with AsyncClient(
        transport=ASGITransport(app=concurrent_app), base_url="http://testserver"
    ) as pooled_client:

        async def _concurrent_query(_: int) -> int:
            resp = await pooled_client.post(
                "/api/v1/retrieval/query",
                json={
                    "course_id": c_auto["id"],
                    "query": "Explain DFA minimization using my professor's notes",
                    "top_k": 3,
                },
                headers=stu_headers,
            )
            return resp.status_code

        statuses = await asyncio.gather(*[_concurrent_query(i) for i in range(25)])
    await pool_engine.dispose()
    assert statuses == [200] * 25

    # Test 5: Cross-course isolation — DBSCAN must return from ML course, never Automata Theory
    res_ml = await client.post(
        "/api/v1/retrieval/query",
        json={"course_id": c_ml["id"], "query": "Explain DBSCAN clustering", "top_k": 3},
        headers=stu_headers,
    )
    assert res_ml.status_code == 200
    assert "DBSCAN" in res_ml.json()["results"][0]["text"]

    # Test 6: Optional Reranker hook
    class _MockReranker(RerankerProvider):
        model_name = "mock-ce"

        def score(self, query: str, passages: list[str]) -> list[float]:
            del query
            return [2.0 if "Chomsky Normal Form" in p else -1.0 for p in passages]

    monkeypatch.setattr(
        "app.services.retrieval.engine.get_reranker_provider", lambda: _MockReranker()
    )
    res_rr = await client.post(
        "/api/v1/retrieval/query",
        json={
            "course_id": c_auto["id"],
            "query": "Chomsky Normal Form grammar",
            "rerank": True,
            "top_k": 3,
        },
        headers=stu_headers,
    )
    assert res_rr.status_code == 200
    assert res_rr.json()["reranked"] is True
    assert res_rr.json()["results"][0]["scores"]["rerank_score"] is not None
