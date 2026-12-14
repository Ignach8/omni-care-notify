"""Health and readiness probe endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from omni_care_notify import __version__
from omni_care_notify.api.deps import get_app_settings
from omni_care_notify.config import Settings
from omni_care_notify.db.base import get_db

router = APIRouter(tags=["health"])


@router.get("/health")
def health(settings: Annotated[Settings, Depends(get_app_settings)]) -> dict[str, str]:
    """Liveness probe."""
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": __version__,
        "channel_mode": settings.channel_mode,
    }


@router.get("/ready")
def ready(db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    """Readiness probe verifying active database connectivity."""
    db.execute(text("SELECT 1"))
    return {"status": "ready"}
