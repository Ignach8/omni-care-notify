"""FastAPI application factory, lifespan management, and Uvicorn entrypoint."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from omni_care_notify import __version__
from omni_care_notify.api.routes import (
    appointments,
    escalations,
    excel,
    health,
    messages,
    tenants,
    webhooks,
)
from omni_care_notify.config import Settings, get_settings
from omni_care_notify.core.rate_limit import SlidingWindowRateLimiter
from omni_care_notify.db.base import (
    Base,
    configure_database,
    ensure_sqlite_dev_columns,
    get_engine,
    get_session_factory,
)
from omni_care_notify.scheduler.jobs import create_async_scheduler
from omni_care_notify.web import router as web_router

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    init_db: bool = True,
    start_scheduler: bool | None = None,
) -> FastAPI:
    """Create and wire a configured FastAPI application instance."""
    active_settings = settings or get_settings()
    should_start_scheduler = (
        active_settings.enable_in_app_scheduler
        if start_scheduler is None
        else start_scheduler
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        logging.basicConfig(
            level=getattr(logging, active_settings.log_level.upper(), logging.INFO),
            format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        )
        configure_database(active_settings.database_url)
        if init_db:
            engine = get_engine()
            Base.metadata.create_all(bind=engine)
            ensure_sqlite_dev_columns(engine)

        scheduler = None
        if should_start_scheduler:
            scheduler = create_async_scheduler(
                session_factory=get_session_factory(),
                settings=active_settings,
            )
            scheduler.start()
            app.state.scheduler = scheduler
            logger.info("In-app APScheduler started.")

        try:
            yield
        finally:
            if scheduler is not None:
                scheduler.shutdown(wait=False)
                logger.info("In-app APScheduler stopped.")

    app = FastAPI(
        title="omni-care-notify",
        description=(
            "Multi-tenant clinical appointment notification, two-way Meta WhatsApp Cloud API "
            "confirmation, and home-visit ETA dispatch platform."
        ),
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.rate_limiter = SlidingWindowRateLimiter(
        max_requests=active_settings.rate_limit_requests_per_minute
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if active_settings.environment != "production" else [],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["X-API-Key", "X-Admin-Key", "X-Clinician-Token", "Content-Type"],
    )

    app.include_router(health.router)
    app.include_router(tenants.router)
    app.include_router(appointments.router)
    app.include_router(escalations.router)
    app.include_router(excel.router)
    app.include_router(messages.router)
    app.include_router(webhooks.router)
    app.include_router(web_router.router)

    return app


app = create_app()


def run() -> None:
    """CLI entrypoint for `omni-care-api`."""
    uvicorn.run(
        "omni_care_notify.main:app",
        host="0.0.0.0",
        port=8000,
        reload=False,
    )


if __name__ == "__main__":
    run()
