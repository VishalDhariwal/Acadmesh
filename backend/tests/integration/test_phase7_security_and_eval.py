from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.rate_limit import get_rate_limiter
from app.services.auth_service import create_or_promote_admin
from tests.evals.run_eval import run_evaluation


@pytest.mark.asyncio
async def test_security_headers_metrics_rbac_and_rate_limiting(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_rate_limiter().clear()
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MIN", "5")
    get_settings.cache_clear()

    try:
        await create_or_promote_admin(
            db_session,
            email="admin@bennett.edu.in",
            password="AdminPassword123!",
            full_name="Admin",
        )

        live = await client.get("/api/v1/health/live")
        assert live.status_code == 200
        assert live.headers["x-content-type-options"] == "nosniff"
        assert live.headers["x-frame-options"] == "DENY"
        assert "x-request-id" in live.headers

        # Student blocked from /health/metrics
        reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "student@bennett.edu.in",
                "password": "StrongPassword123!",
                "full_name": "Student",
            },
        )
        stu_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        denied = await client.get("/api/v1/health/metrics", headers=stu_headers)
        assert denied.status_code == 403

        # Admin accesses /health/metrics
        login = await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@bennett.edu.in", "password": "AdminPassword123!"},
        )
        assert login.status_code == 200
        admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        metrics = await client.get("/api/v1/health/metrics", headers=admin_headers)
        assert metrics.status_code == 200
        assert "query_embedding_cache" in metrics.json()
        assert "db_pool" in metrics.json()

        # Auth rate limit triggers 429 after 5 attempts/min
        statuses = []
        for _ in range(5):
            r = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@bennett.edu.in", "password": "wrong"},
            )
            statuses.append(r.status_code)
            if r.status_code == 429:
                assert "retry-after" in r.headers
        assert 429 in statuses
    finally:
        get_rate_limiter().clear()
        monkeypatch.delenv("AUTH_RATE_LIMIT_PER_MIN", raising=False)
        monkeypatch.delenv("RATE_LIMIT_ENABLED", raising=False)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_phase7_real_university_eval_and_100_concurrent_requests() -> None:
    get_rate_limiter().clear()
    summary = await run_evaluation(concurrent_requests=100)

    by_mode = {m["mode"]: m for m in summary["modes"]}
    hybrid = by_mode["hybrid"]
    vec = by_mode["vector_only"]
    fts = by_mode["fts_only"]

    assert hybrid["recall_at_5"] >= 0.90
    assert hybrid["mrr_at_5"] >= 0.85
    assert hybrid["citation_accuracy"] >= 0.90
    assert hybrid["cross_course_leak_rate"] == 0.0
    assert hybrid["recall_at_5"] >= vec["recall_at_5"]
    assert hybrid["recall_at_5"] >= fts["recall_at_5"]

    load = summary["concurrent_load"]
    assert load["requests"] == 100
    assert load["succeeded"] == 100
    assert summary["mcp_sample_response_chars"] <= 6000
