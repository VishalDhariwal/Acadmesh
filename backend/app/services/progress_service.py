from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.models.academic import CourseUnit, Topic, TopicPrerequisite
from app.models.learning import StudentLearningProgress, StudentNote, StudentTopicStatus
from app.schemas.progress import (
    CourseLearningProgressRead,
    CourseProgressStatsRead,
    NextTopicRecommendationRead,
    RevisionTopicsRead,
    StudentNoteCreate,
    StudentNoteRead,
    StudentNoteUpdate,
    TopicProgressItemRead,
    TopicProgressUpdatedRead,
    UpdateTopicProgressRequest,
)
from app.services.academic_service import _ensure_course_read_access


def _not_found(entity: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "NOT_FOUND", "message": f"{entity} not found"},
    )


async def _load_ordered_course_topics(
    db: AsyncSession, course_id: UUID
) -> tuple[list[CourseUnit], list[Topic], dict[UUID, CourseUnit]]:
    units = list(
        await db.scalars(
            select(CourseUnit)
            .where(CourseUnit.course_id == course_id)
            .order_by(CourseUnit.sequence_order.asc())
        )
    )
    unit_map = {u.id: u for u in units}
    unit_order = {u.id: idx for idx, u in enumerate(units)}
    topics = list(
        await db.scalars(
            select(Topic).where(Topic.course_id == course_id).order_by(Topic.sequence_order.asc())
        )
    )
    topics.sort(
        key=lambda t: (
            unit_order.get(t.unit_id, 10**6) if t.unit_id else 10**6,
            t.sequence_order,
        )
    )
    return units, topics, unit_map


def _to_topic_progress_item(
    topic: Topic,
    unit_map: dict[UUID, CourseUnit],
    status_row: StudentTopicStatus | None,
) -> TopicProgressItemRead:
    unit = unit_map.get(topic.unit_id) if topic.unit_id else None
    return TopicProgressItemRead(
        topic_id=topic.id,
        unit_id=topic.unit_id,
        unit_number=unit.unit_number if unit else None,
        unit_title=unit.title if unit else None,
        title=topic.title,
        sequence_order=topic.sequence_order,
        status=status_row.status if status_row else "not_started",  # type: ignore[arg-type]
        difficulty=status_row.difficulty if status_row else None,  # type: ignore[arg-type]
        marked_for_revision=status_row.marked_for_revision if status_row else False,
        revision_count=status_row.revision_count if status_row else 0,
        last_interacted_at=status_row.last_interacted_at if status_row else None,
        completed_at=status_row.completed_at if status_row else None,
    )


async def get_learning_progress(
    db: AsyncSession, *, course_id: UUID, user: CurrentUser
) -> CourseLearningProgressRead:
    """Return strictly student-scoped progress across all topics in a course."""
    await _ensure_course_read_access(db, course_id, user)
    _, topics, unit_map = await _load_ordered_course_topics(db, course_id)

    course_prog = await db.scalar(
        select(StudentLearningProgress).where(
            StudentLearningProgress.user_id == user.id,
            StudentLearningProgress.course_id == course_id,
        )
    )
    status_rows = {
        row.topic_id: row
        for row in await db.scalars(
            select(StudentTopicStatus).where(
                StudentTopicStatus.user_id == user.id,
                StudentTopicStatus.course_id == course_id,
            )
        )
    }

    items = [_to_topic_progress_item(t, unit_map, status_rows.get(t.id)) for t in topics]
    topic_title_map = {t.id: t.title for t in topics}

    completed = sum(1 for it in items if it.status == "completed")
    in_progress = sum(1 for it in items if it.status == "in_progress")
    not_started = sum(1 for it in items if it.status == "not_started")
    marked_rev = sum(1 for it in items if it.marked_for_revision)

    return CourseLearningProgressRead(
        course_id=course_id,
        last_studied_topic_id=course_prog.last_studied_topic_id if course_prog else None,
        last_studied_topic_title=(
            topic_title_map.get(course_prog.last_studied_topic_id)
            if course_prog and course_prog.last_studied_topic_id
            else None
        ),
        last_studied_at=course_prog.last_studied_at if course_prog else None,
        stats=CourseProgressStatsRead(
            total_topics=len(items),
            completed=completed,
            in_progress=in_progress,
            not_started=not_started,
            marked_for_revision=marked_rev,
        ),
        topics=items,
    )


