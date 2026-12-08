from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user
from app.core.database import get_db
from app.schemas.common import APIMessage
from app.schemas.progress import (
    CourseLearningProgressRead,
    NextTopicRecommendationRead,
    RevisionTopicsRead,
    StudentNoteCreate,
    StudentNoteRead,
    StudentNoteUpdate,
    TopicProgressUpdatedRead,
    UpdateTopicProgressRequest,
)
from app.services import progress_service

router = APIRouter(tags=["Learning Progress & Private Notes"])


@router.get("/courses/{course_id}/progress", response_model=CourseLearningProgressRead)
async def get_progress(
    course_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CourseLearningProgressRead:
    return await progress_service.get_learning_progress(db, course_id=course_id, user=current_user)


@router.put(
    "/courses/{course_id}/topics/{topic_id}/progress",
    response_model=TopicProgressUpdatedRead,
)
async def update_progress(
    course_id: UUID,
    topic_id: UUID,
    payload: UpdateTopicProgressRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TopicProgressUpdatedRead:
    return await progress_service.update_topic_progress(
        db, course_id=course_id, topic_id=topic_id, user=current_user, payload=payload
    )


@router.get(
    "/courses/{course_id}/progress/next-topic",
    response_model=NextTopicRecommendationRead,
)
async def next_topic(
    course_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NextTopicRecommendationRead:
    return await progress_service.get_next_learning_topic(
        db, course_id=course_id, user=current_user
    )


@router.get("/courses/{course_id}/progress/revision", response_model=RevisionTopicsRead)
async def revision_topics(
    course_id: UUID,
    include_hard_topics: bool = Query(default=True),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> RevisionTopicsRead:
    return await progress_service.get_revision_topics(
        db,
        course_id=course_id,
        user=current_user,
        include_hard_topics=include_hard_topics,
    )


@router.get("/courses/{course_id}/notes", response_model=list[StudentNoteRead])
async def list_notes(
    course_id: UUID,
    topic_id: UUID | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[StudentNoteRead]:
    return await progress_service.list_student_notes(
        db, course_id=course_id, user=current_user, topic_id=topic_id
    )


@router.post(
    "/courses/{course_id}/notes",
    response_model=StudentNoteRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_note(
    course_id: UUID,
    payload: StudentNoteCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StudentNoteRead:
    return await progress_service.create_student_note(
        db, course_id=course_id, user=current_user, payload=payload
    )


@router.patch("/notes/{note_id}", response_model=StudentNoteRead)
async def update_note(
    note_id: UUID,
    payload: StudentNoteUpdate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StudentNoteRead:
    return await progress_service.update_student_note(
        db, note_id=note_id, user=current_user, payload=payload
    )


@router.delete("/notes/{note_id}", response_model=APIMessage)
async def delete_note(
    note_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await progress_service.delete_student_note(db, note_id=note_id, user=current_user)
    return APIMessage(message="Note deleted")
