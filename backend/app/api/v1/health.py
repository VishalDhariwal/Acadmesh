from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, require_roles
from app.core.database import engine, get_db
from app.models.documents import DocumentProcessingJob
from app.services.retrieval.query_cache import get_query_embedding_cache

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("/live")
async def liveness() -> dict[str, str]:
    """Basic process liveness probe."""
    return {"status": "ok"}


@router.get("/ready")
async def readiness(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """Readiness probe verifying PostgreSQL and pgvector extension availability."""
    try:
        await db.execute(text("SELECT 1"))
        vec_version = await db.scalar(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        )
        if not vec_version:
            raise RuntimeError("pgvector extension not installed")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "NOT_READY", "message": "Database or pgvector extension unavailable"},
        ) from exc
    return {"status": "ready", "pgvector": str(vec_version)}


@router.get("/metrics")
async def operational_metrics(
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Return operational metrics for query cache, DB pool, and ingestion queue."""
    cache = get_query_embedding_cache()
    total_lookups = cache.hits + cache.misses
    hit_rate = round(cache.hits / total_lookups, 4) if total_lookups > 0 else 0.0

    job_rows = (
        await db.execute(
            select(DocumentProcessingJob.status, func.count(DocumentProcessingJob.id)).group_by(
                DocumentProcessingJob.status
            )
        )
    ).all()
    pool = engine.pool
    return {
        "query_embedding_cache": {
            "hits": cache.hits,
            "misses": cache.misses,
            "hit_rate": hit_rate,
            "max_size": cache.max_size,
        },
        "db_pool": {
            "pool_size": getattr(pool, "size", lambda: None)(),
            "checked_in": getattr(pool, "checkedin", lambda: None)(),
            "checked_out": getattr(pool, "checkedout", lambda: None)(),
        },
        "ingestion_jobs": {str(st): int(cnt) for st, cnt in job_rows},
    }
