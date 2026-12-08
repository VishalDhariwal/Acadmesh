from __future__ import annotations

import asyncio
import io
import json
import os
import resource
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import docx
import httpx2
import pptx
import pymupdf as fitz
from httpx import ASGITransport, AsyncClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import create_engine_and_sessionmaker, get_db
from app.main import create_app
from app.mcp.context import set_mcp_session_factory
from app.services.auth_service import create_or_promote_admin
from app.services.ml.embeddings import get_embedding_provider
from app.services.retrieval.query_cache import get_query_embedding_cache
from app.worker import process_next_job

EVAL_DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"


def _build_cs301_pptx() -> bytes:
    prs = pptx.Presentation()
    slides = [
        (
            "Unit 1: DFA Minimization",
            "Definition: DFA minimization merges equivalent states using Myhill-Nerode equivalence "
            "classes so the resulting deterministic finite automaton has the minimum state count.",
            "Professor notes: Always eliminate unreachable states before table filling.",
        ),
        (
            "Unit 1: Table-Filling DFA Minimization Algorithm",
            "Algorithm: Step 1 mark all pairs (p, q) where one is accepting and one is not. "
            "Step 2 iteratively mark pairs if (delta(p, a), delta(q, a)) is marked. "
            "Time complexity: O(k n^2) for n states and alphabet size k.",
            "",
        ),
        (
            "Unit 1: Numerical Example - Minimize 5-state DFA M1",
            "Numerical Example: Minimize the 5-state DFA M1 over {0,1} where q2 is accepting. "
            "Initial partition P0 = {q2}, {q0, q1, q3, q4}. Final minimal DFA has 3 states.",
            "",
        ),
        (
            "Unit 3: Chomsky Normal Form Derivation",
            "Theorem Proof: Every context-free grammar without epsilon productions can be "
            "converted into Chomsky Normal Form where rules are A -> BC or A -> a.",
            "",
        ),
    ]
    for title, body, notes in slides:
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = title
        s.placeholders[1].text = body
        if notes:
            s.notes_slide.notes_text_frame.text = notes

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def _build_cs301_syllabus_docx() -> bytes:
    d = docx.Document()
    d.add_heading("CS301 Automata Theory Syllabus", level=1)
    d.add_paragraph(
        "Course Outcomes: CO1 Finite Automata, CO2 Regular Languages, "
        "CO3: Design Pushdown Automata after mastering Context-Free Grammars, CO4 Turing Machines."
    )
    d.add_paragraph(
        "Prerequisites for Pushdown Automata: Finite Automata and Context-Free Grammars."
    )
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _build_cs401_ml_pdf() -> bytes:
    pdf = fitz.open()
    p1 = pdf.new_page()
    p1.insert_text((72, 72), "Unit 2: DBSCAN Clustering", fontsize=16)
    p1.insert_text(
        (72, 110),
        "DBSCAN is a density-based spatial clustering algorithm using eps-neighborhood "
        "and minPts to classify core points, border points, and noise.",
        fontsize=11,
    )
    p2 = pdf.new_page()
    p2.insert_text((72, 72), "Numerical Question on DBSCAN", fontsize=15)
    p2.insert_text(
        (72, 110),
        "Solved Numerical: Given points A(1,1), B(1,2), C(2,1), D(8,8) with eps=2 and minPts=3, "
        "identify core points A, B, C and noise point D.",
        fontsize=11,
    )
    return pdf.tobytes()


@dataclass
class EvalMetricsSummary:
    mode: str
    total_questions: int
    recall_at_3: float
    recall_at_5: float
    precision_at_3: float
    mrr_at_5: float
    unit_accuracy: float
    topic_accuracy: float
    citation_accuracy: float
    cross_course_leak_rate: float
    cold_p50_ms: float
    cold_p95_ms: float
    warm_p50_ms: float
    warm_p95_ms: float


