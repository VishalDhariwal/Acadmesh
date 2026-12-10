from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ROOT_ENV_PATH = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional root .env."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT_ENV_PATH) if ROOT_ENV_PATH.exists() else ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "StudyOS"
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://studyos:studyos_dev@localhost:5432/studyos"
    database_sync_url: str = "postgresql+psycopg://studyos:studyos_dev@localhost:5432/studyos"
    db_pool_size: int = Field(default=15, ge=2, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)

    jwt_secret: str = "dev-only-change-me-in-production-32bytes-minimum"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=15, ge=1, le=1440)
    refresh_token_expire_days: int = Field(default=14, ge=1, le=90)
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    default_university_name: str = "Bennett University"
    default_university_slug: str = "bennett-university"
    allowed_email_domains: Annotated[list[str], NoDecode] = []

    embedding_provider: str = "bge"
    embedding_model_name: str = "BAAI/bge-small-en-v1.5"
    embedding_model_version: str = "v1.5"
    embedding_dimension: int = Field(default=384, ge=64, le=4096)
    embedding_normalize: bool = True
    pipeline_version: str = "1.0.0"
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    embedding_max_retries: int = Field(default=3, ge=1, le=10)
    desktop_runtime: bool = False
    model_cache_dir: str | None = None
    onnx_model_path: str | None = None
    reranker_enabled: bool = False
    reranker_model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"

    ocr_enabled: bool = True
    ocr_min_text_chars: int = Field(default=40, ge=0, le=500)
    worker_poll_interval_seconds: float = Field(default=2.0, ge=0.2, le=60.0)
    worker_stale_lock_seconds: int = Field(default=300, ge=30, le=3600)

    storage_backend: str = "postgres"
    local_storage_path: str = "./storage/documents"
    max_upload_mb: int = Field(default=50, ge=1, le=500)

    public_base_url: str = "http://localhost:8000"
    mcp_stateless_http: bool = True
    mcp_allowed_hosts: Annotated[list[str], NoDecode] = [
        "localhost:*",
        "127.0.0.1:*",
        "testserver",
    ]

    rate_limit_enabled: bool = True
    auth_rate_limit_per_min: int = Field(default=30, ge=5, le=1000)
    mcp_rate_limit_per_min: int = Field(default=180, ge=10, le=5000)

    @field_validator("cors_origins", "allowed_email_domains", "mcp_allowed_hosts", mode="before")
    @classmethod
    def _parse_csv_list(cls, value: object) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("Expected comma-separated string or list of strings")


DEFAULT_CHUNKING_CONFIG: dict[str, int] = {
    "soft_target_tokens": 340,
    "max_slide_tokens": 450,
    "hard_max_tokens": 600,
    "overlap_words": 35,
}


def get_chunking_config() -> dict[str, int]:
    """Return canonical chunking parameters recorded alongside indexed models."""
    return dict(DEFAULT_CHUNKING_CONFIG)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