async def update_topic_progress(
    db: AsyncSession,
    *,
    course_id: UUID,
    topic_id: UUID,
    user: CurrentUser,
    payload: UpdateTopicProgressRequest,
) -> TopicProgressUpdatedRead:
    """Explicitly update student topic progress (blocks implicit completion)."""
    await _ensure_course_read_access(db, course_id, user)
    topic = await db.get(Topic, topic_id)
    if topic is None or topic.course_id != course_id:
        raise _not_found("Topic in this course")

    if payload.status == "completed" and not payload.confirm_explicit:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "EXPLICIT_CONFIRMATION_REQUIRED",
                "message": (
                    "Topic completion requires explicit confirmation (confirm_explicit=true)"
                ),
            },
        )

    now = datetime.now(UTC)
    row = await db.scalar(
        select(StudentTopicStatus).where(
            StudentTopicStatus.user_id == user.id,
            StudentTopicStatus.topic_id == topic_id,
        )
    )
    if row is None:
        row = StudentTopicStatus(
            user_id=user.id,
            course_id=course_id,
            topic_id=topic_id,
            status="not_started",
            marked_for_revision=False,
            revision_count=0,
        )
        db.add(row)

    if payload.status is not None:
        row.status = payload.status
        if payload.status == "completed":
            row.completed_at = now
        else:
            row.completed_at = None
    if payload.difficulty is not None:
        row.difficulty = payload.difficulty
    if payload.marked_for_revision is not None:
        row.marked_for_revision = payload.marked_for_revision
    if payload.increment_revision_count:
        row.revision_count += 1
    row.last_interacted_at = now

    course_prog = await db.scalar(
        select(StudentLearningProgress).where(
            StudentLearningProgress.user_id == user.id,
            StudentLearningProgress.course_id == course_id,
        )
    )
    if course_prog is None:
        course_prog = StudentLearningProgress(
            user_id=user.id,
            course_id=course_id,
            last_studied_topic_id=topic_id,
            last_studied_at=now,
        )
        db.add(course_prog)
    else:
        course_prog.last_studied_topic_id = topic_id
        course_prog.last_studied_at = now

    await db.commit()
    await db.refresh(row)
    return TopicProgressUpdatedRead(
        course_id=course_id,
        topic_id=topic_id,
        status=row.status,  # type: ignore[arg-type]
        difficulty=row.difficulty,  # type: ignore[arg-type]
        marked_for_revision=row.marked_for_revision,
        revision_count=row.revision_count,
        updated_at=row.updated_at,
    )


async def get_next_learning_topic(
    db: AsyncSession, *, course_id: UUID, user: CurrentUser
) -> NextTopicRecommendationRead:
    """Recommend the next topic respecting required prerequisites and current student status."""
    await _ensure_course_read_access(db, course_id, user)
    _, topics, unit_map = await _load_ordered_course_topics(db, course_id)
    if not topics:
        return NextTopicRecommendationRead(
            course_id=course_id,
            recommended_topic=None,
            reason=None,
            blocked_topics_count=0,
            revision_due_count=0,
        )

    topic_ids = [t.id for t in topics]
    status_rows = {
        row.topic_id: row
        for row in await db.scalars(
            select(StudentTopicStatus).where(
                StudentTopicStatus.user_id == user.id,
                StudentTopicStatus.course_id == course_id,
            )
        )
    }

    req_prereqs: dict[UUID, list[UUID]] = defaultdict(list)
    prereq_edges = list(
        await db.scalars(
            select(TopicPrerequisite).where(
                TopicPrerequisite.topic_id.in_(topic_ids),
                TopicPrerequisite.strength == "required",
            )
        )
    )
    for edge in prereq_edges:
        req_prereqs[edge.topic_id].append(edge.prerequisite_topic_id)

    def _prereqs_met(tid: UUID) -> bool:
        for pid in req_prereqs.get(tid, []):
            st = status_rows.get(pid)
            if st is None or st.status != "completed":
                return False
        return True

    revision_due = sum(
        1 for st in status_rows.values() if st.marked_for_revision or st.difficulty == "hard"
    )

    blocked = 0
    in_progress_candidate: Topic | None = None
    ready_candidate: Topic | None = None

    for topic in topics:
        st = status_rows.get(topic.id)
        cur_status = st.status if st else "not_started"
        if cur_status == "completed":
            continue
        if not _prereqs_met(topic.id):
            blocked += 1
            continue
        if cur_status == "in_progress" and in_progress_candidate is None:
            in_progress_candidate = topic
        elif cur_status == "not_started" and ready_candidate is None:
            ready_candidate = topic

    chosen = in_progress_candidate or ready_candidate
    reason: str | None = None
    if chosen is not None:
        reason = "continuation" if chosen is in_progress_candidate else "prerequisites_met"

    return NextTopicRecommendationRead(
        course_id=course_id,
        recommended_topic=(
            _to_topic_progress_item(chosen, unit_map, status_rows.get(chosen.id))
            if chosen
            else None
        ),
        reason=reason,
        blocked_topics_count=blocked,
        revision_due_count=revision_due,
    )


