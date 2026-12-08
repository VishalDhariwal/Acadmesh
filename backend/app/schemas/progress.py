from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

TopicProgressStatus = Literal["not_started", "in_progress", "completed"]
TopicDifficulty = Literal["easy", "medium", "hard"]


class TopicProgressItemRead(BaseModel):
    topic_id: UUID
    unit_id: UUID | None
    unit_number: int | None
    unit_title: str | None
    title: str
    sequence_order: int
    status: TopicProgressStatus
    difficulty: TopicDifficulty | None
    marked_for_revision: bool
    revision_count: int
    last_interacted_at: datetime | None
    completed_at: datetime | None


class CourseProgressStatsRead(BaseModel):
    total_topics: int
    completed: int
    in_progress: int
    not_started: int
    marked_for_revision: int


class CourseLearningProgressRead(BaseModel):
    course_id: UUID
    last_studied_topic_id: UUID | None
    last_studied_topic_title: str | None
    last_studied_at: datetime | None
    stats: CourseProgressStatsRead
    topics: list[TopicProgressItemRead]


class UpdateTopicProgressRequest(BaseModel):
    status: TopicProgressStatus | None = None
    difficulty: TopicDifficulty | None = None
    marked_for_revision: bool | None = None
    increment_revision_count: bool = False
    confirm_explicit: bool = True


class TopicProgressUpdatedRead(BaseModel):
    course_id: UUID
    topic_id: UUID
    status: TopicProgressStatus
    difficulty: TopicDifficulty | None
    marked_for_revision: bool
    revision_count: int
    updated_at: datetime


class NextTopicRecommendationRead(BaseModel):
    course_id: UUID
    recommended_topic: TopicProgressItemRead | None
    reason: str | None
    blocked_topics_count: int
    revision_due_count: int


class RevisionTopicsRead(BaseModel):
    course_id: UUID
    revision_topics: list[TopicProgressItemRead]


class StudentNoteCreate(BaseModel):
    unit_id: UUID | None = None
    topic_id: UUID | None = None
    title: str = Field(min_length=1, max_length=255)
    content_md: str = Field(min_length=1, max_length=20000)


class StudentNoteUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    content_md: str | None = Field(default=None, min_length=1, max_length=20000)


class StudentNoteRead(BaseModel):
    id: UUID
    user_id: UUID
    course_id: UUID
    unit_id: UUID | None
    topic_id: UUID | None
    title: str
    content_md: str
    is_private: bool
    created_at: datetime
    updated_at: datetime
