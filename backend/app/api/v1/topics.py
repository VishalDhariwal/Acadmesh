from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.core.database import get_db
from app.schemas.academic import (
    ReorderRequest,
    SubtopicCreate,
    SubtopicRead,
    SubtopicUpdate,
    TopicCreate,
    TopicPrerequisiteRead,
    TopicPrerequisitesUpdate,
    TopicRead,
    TopicUpdate,
)
from app.schemas.common import APIMessage
from app.services import academic_service

router = APIRouter(tags=["Topics & Subtopics"])


@router.post(
    "/units/{unit_id}/topics", response_model=TopicRead, status_code=status.HTTP_201_CREATED
)
async def create_topic(
    unit_id: UUID,
    payload: TopicCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> TopicRead:
    return await academic_service.create_topic(
        db, unit_id=unit_id, user=current_user, payload=payload
    )


@router.get("/topics/{topic_id}", response_model=TopicRead)
async def get_topic(
    topic_id: UUID,
    _: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TopicRead:
    return await academic_service.get_topic_read(db, topic_id)


@router.patch("/topics/{topic_id}", response_model=TopicRead)
async def update_topic(
    topic_id: UUID,
    payload: TopicUpdate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> TopicRead:
    return await academic_service.update_topic(
        db, topic_id=topic_id, user=current_user, payload=payload
    )


@router.delete("/topics/{topic_id}", response_model=APIMessage)
async def delete_topic(
    topic_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.delete_topic(db, topic_id=topic_id, user=current_user)
    return APIMessage(message="Topic deleted")


@router.post("/units/{unit_id}/topics/reorder", response_model=APIMessage)
async def reorder_topics(
    unit_id: UUID,
    payload: ReorderRequest,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.reorder_topics(
        db, unit_id=unit_id, user=current_user, ordered_ids=payload.ordered_ids
    )
    return APIMessage(message="Topics reordered")


@router.put("/topics/{topic_id}/prerequisites", response_model=list[TopicPrerequisiteRead])
async def set_topic_prerequisites(
    topic_id: UUID,
    payload: TopicPrerequisitesUpdate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> list[TopicPrerequisiteRead]:
    return await academic_service.update_topic_prerequisites(
        db, topic_id=topic_id, user=current_user, items=payload.prerequisites
    )


@router.post(
    "/topics/{topic_id}/subtopics",
    response_model=SubtopicRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_subtopic(
    topic_id: UUID,
    payload: SubtopicCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> SubtopicRead:
    return await academic_service.create_subtopic(
        db, topic_id=topic_id, user=current_user, payload=payload
    )


@router.patch("/subtopics/{subtopic_id}", response_model=SubtopicRead)
async def update_subtopic(
    subtopic_id: UUID,
    payload: SubtopicUpdate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> SubtopicRead:
    return await academic_service.update_subtopic(
        db, subtopic_id=subtopic_id, user=current_user, payload=payload
    )


@router.delete("/subtopics/{subtopic_id}", response_model=APIMessage)
async def delete_subtopic(
    subtopic_id: UUID,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await academic_service.delete_subtopic(db, subtopic_id=subtopic_id, user=current_user)
    return APIMessage(message="Subtopic deleted")
