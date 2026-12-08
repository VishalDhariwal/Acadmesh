from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.users import User

_bearer_scheme = HTTPBearer(auto_error=False)

VALID_ROLES = {"super_admin", "admin", "contributor", "student"}
ADMIN_ROLES = {"super_admin", "admin"}
CONTRIBUTOR_OR_ADMIN_ROLES = {"super_admin", "admin", "contributor"}


@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    university_id: UUID
    email: str
    full_name: str
    roles: frozenset[str]
    is_active: bool

    def has_any_role(self, *roles: str) -> bool:
        return bool(self.roles.intersection(roles))

    @property
    def is_admin(self) -> bool:
        return self.has_any_role(*ADMIN_ROLES)


def _auth_error(detail: str, status_code: int = status.HTTP_401_UNAUTHORIZED) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": "UNAUTHORIZED" if status_code == 401 else "FORBIDDEN", "message": detail},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    """Validate Bearer JWT and return the active user with loaded roles."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _auth_error("Missing or invalid bearer authorization header")

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = UUID(str(payload["sub"]))
    except Exception as exc:
        raise _auth_error("Invalid or expired access token") from exc

    stmt = select(User).options(selectinload(User.roles)).where(User.id == user_id)
    user = await db.scalar(stmt)
    if user is None:
        raise _auth_error("User account not found")
    if not user.is_active:
        raise _auth_error("User account is suspended", status_code=status.HTTP_403_FORBIDDEN)

    roles = frozenset(r.role for r in user.roles)
    return CurrentUser(
        id=user.id,
        university_id=user.university_id,
        email=user.email,
        full_name=user.full_name,
        roles=roles,
        is_active=user.is_active,
    )


def require_roles(*allowed_roles: str):
    """Dependency enforcing that the authenticated user has at least one allowed role."""

    async def _dependency(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not current_user.has_any_role(*allowed_roles):
            raise _auth_error(
                f"Requires one of roles: {', '.join(sorted(allowed_roles))}",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        return current_user

    return _dependency


def get_client_ip(request: Request) -> str | None:
    """Extract client IP respecting X-Forwarded-For when behind reverse proxy."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return None


def build_error_payload(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"code": code, "message": message, "details": details}
