from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_client_ip, require_roles
from app.core.config import get_settings
from app.core.database import get_db
from app.models.documents import EmbeddingModel
from app.models.learning import AuditLog
from app.models.users import User
from app.schemas.academic import DashboardSummaryRead
from app.schemas.auth import (
    StudentSummaryRead,
    UpdateUserRolesRequest,
    UpdateUserStatusRequest,
    UserRead,
)
from app.schemas.common import APIMessage
from app.services import academic_service, auth_service
from app.services.audit_service import record_audit_log

router = APIRouter(tags=["Dashboard & Admin"])


class SystemSettingsRead(BaseModel):
    app_name: str
    app_env: str
    storage_backend: str
    max_upload_mb: int
    embedding_provider: str
    embedding_model_name: str
    embedding_model_version: str
    embedding_dimension: int
    embedding_normalize: bool
    pipeline_version: str
    reranker_enabled: bool
    reranker_model_name: str
    active_db_embedding_models: list[dict[str, Any]]


class AuditLogRead(BaseModel):
    id: UUID
    actor_user_id: UUID | None
    action: str
    resource_type: str
    resource_id: str
    metadata_json: dict[str, Any]
    created_at: datetime


@router.get("/dashboard/summary", response_model=DashboardSummaryRead)
async def dashboard_summary(
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin", "contributor")),
    db: AsyncSession = Depends(get_db),
) -> DashboardSummaryRead:
    return await academic_service.get_dashboard_summary(
        db, university_id=current_user.university_id
    )


@router.get("/admin/students", response_model=list[StudentSummaryRead])
async def list_students(
    search: str | None = Query(default=None),
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> list[StudentSummaryRead]:
    return await auth_service.list_university_users(
        db, university_id=current_user.university_id, search=search
    )


@router.patch("/admin/users/{user_id}/roles", response_model=UserRead)
async def update_roles(
    user_id: UUID,
    payload: UpdateUserRolesRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    return await auth_service.update_user_roles(
        db,
        actor_user_id=current_user.id,
        actor_roles=current_user.roles,
        target_user_id=user_id,
        new_roles=payload.roles,
        ip_address=get_client_ip(request),
    )


@router.patch("/admin/users/{user_id}/status", response_model=APIMessage)
async def update_user_status(
    user_id: UUID,
    payload: UpdateUserStatusRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    if user_id == current_user.id and not payload.is_active:
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_ACTION", "message": "Cannot suspend your own account"},
        )
    target = await db.get(User, user_id)
    if target is None or target.university_id != current_user.university_id:
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": "User not found"}
        )
    target.is_active = payload.is_active
    await record_audit_log(
        db,
        actor_user_id=current_user.id,
        action="user.status_updated",
        resource_type="user",
        resource_id=str(target.id),
        metadata={"is_active": payload.is_active},
        ip_address=get_client_ip(request),
    )
    await db.commit()
    return APIMessage(message="User status updated")


@router.get("/admin/settings", response_model=SystemSettingsRead)
async def get_system_settings(
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> SystemSettingsRead:
    settings = get_settings()
    models = list(
        await db.scalars(select(EmbeddingModel).order_by(EmbeddingModel.created_at.asc()))
    )
    return SystemSettingsRead(
        app_name=settings.app_name,
        app_env=settings.app_env,
        storage_backend=settings.storage_backend,
        max_upload_mb=settings.max_upload_mb,
        embedding_provider=settings.embedding_provider,
        embedding_model_name=settings.embedding_model_name,
        embedding_model_version=settings.embedding_model_version,
        embedding_dimension=settings.embedding_dimension,
        embedding_normalize=settings.embedding_normalize,
        pipeline_version=settings.pipeline_version,
        reranker_enabled=settings.reranker_enabled,
        reranker_model_name=settings.reranker_model_name,
        active_db_embedding_models=[
            {
                "id": str(m.id),
                "provider": m.provider,
                "model_name": m.model_name,
                "version": m.version,
                "dimension": m.dimension,
                "normalize_embeddings": m.normalize_embeddings,
                "chunking_config_json": m.chunking_config_json,
                "pipeline_version": m.pipeline_version,
                "is_active": m.is_active,
            }
            for m in models
        ],
    )


@router.get("/admin/audit-logs", response_model=list[AuditLogRead])
async def get_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    _: CurrentUser = Depends(require_roles("super_admin", "admin")),
    db: AsyncSession = Depends(get_db),
) -> list[AuditLogRead]:
    rows = await db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit))
    return [AuditLogRead.model_validate(r, from_attributes=True) for r in rows]
