from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Form, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_client_ip, get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.schemas.common import APIMessage
from app.schemas.mcp_auth import (
    MCPTokenCreateRequest,
    MCPTokenCreateResponse,
    MCPTokenRead,
    OAuthAuthorizeDecisionRequest,
    OAuthClientRegisterRequest,
    OAuthClientRegisterResponse,
)
from app.services import mcp_auth_service

api_mcp_auth_router = APIRouter(tags=["MCP Authentication"])
oauth_wellknown_router = APIRouter(tags=["MCP OAuth 2.1"])


@api_mcp_auth_router.get("/mcp-tokens", response_model=list[MCPTokenRead])
async def list_tokens(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[MCPTokenRead]:
    return await mcp_auth_service.list_mcp_tokens(db, user_id=current_user.id)


@api_mcp_auth_router.post(
    "/mcp-tokens", response_model=MCPTokenCreateResponse, status_code=status.HTTP_201_CREATED
)
async def create_token(
    payload: MCPTokenCreateRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MCPTokenCreateResponse:
    return await mcp_auth_service.create_mcp_token(
        db, user=current_user, payload=payload, ip_address=get_client_ip(request)
    )


@api_mcp_auth_router.delete("/mcp-tokens/{token_id}", response_model=APIMessage)
async def revoke_token(
    token_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> APIMessage:
    await mcp_auth_service.revoke_mcp_token(
        db, user=current_user, token_id=token_id, ip_address=get_client_ip(request)
    )
    return APIMessage(message="MCP access token revoked")


@oauth_wellknown_router.get("/.well-known/oauth-protected-resource")
@oauth_wellknown_router.get("/.well-known/oauth-protected-resource/mcp")
async def protected_resource_metadata() -> dict[str, object]:
    base = get_settings().public_base_url.rstrip("/")
    return {
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "scopes_supported": ["mcp:read", "mcp:progress"],
        "bearer_methods_supported": ["header"],
    }


@oauth_wellknown_router.get("/.well-known/oauth-authorization-server")
async def authorization_server_metadata() -> dict[str, object]:
    base = get_settings().public_base_url.rstrip("/")
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": ["mcp:read", "mcp:progress"],
    }


@oauth_wellknown_router.post(
    "/oauth/register",
    response_model=OAuthClientRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def oauth_register(
    payload: OAuthClientRegisterRequest,
    db: AsyncSession = Depends(get_db),
) -> OAuthClientRegisterResponse:
    return await mcp_auth_service.register_oauth_client(db, payload)


@oauth_wellknown_router.post("/oauth/authorize")
async def oauth_authorize(
    payload: OAuthAuthorizeDecisionRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str | None]:
    code = await mcp_auth_service.issue_oauth_authorization_code(
        db, user=current_user, payload=payload
    )
    sep = "&" if "?" in payload.redirect_uri else "?"
    redirect_to = f"{payload.redirect_uri}{sep}code={code}"
    if payload.state:
        redirect_to += f"&state={payload.state}"
    return {"code": code, "state": payload.state, "redirect_to": redirect_to}


@oauth_wellknown_router.post("/oauth/token")
async def oauth_token(
    grant_type: str = Form(...),
    code: str = Form(...),
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    code_verifier: str = Form(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    if grant_type != "authorization_code":
        return {"error": "unsupported_grant_type"}
    return await mcp_auth_service.exchange_oauth_code(
        db,
        code=code,
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
    )
