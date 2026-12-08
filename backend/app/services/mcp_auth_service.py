from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser
from app.core.config import get_settings
from app.core.security import generate_opaque_token, hash_token
from app.models.users import MCPAccessToken, OAuthAuthorizationCode, OAuthClient, User
from app.schemas.mcp_auth import (
    MCPTokenCreateRequest,
    MCPTokenCreateResponse,
    MCPTokenRead,
    OAuthAuthorizeDecisionRequest,
    OAuthClientRegisterRequest,
    OAuthClientRegisterResponse,
)
from app.services.audit_service import record_audit_log

VALID_MCP_SCOPES = {"mcp:read", "mcp:progress"}


async def list_mcp_tokens(db: AsyncSession, *, user_id: UUID) -> list[MCPTokenRead]:
    rows = await db.scalars(
        select(MCPAccessToken)
        .where(MCPAccessToken.user_id == user_id)
        .order_by(MCPAccessToken.created_at.desc())
    )
    return [MCPTokenRead.model_validate(r, from_attributes=True) for r in rows]


async def create_mcp_token(
    db: AsyncSession,
    *,
    user: CurrentUser,
    payload: MCPTokenCreateRequest,
    ip_address: str | None = None,
) -> MCPTokenCreateResponse:
    invalid_scopes = set(payload.scopes) - VALID_MCP_SCOPES
    if invalid_scopes or not payload.scopes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_SCOPES",
                "message": f"Allowed MCP scopes: {sorted(VALID_MCP_SCOPES)}",
            },
        )

    raw_token = generate_opaque_token(prefix="stu_live_")
    prefix = raw_token[:15]
    expires_at = (
        datetime.now(UTC) + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days is not None
        else None
    )

    row = MCPAccessToken(
        user_id=user.id,
        name=payload.name.strip(),
        token_prefix=prefix,
        token_hash=hash_token(raw_token),
        scopes=sorted(set(payload.scopes)),
        expires_at=expires_at,
    )
    db.add(row)
    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="mcp_token.created",
        resource_type="mcp_access_token",
        resource_id=prefix,
        metadata={"name": row.name, "scopes": row.scopes},
        ip_address=ip_address,
    )
    await db.commit()
    await db.refresh(row)
    return MCPTokenCreateResponse(
        token=MCPTokenRead.model_validate(row, from_attributes=True),
        raw_token=raw_token,
    )


async def revoke_mcp_token(
    db: AsyncSession,
    *,
    user: CurrentUser,
    token_id: UUID,
    ip_address: str | None = None,
) -> None:
    row = await db.scalar(
        select(MCPAccessToken).where(
            MCPAccessToken.id == token_id, MCPAccessToken.user_id == user.id
        )
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": "MCP access token not found"},
        )
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        await record_audit_log(
            db,
            actor_user_id=user.id,
            action="mcp_token.revoked",
            resource_type="mcp_access_token",
            resource_id=str(row.id),
            ip_address=ip_address,
        )
        await db.commit()


async def register_oauth_client(
    db: AsyncSession, payload: OAuthClientRegisterRequest
) -> OAuthClientRegisterResponse:
    client_id = f"stu_cli_{secrets.token_urlsafe(16)}"
    row = OAuthClient(
        client_id=client_id,
        client_name=payload.client_name,
        redirect_uris=payload.redirect_uris,
        grant_types=payload.grant_types,
        is_public=True,
    )
    db.add(row)
    await db.commit()
    return OAuthClientRegisterResponse(
        client_id=row.client_id,
        client_name=row.client_name,
        redirect_uris=row.redirect_uris,
        grant_types=row.grant_types,
    )


async def issue_oauth_authorization_code(
    db: AsyncSession, *, user: CurrentUser, payload: OAuthAuthorizeDecisionRequest
) -> str:
    client = await db.get(OAuthClient, payload.client_id)
    if client is None or payload.redirect_uri not in client.redirect_uris:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_CLIENT", "message": "Unknown client_id or redirect_uri"},
        )
    if payload.code_challenge_method != "S256":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_REQUEST", "message": "PKCE method S256 is required"},
        )

    scopes = [s for s in payload.scope.split() if s in VALID_MCP_SCOPES] or ["mcp:read"]
    raw_code = generate_opaque_token(prefix="stucode_")
    db.add(
        OAuthAuthorizationCode(
            code_hash=hash_token(raw_code),
            client_id=client.client_id,
            user_id=user.id,
            redirect_uri=payload.redirect_uri,
            code_challenge=payload.code_challenge,
            code_challenge_method="S256",
            scopes=scopes,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    await db.commit()
    return raw_code


def _pkce_s256_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def exchange_oauth_code(
    db: AsyncSession,
    *,
    code: str,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
) -> dict[str, object]:
    now = datetime.now(UTC)
    code_row = await db.scalar(
        select(OAuthAuthorizationCode).where(OAuthAuthorizationCode.code_hash == hash_token(code))
    )
    if (
        code_row is None
        or code_row.consumed_at is not None
        or code_row.expires_at <= now
        or code_row.client_id != client_id
        or code_row.redirect_uri != redirect_uri
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_GRANT", "message": "Invalid or expired authorization code"},
        )

    if _pkce_s256_challenge(code_verifier) != code_row.code_challenge:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_GRANT", "message": "PKCE verification failed"},
        )

    code_row.consumed_at = now
    user = await db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == code_row.user_id)
    )
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_GRANT", "message": "User account unavailable"},
        )

    settings = get_settings()
    ttl_seconds = 3600
    exp = now + timedelta(seconds=ttl_seconds)
    jwt_payload = {
        "sub": str(user.id),
        "uni": str(user.university_id),
        "roles": sorted(r.role for r in user.roles),
        "scopes": code_row.scopes,
        "client_id": client_id,
        "type": "mcp_oauth",
        "aud": f"{settings.public_base_url.rstrip('/')}/mcp",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(jwt_payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    await db.commit()
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": ttl_seconds,
        "scope": " ".join(code_row.scopes),
    }


async def verify_mcp_bearer_token(
    db: AsyncSession, raw_token: str
) -> tuple[CurrentUser, list[str], str] | None:
    """Resolve StudyOS PAT (stu_live_*) or OAuth JWT to (CurrentUser, scopes, client_id)."""
    if not raw_token:
        return None

    now = datetime.now(UTC)
    if raw_token.startswith("stu_live_"):
        token_row = await db.scalar(
            select(MCPAccessToken).where(MCPAccessToken.token_hash == hash_token(raw_token))
        )
        if token_row is None or token_row.revoked_at is not None:
            return None
        if token_row.expires_at is not None and token_row.expires_at <= now:
            return None

        user = await db.scalar(
            select(User).options(selectinload(User.roles)).where(User.id == token_row.user_id)
        )
        if user is None or not user.is_active:
            return None

        await db.execute(
            update(MCPAccessToken).where(MCPAccessToken.id == token_row.id).values(last_used_at=now)
        )
        await db.commit()
        cu = CurrentUser(
            id=user.id,
            university_id=user.university_id,
            email=user.email,
            full_name=user.full_name,
            roles=frozenset(r.role for r in user.roles),
            is_active=user.is_active,
        )
        return cu, list(token_row.scopes), f"pat:{token_row.token_prefix}"

    # Fallback: OAuth 2.1 JWT access token
    settings = get_settings()
    try:
        payload = jwt.decode(
            raw_token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"verify_aud": False, "require": ["sub", "exp", "type"]},
        )
    except Exception:
        return None

    if payload.get("type") not in {"mcp_oauth", "access"}:
        return None

    try:
        user_id = UUID(str(payload["sub"]))
    except ValueError:
        return None

    user = await db.scalar(select(User).options(selectinload(User.roles)).where(User.id == user_id))
    if user is None or not user.is_active:
        return None

    cu = CurrentUser(
        id=user.id,
        university_id=user.university_id,
        email=user.email,
        full_name=user.full_name,
        roles=frozenset(r.role for r in user.roles),
        is_active=user.is_active,
    )
    scopes = list(payload.get("scopes") or ["mcp:read", "mcp:progress"])
    client_id = str(payload.get("client_id") or "oauth")
    return cu, scopes, client_id