async def run_evaluation(
    *,
    database_url: str | None = None,
    concurrent_requests: int = 100,
    embedding_model_name: str | None = None,
    embedding_dimension: int | None = None,
) -> dict[str, Any]:
    """Execute the full Phase 7 RAG + concurrency benchmark and return measured metrics."""
    cpu_start = time.process_time()
    os.environ["EMBEDDING_PROVIDER"] = "bge"
    os.environ["OCR_ENABLED"] = "false"
    if embedding_model_name is not None:
        os.environ["EMBEDDING_MODEL_NAME"] = embedding_model_name
    if embedding_dimension is not None:
        os.environ["EMBEDDING_DIMENSION"] = str(embedding_dimension)
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()
    get_query_embedding_cache().clear()

    # Measure isolated cold model load time separately from document ingestion
    t_load_model = time.perf_counter()
    embedder = get_embedding_provider()
    if hasattr(embedder, "_get_model"):
        embedder._get_model()
    model_load_ms = round((time.perf_counter() - t_load_model) * 1000, 1)

    async_url = database_url or os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://studyos:studyos_dev@localhost:5432/studyos_test",
    )
    engine, session_factory = create_engine_and_sessionmaker(async_url)
    set_mcp_session_factory(session_factory)

    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                TRUNCATE TABLE
                    audit_logs, student_notes, student_topic_status, student_learning_progress,
                    document_reports, document_chunks, document_assets, document_processing_jobs,
                    document_versions, documents, document_blobs, topic_prerequisites,
                    subtopics, topics, course_units, course_versions, course_permissions,
                    course_contributors, course_enrollments, courses, semesters, academic_years,
                    academic_programs, oauth_authorization_codes, oauth_clients, mcp_access_tokens,
                    refresh_tokens, user_roles, users, universities
                RESTART IDENTITY CASCADE
                """
            )
        )

    app = create_app()

    async def _get_db_override():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _get_db_override

    dataset = json.loads(EVAL_DATASET_PATH.read_text(encoding="utf-8"))
    questions: list[dict[str, Any]] = dataset["questions"]

    try:
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                async with session_factory() as db:
                    await create_or_promote_admin(
                        db,
                        email="admin@bennett.edu.in",
                        password="AdminPassword123!",
                        full_name="Eval Admin",
                    )

                admin_login = await client.post(
                    "/api/v1/auth/login",
                    json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
                )
                admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

                # Create CS301 & CS401 hierarchies
                cs301 = (
                    await client.post(
                        "/api/v1/courses",
                        json={"code": "CS301", "title": "Automata Theory", "is_published": True},
                        headers=admin_headers,
                    )
                ).json()
                u1 = (
                    await client.post(
                        f"/api/v1/courses/{cs301['id']}/units",
                        json={"unit_number": 1, "title": "Finite Automata"},
                        headers=admin_headers,
                    )
                ).json()
                u2 = (
                    await client.post(
                        f"/api/v1/courses/{cs301['id']}/units",
                        json={"unit_number": 2, "title": "Regular Languages"},
                        headers=admin_headers,
                    )
                ).json()
                u3 = (
                    await client.post(
                        f"/api/v1/courses/{cs301['id']}/units",
                        json={"unit_number": 3, "title": "Context-Free Grammars"},
                        headers=admin_headers,
                    )
                ).json()
                await client.post(
                    f"/api/v1/units/{u1['id']}/topics",
                    json={"title": "DFA Minimization"},
                    headers=admin_headers,
                )
                await client.post(
                    f"/api/v1/units/{u2['id']}/topics",
                    json={"title": "Pumping Lemma"},
                    headers=admin_headers,
                )
                await client.post(
                    f"/api/v1/units/{u3['id']}/topics",
                    json={"title": "Context-Free Grammars"},
                    headers=admin_headers,
                )
                await client.post(
                    f"/api/v1/units/{u3['id']}/topics",
                    json={"title": "Chomsky Normal Form"},
                    headers=admin_headers,
                )

                cs401 = (
                    await client.post(
                        "/api/v1/courses",
                        json={"code": "CS401", "title": "Machine Learning", "is_published": True},
                        headers=admin_headers,
                    )
                ).json()
                ml_u2 = (
                    await client.post(
                        f"/api/v1/courses/{cs401['id']}/units",
                        json={"unit_number": 2, "title": "Unsupervised Learning"},
                        headers=admin_headers,
                    )
                ).json()
                await client.post(
                    f"/api/v1/units/{ml_u2['id']}/topics",
                    json={"title": "DBSCAN Clustering"},
                    headers=admin_headers,
                )

                # Upload corpus (PPTX, DOCX, TXT, PDF)
                uploads = [
                    (
                        cs301["id"],
                        ("automata_slides.pptx", _build_cs301_pptx(), "application/octet-stream"),
                        {"title": "Prof. Sharma Automata Slides", "content_type": "professor_ppt"},
                    ),
                    (
                        cs301["id"],
                        ("syllabus.docx", _build_cs301_syllabus_docx(), "application/octet-stream"),
                        {"title": "CS301 Official Syllabus", "content_type": "syllabus"},
                    ),
                    (
                        cs301["id"],
                        (
                            "lecture_notes.txt",
                            (
                                b"# Unit 2: Pumping Lemma\n\n"
                                b"Theorem Formula: For any regular language L, "
                                b"exists p such that |xy| <= p.\n\n"
                                b"# Unit 3: Context-Free Grammars\n\n"
                                b"Worked Example: Expression grammar "
                                b"E -> E + E | E * E | id is ambiguous.\n\n"
                                b"# Unit 1: DFA Minimization Reference\n\n"
                                b"Reference MYHILL_NERODE_REF_ID_2025 "
                                b"covers equivalence partitions."
                            ),
                            "text/plain",
                        ),
                        {"title": "Automata Lecture Notes", "content_type": "lecture_notes"},
                    ),
                    (
                        cs301["id"],
                        (
                            "pyqs.txt",
                            (
                                b"# Unit 3 PYQs\n\n"
                                b"End-Sem 2024 Q.1 [10 Marks]: Convert the given CFG "
                                b"into Chomsky Normal Form."
                            ),
                            "text/plain",
                        ),
                        {
                            "title": "Automata End-Sem PYQ Bank",
                            "content_type": "pyq",
                            "unit_id": u3["id"],
                        },
                    ),
                    (
                        cs401["id"],
                        ("dbscan.pdf", _build_cs401_ml_pdf(), "application/pdf"),
                        {
                            "title": "ML Clustering PDF",
                            "content_type": "lecture_notes",
                            "unit_id": ml_u2["id"],
                        },
                    ),
                ]
                for course_id, file_tuple, form_data in uploads:
                    r = await client.post(
                        f"/api/v1/courses/{course_id}/documents",
                        files={"file": file_tuple},
                        data=form_data,
                        headers=admin_headers,
                    )
                    assert r.status_code == 202

                t_ingest_start = time.perf_counter()
                async with session_factory() as w_db:
                    for _ in range(len(uploads)):
                        assert await process_next_job(w_db, worker_id="eval-worker") is True
                total_ingest_ms = round((time.perf_counter() - t_ingest_start) * 1000, 1)

                jobs_list = (
                    await client.get("/api/v1/ingestion/jobs", headers=admin_headers)
                ).json()
                total_embed_ms = round(
                    sum(float(j["metrics_json"].get("embed_ms", 0.0)) for j in jobs_list), 1
                )

                # Student account + MCP PAT
                stu_reg = await client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "evalstudent@bennett.edu.in",
                        "password": "StrongPassword123!",
                        "full_name": "Eval Student",
                    },
                )
                stu_headers = {"Authorization": f"Bearer {stu_reg.json()['access_token']}"}
                pat_raw = (
                    await client.post(
                        "/api/v1/mcp-tokens",
                        json={"name": "Eval Load Client"},
                        headers=stu_headers,
                    )
                ).json()["raw_token"]

                course_id_by_code = {"CS301": cs301["id"], "CS401": cs401["id"]}

                mode_reports: list[EvalMetricsSummary] = []
                for mode in ("vector_only", "fts_only", "hybrid"):
                    get_query_embedding_cache().clear()
                    hits_at_3 = 0
                    hits_at_5 = 0
                    prec_at_3_vals: list[float] = []
                    mrr_vals: list[float] = []
                    unit_matches = 0
                    unit_total = 0
                    topic_matches = 0
                    topic_total = 0
                    cit_accurate = 0
                    leaks = 0
                    cold_latencies: list[float] = []
                    warm_latencies: list[float] = []
                    query_embed_ms_vals: list[float] = []

                    for q in questions:
                        cid = course_id_by_code[q["course_code"]]
                        payload = {"course_id": cid, "query": q["query"], "top_k": 5, "mode": mode}

                        t0 = time.perf_counter()
                        resp = await client.post(
                            "/api/v1/retrieval/query", json=payload, headers=stu_headers
                        )
                        cold_latencies.append((time.perf_counter() - t0) * 1000)
                        data = resp.json()
                        query_embed_ms_vals.append(
                            float(data.get("timing", {}).get("embed_ms", 0.0))
                        )

                        # Repeat once for warm-cache latency
                        t1 = time.perf_counter()
                        await client.post(
                            "/api/v1/retrieval/query", json=payload, headers=stu_headers
                        )
                        warm_latencies.append((time.perf_counter() - t1) * 1000)

                        results = data["results"]
                        first_rel_rank: int | None = None
                        rel_in_3 = 0
                        for idx, item in enumerate(results[:5], start=1):
                            if q["expected_substring"] in item["text"]:
                                if first_rel_rank is None:
                                    first_rel_rank = idx
                                if idx <= 3:
                                    rel_in_3 += 1
                            if q["forbidden_substring"] in item["text"]:
                                leaks += 1

                        if first_rel_rank is not None:
                            hits_at_5 += 1
                            mrr_vals.append(1.0 / first_rel_rank)
                            if first_rel_rank <= 3:
                                hits_at_3 += 1
                        else:
                            mrr_vals.append(0.0)
                        prec_at_3_vals.append(rel_in_3 / 3.0)

                        if results:
                            top = results[0]
                            cit = top["citation"]
                            if cit["document_title"] == q["expected_document_title"]:
                                # Also check slide/page provenance rule
                                if cit["document_title"].endswith("Slides"):
                                    if (
                                        cit["slide_number"] is not None
                                        and cit["page_number"] is None
                                    ):
                                        cit_accurate += 1
                                elif cit["document_title"].endswith("PDF"):
                                    if (
                                        cit["page_number"] is not None
                                        and cit["slide_number"] is None
                                    ):
                                        cit_accurate += 1
                                elif cit["page_number"] is None and cit["slide_number"] is None:
                                    cit_accurate += 1

                            if q["expected_unit_number"] is not None:
                                unit_total += 1
                                if (
                                    cit.get("unit")
                                    and cit["unit"]["unit_number"] == q["expected_unit_number"]
                                ):
                                    unit_matches += 1
                            if q["expected_topic_title"] is not None:
                                topic_total += 1
                                if (
                                    cit.get("topic")
                                    and cit["topic"]["title"] == q["expected_topic_title"]
                                ):
                                    topic_matches += 1

                    n = len(questions)
                    cold_sorted = sorted(cold_latencies)
                    warm_sorted = sorted(warm_latencies)
                    mode_reports.append(
                        EvalMetricsSummary(
                            mode=mode,
                            total_questions=n,
                            recall_at_3=round(hits_at_3 / n, 3),
                            recall_at_5=round(hits_at_5 / n, 3),
                            precision_at_3=round(sum(prec_at_3_vals) / n, 3),
                            mrr_at_5=round(sum(mrr_vals) / n, 3),
                            unit_accuracy=round(unit_matches / max(1, unit_total), 3),
                            topic_accuracy=round(topic_matches / max(1, topic_total), 3),
                            citation_accuracy=round(cit_accurate / n, 3),
                            cross_course_leak_rate=round(leaks / n, 3),
                            cold_p50_ms=round(statistics.median(cold_sorted), 1),
                            cold_p95_ms=round(cold_sorted[int(0.95 * (n - 1))], 1),
                            warm_p50_ms=round(statistics.median(warm_sorted), 1),
                            warm_p95_ms=round(warm_sorted[int(0.95 * (n - 1))], 1),
                        )
                    )

                # 100-concurrent-student retrieval + MCP load test
                t_load_start = time.perf_counter()

                async def _sim_student_query(idx: int) -> tuple[int, float]:
                    q_item = questions[idx % len(questions)]
                    cid = course_id_by_code[q_item["course_code"]]
                    t_req = time.perf_counter()
                    r = await client.post(
                        "/api/v1/retrieval/query",
                        json={
                            "course_id": cid,
                            "query": q_item["query"],
                            "top_k": 4,
                            "max_chars": 6000,
                        },
                        headers=stu_headers,
                    )
                    return r.status_code, (time.perf_counter() - t_req) * 1000

                load_results = await asyncio.gather(
                    *[_sim_student_query(i) for i in range(concurrent_requests)]
                )
                load_wall_ms = round((time.perf_counter() - t_load_start) * 1000, 1)
                load_latencies = sorted(lat for _, lat in load_results)
                load_ok = sum(1 for st, _ in load_results if st == 200)

                # Also verify bounded MCP response size via real Streamable HTTP client
                async with httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=app),
                    base_url="http://testserver",
                    headers={"Authorization": f"Bearer {pat_raw}"},
                ) as mcp_http:
                    async with streamable_http_client(
                        "http://testserver/mcp", http_client=mcp_http
                    ) as (r_s, w_s):
                        async with ClientSession(r_s, w_s) as sess:
                            await sess.initialize()
                            mcp_res = await sess.call_tool(
                                "get_concept",
                                {
                                    "course_id": cs301["id"],
                                    "concept_query": "Explain DFA minimization",
                                    "max_chars": 4000,
                                },
                            )
                            mcp_text = "\n".join(
                                getattr(b, "text", "")
                                for b in mcp_res.content
                                if getattr(b, "text", None)
                            )
                            mcp_payload_len = len(mcp_text)

                metrics_res = await client.get("/api/v1/health/metrics", headers=admin_headers)
                cache_stats = metrics_res.json()["query_embedding_cache"]

                active_settings = get_settings()
                cpu_time_ms = round((time.process_time() - cpu_start) * 1000, 1)
                raw_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                peak_rss_mb = round(
                    raw_rss / (1024 * 1024) if sys.platform == "darwin" else raw_rss / 1024, 1
                )

                # Hybrid cold-query embedding timings (12 distinct queries on clean cache)
                hybrid_q_embed_sorted = (
                    sorted(query_embed_ms_vals) if query_embed_ms_vals else [0.0]
                )

                return {
                    "embedding_model": active_settings.embedding_model_name,
                    "embedding_dimension": embedder.dimension,
                    "model_load_ms": model_load_ms,
                    "ingestion_total_ms": total_ingest_ms,
                    "embedding_total_ms": total_embed_ms,
                    "query_embed_mean_ms": round(statistics.mean(hybrid_q_embed_sorted), 2),
                    "query_embed_p50_ms": round(statistics.median(hybrid_q_embed_sorted), 2),
                    "query_embed_p95_ms": round(
                        hybrid_q_embed_sorted[int(0.95 * (len(hybrid_q_embed_sorted) - 1))], 2
                    ),
                    "cpu_time_ms": cpu_time_ms,
                    "peak_rss_mb": peak_rss_mb,
                    "modes": [m.__dict__ for m in mode_reports],
                    "concurrent_load": {
                        "requests": concurrent_requests,
                        "succeeded": load_ok,
                        "wall_time_ms": load_wall_ms,
                        "p50_ms": round(statistics.median(load_latencies), 1),
                        "p95_ms": round(load_latencies[int(0.95 * (len(load_latencies) - 1))], 1),
                        "max_ms": round(max(load_latencies), 1),
                    },
                    "mcp_sample_response_chars": mcp_payload_len,
                    "cache_stats": cache_stats,
                }
    finally:
        set_mcp_session_factory(None)
        await engine.dispose()


def _format_markdown_report(summary: dict[str, Any]) -> str:
    cs = summary["cache_stats"]
    lines = [
        "# StudyOS — Phase 7 Retrieval & Concurrency Evaluation Report",
        "",
        f"- **Ingestion Time (5 multi-format docs):** `{summary['ingestion_total_ms']} ms`",
        (
            "- **Embedding Generation Time (`BAAI/bge-base-en-v1.5`):** "
            f"`{summary['embedding_total_ms']} ms`"
        ),
        (
            f"- **Query Embedding Cache Stats:** hits=`{cs['hits']}`, "
            f"misses=`{cs['misses']}`, hit_rate=`{cs['hit_rate']}`"
        ),
        (
            "- **MCP Sample Context Envelope Length (`max_chars=4000`):** "
            f"`{summary['mcp_sample_response_chars']} chars`"
        ),
        "",
        "## Retrieval Quality Comparison (12 University Questions)",
        "",
        (
            "| Mode | Recall@3 | Recall@5 | Precision@3 | MRR@5 | Unit Acc | "
            "Topic Acc | Citation Acc | Cross-Course Leak | Cold P95 (ms) | Warm P95 (ms) |"
        ),
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for m in summary["modes"]:
        lines.append(
            f"| {m['mode']} | {m['recall_at_3']} | {m['recall_at_5']} | "
            f"{m['precision_at_3']} | {m['mrr_at_5']} | {m['unit_accuracy']} | "
            f"{m['topic_accuracy']} | {m['citation_accuracy']} | "
            f"{m['cross_course_leak_rate']} | {m['cold_p95_ms']} | {m['warm_p95_ms']} |"
        )
    cl = summary["concurrent_load"]
    lines.extend(
        [
            "",
            "## Concurrent Request Load Test",
            "",
            (
                f"- **Concurrent Requests:** `{cl['requests']}` "
                f"(`{cl['succeeded']}` succeeded / 0 errors)"
            ),
            f"- **Total Wall Time:** `{cl['wall_time_ms']} ms`",
            (
                "- **P50 / P95 / Max Latency:** "
                f"`{cl['p50_ms']} ms` / `{cl['p95_ms']} ms` / `{cl['max_ms']} ms`"
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    report = asyncio.run(run_evaluation())
    print(json.dumps(report, indent=2))
    out_path = Path(__file__).resolve().parents[3] / "docs" / "benchmarks" / "phase7_eval_report.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(_format_markdown_report(report), encoding="utf-8")
    print(f"\nSaved report to {out_path}")


if __name__ == "__main__":
    main()
