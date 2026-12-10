from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app.core.config import get_settings
from app.core.database import create_engine_and_sessionmaker, get_db
from app.main import create_app

TEST_ASYNC_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://studyos:studyos_dev@localhost:5432/studyos_test",
)
TEST_SYNC_URL = TEST_ASYNC_URL.replace("+asyncpg", "+psycopg")

_BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session", autouse=True)
def apply_test_migrations() -> None:
    """Run Alembic migrations against the isolated studyos_test database."""
    alembic_cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("version_path_separator", "os")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_SYNC_URL)
    command.upgrade(alembic_cfg, "head")


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide a clean async session per test after truncating application tables."""
    engine, session_factory = create_engine_and_sessionmaker(TEST_ASYNC_URL)

    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                TRUNCATE TABLE
                    audit_logs,
                    student_notes,
                    student_topic_status,
                    student_learning_progress,
                    document_reports,
                    document_chunks,
                    document_assets,
                    document_processing_jobs,
                    document_versions,
                    documents,
                    document_blobs,
                    topic_prerequisites,
                    subtopics,
                    topics,
                    course_units,
                    course_versions,
                    course_permissions,
                    course_contributors,
                    course_enrollments,
                    courses,
                    semesters,
                    academic_branches,
                    academic_years,
                    academic_programs,
                    oauth_authorization_codes,
                    oauth_clients,
                    mcp_access_tokens,
                    refresh_tokens,
                    user_roles,
                    users,
                    universities
                RESTART IDENTITY CASCADE
                """
            )
        )

    async with session_factory() as session:
        yield session

    await engine.dispose()


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP test client wired to test DB session."""
    get_settings.cache_clear()
    app = create_app()

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
