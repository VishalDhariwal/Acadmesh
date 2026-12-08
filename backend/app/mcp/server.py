from __future__ import annotations

from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette

from app.core.config import get_settings
from app.mcp.context import StudyOSTokenVerifier
from app.mcp.tools import register_studyos_tools


def create_mcp_server() -> MCPServer:
    """Create and configure the StudyOS MCPServer with all tools and auth verifier."""
    settings = get_settings()
    base_url = settings.public_base_url.rstrip("/")
    server = MCPServer(
        name="StudyOS",
        title="StudyOS — Academic Knowledge Layer",
        description=(
            "University academic knowledge infrastructure providing verified course outlines, "
            "professor notes, PPT slides, formulas, solved examples, and PYQs with citations."
        ),
        version="0.1.0",
        token_verifier=StudyOSTokenVerifier(),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(base_url),
            resource_server_url=AnyHttpUrl(f"{base_url}/mcp"),
            required_scopes=["mcp:read"],
            validate_token_resource=False,
        ),
    )
    register_studyos_tools(server)
    return server


def create_mcp_asgi_app(mcp_server: MCPServer) -> Starlette:
    """Build the Streamable HTTP ASGI Starlette app for mounting on /mcp."""
    settings = get_settings()
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=bool(settings.mcp_allowed_hosts),
        allowed_hosts=list(settings.mcp_allowed_hosts),
    )
    return mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=settings.mcp_stateless_http,
        transport_security=security,
    )
