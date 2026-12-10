from fastapi import APIRouter

from app.api.v1 import (
    admin,
    auth,
    catalog,
    courses,
    documents,
    health,
    library,
    mcp_auth,
    packages,
    progress,
    retrieval,
    topics,
    university,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(catalog.router)
api_router.include_router(university.router)
api_router.include_router(courses.router)
api_router.include_router(topics.router)
api_router.include_router(documents.router)
api_router.include_router(library.router)
api_router.include_router(packages.router)
api_router.include_router(progress.router)
api_router.include_router(retrieval.router)
api_router.include_router(mcp_auth.api_mcp_auth_router)
api_router.include_router(admin.router)