async def get_revision_topics(
    db: AsyncSession,
    *,
    course_id: UUID,
    user: CurrentUser,
    include_hard_topics: bool = True,
) -> RevisionTopicsRead:
    """Return topics flagged for revision or rated hard by this student."""
    await _ensure_course_read_access(db, course_id, user)
    _, topics, unit_map = await _load_ordered_course_topics(db, course_id)
    status_rows = {
        row.topic_id: row
        for row in await db.scalars(
            select(StudentTopicStatus).where(
                StudentTopicStatus.user_id == user.id,
                StudentTopicStatus.course_id == course_id,
            )
        )
    }

    selected: list[TopicProgressItemRead] = []
    for t in topics:
        st = status_rows.get(t.id)
        if st is None:
            continue
        if st.marked_for_revision or (include_hard_topics and st.difficulty == "hard"):
            selected.append(_to_topic_progress_item(t, unit_map, st))

    return RevisionTopicsRead(course_id=course_id, revision_topics=selected)


# --- Private Student Notes (Strictly user_id isolated) ---


async def list_student_notes(
    db: AsyncSession,
    *,
    course_id: UUID,
    user: CurrentUser,
    topic_id: UUID | None = None,
) -> list[StudentNoteRead]:
    await _ensure_course_read_access(db, course_id, user)
    stmt = (
        select(StudentNote)
        .where(StudentNote.user_id == user.id, StudentNote.course_id == course_id)
        .order_by(StudentNote.updated_at.desc())
    )
    if topic_id is not None:
        stmt = stmt.where(StudentNote.topic_id == topic_id)
    rows = await db.scalars(stmt)
    return [StudentNoteRead.model_validate(r, from_attributes=True) for r in rows]


async def create_student_note(
    db: AsyncSession,
    *,
    course_id: UUID,
    user: CurrentUser,
    payload: StudentNoteCreate,
) -> StudentNoteRead:
    await _ensure_course_read_access(db, course_id, user)
    if payload.unit_id is not None:
        unit = await db.get(CourseUnit, payload.unit_id)
        if unit is None or unit.course_id != course_id:
            raise _not_found("Unit in this course")
    if payload.topic_id is not None:
        topic = await db.get(Topic, payload.topic_id)
        if topic is None or topic.course_id != course_id:
            raise _not_found("Topic in this course")

    note = StudentNote(
        user_id=user.id,
        course_id=course_id,
        unit_id=payload.unit_id,
        topic_id=payload.topic_id,
        title=payload.title.strip(),
        content_md=payload.content_md,
        is_private=True,
    )
    db.add(note)
    await db.commit()
    await db.refresh(note)
    return StudentNoteRead.model_validate(note, from_attributes=True)


async def update_student_note(
    db: AsyncSession,
    *,
    note_id: UUID,
    user: CurrentUser,
    payload: StudentNoteUpdate,
) -> StudentNoteRead:
    note = await db.scalar(
        select(StudentNote).where(StudentNote.id == note_id, StudentNote.user_id == user.id)
    )
    if note is None:
        raise _not_found("Note")
    if payload.title is not None:
        note.title = payload.title.strip()
    if payload.content_md is not None:
        note.content_md = payload.content_md
    await db.commit()
    await db.refresh(note)
    return StudentNoteRead.model_validate(note, from_attributes=True)


async def delete_student_note(db: AsyncSession, *, note_id: UUID, user: CurrentUser) -> None:
    note = await db.scalar(
        select(StudentNote).where(StudentNote.id == note_id, StudentNote.user_id == user.id)
    )
    if note is None:
        raise _not_found("Note")
    await db.delete(note)
    await db.commit()
