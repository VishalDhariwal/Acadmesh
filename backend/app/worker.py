from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.logging import configure_logging
from app.models.documents import DocumentProcessingJob
from app.services.ingestion.pipeline import run_ingestion_job

logger = logging.getLogger(__name__)

ACTIVE_PROCESSING_STAGES = ("extracting", "structuring", "chunking", "embedding", "indexing")


async def rescue_stale_jobs(db: AsyncSession, *, stale_seconds: int) -> int:
    """Re-queue jobs whose worker heartbeat expired mid-processing."""
    cutoff = datetime.now(UTC) - timedelta(seconds=stale_seconds)
    result = await db.execute(
        update(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.status.in_(ACTIVE_PROCESSING_STAGES),
            DocumentProcessingJob.heartbeat_at < cutoff,
            DocumentProcessingJob.attempt_count < DocumentProcessingJob.max_attempts,
        )
        .values(
            status="queued",
            locked_by=None,
            locked_at=None,
            error_stage="watchdog",
            error_message="Rescued stale worker lock",
        )
    )
    await db.commit()
    return int(result.rowcount or 0)


async def claim_next_job(db: AsyncSession, *, worker_id: str) -> UUID | None:
    """Atomically claim the oldest queued job using PostgreSQL SKIP LOCKED."""
    stmt = (
        select(DocumentProcessingJob)
        .where(DocumentProcessingJob.status.in_(("uploaded", "queued")))
        .order_by(DocumentProcessingJob.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = await db.scalar(stmt)
    if job is None:
        return None

    now = datetime.now(UTC)
    job.attempt_count += 1
    job.locked_by = worker_id
    job.locked_at = now
    job.heartbeat_at = now
    if job.started_at is None:
        job.started_at = now
    job.status = "extracting"
    job_id = job.id
    await db.commit()
    return job_id


async def process_next_job(db: AsyncSession, *, worker_id: str = "studyos-worker") -> bool:
    """Claim and process a single queued job. Returns True if a job was processed."""
    job_id = await claim_next_job(db, worker_id=worker_id)
    if job_id is None:
        return False
    await run_ingestion_job(db, job_id)
    return True


async def run_worker_loop() -> None:
    """Continuously poll PostgreSQL for queued ingestion jobs until SIGINT/SIGTERM."""
    settings = get_settings()
    configure_logging(settings.log_level)
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("StudyOS ingestion worker started (worker_id=%s)", worker_id)
    ticks = 0
    while not stop_event.is_set():
        processed = False
        try:
            async with AsyncSessionLocal() as db:
                if ticks % 15 == 0:
                    rescued = await rescue_stale_jobs(
                        db, stale_seconds=settings.worker_stale_lock_seconds
                    )
                    if rescued:
                        logger.warning("Rescued %d stale ingestion jobs", rescued)
                processed = await process_next_job(db, worker_id=worker_id)
        except Exception:
            logger.exception("Unhandled error in ingestion worker poll cycle")

        ticks += 1
        if not processed:
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=settings.worker_poll_interval_seconds
                )
            except TimeoutError:
                pass

    logger.info("StudyOS ingestion worker shutting down cleanly")


def main() -> None:
    asyncio.run(run_worker_loop())


if __name__ == "__main__":
    main()
