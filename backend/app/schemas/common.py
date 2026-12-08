from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel


def slugify(value: str) -> str:
    """Create a clean URL-safe slug from an arbitrary title."""
    cleaned = re.sub(r"[^a-zA-Z0-9\s-]", "", value.strip().lower())
    collapsed = re.sub(r"[\s_-]+", "-", cleaned).strip("-")
    return collapsed or "item"


class APIMessage(BaseModel):
    message: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail
