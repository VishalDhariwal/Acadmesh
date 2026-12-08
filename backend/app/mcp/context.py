from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import CurrentUser
from app.core.database import AsyncSessionLocal
from app.services.mcp_auth_service import verify_mcp_bearer_token

_session_factory_override: async_sessionmaker[AsyncSession] | None = None


def set_mcp_session_factory(factory: async_sessionmaker[AsyncSession] | None) -> None:
    """Allow integration tests to route MCP tool DB calls to the isolated test DB pool."""
    global _session_factory_override
    _session_factory_override = factory


@asynccontextmanager
async def get_mcp_db_session() -> AsyncIterator[AsyncSession]:
    """Yield an async DB session for an MCP tool invocation."""
    factory = _session_factory_override or AsyncSessionLocal
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


class StudyOSTokenVerifier(TokenVerifier):
    """Verify StudyOS PATs and OAuth 2.1 tokens against PostgreSQL."""

    async def verify_token(self, token: str) -> AccessToken | None:
        async with get_mcp_db_session() as db:
            resolved = await verify_mcp_bearer_token(db, token)
            if resolved is None:
                return None
            user, scopes, client_id = resolved
            return AccessToken(
                token=token,
                client_id=client_id,
                scopes=scopes,
                subject=str(user.id),
                claims={
                    "user_id": str(user.id),
                    "university_id": str(user.university_id),
                    "email": user.email,
                    "full_name": user.full_name,
                    "roles": sorted(user.roles),
                },
            )


def get_current_mcp_user(required_scope: str | None = "mcp:read") -> CurrentUser:
    """Extract authenticated CurrentUser from the active MCP bearer auth context."""
    access = get_access_token()
    if access is None or not access.claims:
        raise PermissionError("Missing MCP authentication context")
    if required_scope and required_scope not in access.scopes:
        raise PermissionError(f"Token missing required scope '{required_scope}'")
    claims = access.claims
    return CurrentUser(
        id=UUID(str(claims["user_id"])),
        university_id=UUID(str(claims["university_id"])),
        email=str(claims["email"]),
        full_name=str(claims["full_name"]),
        roles=frozenset(str(r) for r in claims.get("roles", [])),
        is_active=True,
    )
