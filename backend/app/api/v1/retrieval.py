from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user
from app.core.database import get_db
from app.schemas.retrieval import RetrievalQueryRequest, RetrievalQueryResponse
from app.services.source_router import execute_remote_source_retrieval

router = APIRouter(prefix="/retrieval", tags=["RAG Retrieval"])


@router.post("/query", response_model=RetrievalQueryResponse)
async def query_course_retrieval(
    payload: RetrievalQueryRequest,
    allow_unverified: bool = Query(default=False),
    x_studyos_local_gateway: str | None = Header(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> RetrievalQueryResponse:
    """Execute explicit shared/local/both retrieval with source validation and provenance."""
    return await execute_remote_source_retrieval(
        db,
        user=current_user,
        payload=payload,
        allow_unverified=allow_unverified and current_user.is_admin,
        header_local_gateway_url=x_studyos_local_gateway,
    )
