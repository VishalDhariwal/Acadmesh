from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db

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
