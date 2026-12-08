from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user
from app.core.database import get_db
from app.schemas.retrieval import RetrievalQueryRequest, RetrievalQueryResponse
from app.services.retrieval.engine import retrieve_course_material

router = APIRouter(prefix="/retrieval", tags=["RAG Retrieval"])


@router.post("/query", response_model=RetrievalQueryResponse)
async def query_course_retrieval(
    payload: RetrievalQueryRequest,
    allow_unverified: bool = Query(default=False),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> RetrievalQueryResponse:
    """Execute hybrid retrieval with strict course permissions and source citations."""
    return await retrieve_course_material(
        db,
        user=current_user,
        payload=payload,
        allow_unverified=allow_unverified and current_user.is_admin,
    )
