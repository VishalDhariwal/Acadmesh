from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.academic import Course, University
from app.models.users import User
from app.services.ml.embeddings import ensure_active_embedding_model, get_embedding_provider


@pytest.mark.asyncio
async def test_phase8_schema_constraints_and_embedding_provenance(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "bge")
    monkeypatch.setenv("EMBEDDING_MODEL_NAME", "BAAI/bge-small-en-v1.5")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    try:
        provider = get_embedding_provider()
        model_row = await ensure_active_embedding_model(db_session, provider)
        assert model_row.model_name == "BAAI/bge-small-en-v1.5"
        assert model_row.dimension == 384
        assert model_row.normalize_embeddings is True
        assert model_row.pipeline_version == "1.0.0"
        assert model_row.chunking_config_json["soft_target_tokens"] == 340

        uni = University(
            name="Bennett University",
            slug="bennett-phase8",
            email_domains=["bennett.edu.in"],
            is_active=True,
        )
        db_session.add(uni)
        await db_session.commit()
        uni_id = uni.id

        bad_user = User(
            university_id=uni_id,
            email="bad@bennett.edu.in",
            password_hash="hash",
            full_name="Bad Source User",
            preferred_knowledge_source="invalid_source",
        )
        db_session.add(bad_user)
        with pytest.raises(IntegrityError):
            await db_session.flush()
        await db_session.rollback()

        bad_sem_user = User(
            university_id=uni_id,
            email="badsem@bennett.edu.in",
            password_hash="hash",
            full_name="Bad Semester User",
            current_semester_number=17,
        )
        db_session.add(bad_sem_user)
        with pytest.raises(IntegrityError):
            await db_session.flush()
        await db_session.rollback()

        bad_course = Course(
            university_id=uni_id,
            code="CS999",
            title="Bad Status Course",
            slug="cs999",
            approval_status="unknown_status",
        )
        db_session.add(bad_course)
        with pytest.raises(IntegrityError):
            await db_session.flush()
        await db_session.rollback()
    finally:
        monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
        monkeypatch.delenv("EMBEDDING_MODEL_NAME", raising=False)
        monkeypatch.delenv("EMBEDDING_DIMENSION", raising=False)
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
