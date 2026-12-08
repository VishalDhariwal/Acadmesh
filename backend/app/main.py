from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.mcp_auth import oauth_wellknown_router
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.logging import configure_logging
from app.core.rate_limit import get_rate_limiter
from app.mcp.server import create_mcp_asgi_app, create_mcp_server
from app.services.auth_service import ensure_default_university

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()
    mcp_server = create_mcp_server()
    mcp_asgi_app = create_mcp_asgi_app(mcp_server)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        configure_logging(settings.log_level)
        try:
            async with AsyncSessionLocal() as db:
                await ensure_default_university(db)
        except Exception as exc:
            logger.warning("Default university bootstrap skipped on startup: %s", exc)
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(
        title="StudyOS API",
        version="0.1.0",
        description="Academic Knowledge Infrastructure Backend & Remote MCP Server",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_and_rate_limit_middleware(request: Request, call_next):
        req_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        t0 = time.perf_counter()

        live_settings = get_settings()
        if live_settings.rate_limit_enabled:
            path = request.url.path
            client_host = request.client.host if request.client else "unknown"
            limiter = get_rate_limiter()
            if path in {"/api/v1/auth/login", "/api/v1/auth/register"}:
                ok, retry = limiter.allow(
                    f"auth:{client_host}", limit_per_minute=live_settings.auth_rate_limit_per_min
                )
                if not ok:
                    return JSONResponse(
                        status_code=429,
                        headers={"Retry-After": str(retry), "X-Request-ID": req_id},
                        content={
                            "error": {
                                "code": "RATE_LIMIT_EXCEEDED",
                                "message": "Too many authentication requests; please retry shortly",
                            }
                        },
                    )
            elif path == "/mcp":
                auth_hdr = request.headers.get("authorization", "")[:32]
                key = f"mcp:{auth_hdr or client_host}"
                ok, retry = limiter.allow(
                    key, limit_per_minute=live_settings.mcp_rate_limit_per_min
                )
                if not ok:
                    return JSONResponse(
                        status_code=429,
                        headers={"Retry-After": str(retry), "X-Request-ID": req_id},
                        content={
                            "error": {
                                "code": "RATE_LIMIT_EXCEEDED",
                                "message": "MCP request rate limit exceeded",
                            }
                        },
                    )

        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Process-Time-Ms"] = f"{(time.perf_counter() - t0) * 1000:.2f}"
        return response

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            payload = {"error": exc.detail}
        else:
            payload = {
                "error": {
                    "code": "HTTP_ERROR",
                    "message": str(exc.detail),
                    "details": None,
                }
            }
        return JSONResponse(status_code=exc.status_code, content=payload)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed",
                    "details": exc.errors(),
                }
            },
        )

    app.include_router(api_router)
    app.include_router(oauth_wellknown_router)
    app.mount("/", mcp_asgi_app)
    return app


app = create_app()
