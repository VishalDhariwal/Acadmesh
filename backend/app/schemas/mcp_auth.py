from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class MCPTokenCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    scopes: list[str] = Field(default=["mcp:read", "mcp:progress"])
    expires_in_days: int | None = Field(default=90, ge=1, le=365)


class MCPTokenRead(BaseModel):
    id: UUID
    name: str
    token_prefix: str
    scopes: list[str]
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class MCPTokenCreateResponse(BaseModel):
    token: MCPTokenRead
    raw_token: str


class OAuthClientRegisterRequest(BaseModel):
    client_name: str | None = Field(default="MCP Client", max_length=255)
    redirect_uris: list[str] = Field(min_length=1)
    grant_types: list[str] = Field(default=["authorization_code"])


class OAuthClientRegisterResponse(BaseModel):
    client_id: str
    client_name: str | None
    redirect_uris: list[str]
    grant_types: list[str]
    token_endpoint_auth_method: str = "none"


class OAuthAuthorizeDecisionRequest(BaseModel):
    client_id: str
    redirect_uri: str
    code_challenge: str = Field(min_length=43, max_length=256)
    code_challenge_method: str = "S256"
    scope: str = "mcp:read mcp:progress"
    state: str | None = None
