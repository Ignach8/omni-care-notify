"""FastAPI dependency injection: tenant auth, admin auth, services, and rate limiting."""

from __future__ import annotations

import hmac
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from omni_care_notify.channels.factory import ChannelFactory
from omni_care_notify.config import Settings, get_settings
from omni_care_notify.core.rate_limit import SlidingWindowRateLimiter
from omni_care_notify.core.security import SecretBox, hash_api_key, verify_clinician_token
from omni_care_notify.db.base import get_db
from omni_care_notify.db.models import Appointment, Tenant
from omni_care_notify.services.appointments import AppointmentService
from omni_care_notify.services.eta import ETAService
from omni_care_notify.services.excel_bridge import ExcelBridgeService
from omni_care_notify.services.inbound_parser import InboundParser
from omni_care_notify.services.messaging import MessagingService
from omni_care_notify.services.webhook_processor import WebhookProcessor


def get_app_settings(request: Request) -> Settings:
    """Resolve active Settings from app state (supports clean test overrides)."""
    settings = getattr(request.app.state, "settings", None)
    if isinstance(settings, Settings):
        return settings
    return get_settings()


def get_rate_limiter(request: Request) -> SlidingWindowRateLimiter:
    limiter = getattr(request.app.state, "rate_limiter", None)
    if isinstance(limiter, SlidingWindowRateLimiter):
        return limiter
    settings = get_app_settings(request)
    new_limiter = SlidingWindowRateLimiter(max_requests=settings.rate_limit_requests_per_minute)
    request.app.state.rate_limiter = new_limiter
    return new_limiter


def enforce_rate_limit(bucket: str) -> Callable[..., None]:
    """Build a FastAPI dependency applying sliding-window rate limiting to a route bucket."""

    def _dependency(
        request: Request,
        limiter: Annotated[SlidingWindowRateLimiter, Depends(get_rate_limiter)],
    ) -> None:
        client_host = request.client.host if request.client else "unknown"
        allowed, _remaining, retry_after = limiter.check(f"{bucket}:{client_host}")
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please retry shortly.",
                headers={"Retry-After": str(max(1, int(retry_after)))},
            )

    return _dependency


def get_secret_box(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SecretBox:
    return SecretBox(settings.fernet_encryption_key)


def get_messaging_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    secret_box: Annotated[SecretBox, Depends(get_secret_box)],
) -> MessagingService:
    factory = ChannelFactory(settings=settings, secret_box=secret_box)
    return MessagingService(settings=settings, channel_factory=factory)


def get_eta_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ETAService:
    return ETAService(
        osrm_base_url=settings.osrm_base_url,
        timeout_seconds=settings.osrm_timeout_seconds,
        offline_fallback_only=settings.eta_offline_fallback_only,
    )


def get_appointment_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    messaging_service: Annotated[MessagingService, Depends(get_messaging_service)],
    eta_service: Annotated[ETAService, Depends(get_eta_service)],
) -> AppointmentService:
    return AppointmentService(
        settings=settings,
        messaging_service=messaging_service,
        eta_service=eta_service,
    )


def get_excel_bridge_service(
    appointment_service: Annotated[AppointmentService, Depends(get_appointment_service)],
) -> ExcelBridgeService:
    return ExcelBridgeService(appointment_service=appointment_service)


def get_webhook_processor(
    settings: Annotated[Settings, Depends(get_app_settings)],
    messaging_service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> WebhookProcessor:
    parser = InboundParser(settings=settings)
    return WebhookProcessor(inbound_parser=parser, messaging_service=messaging_service)


def get_current_tenant(
    db: Annotated[Session, Depends(get_db)],
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> Tenant:
    """Authenticate an active tenant strictly via `X-API-Key` header."""
    if not x_api_key or not x_api_key.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-API-Key header.",
        )

    key_hash = hash_api_key(x_api_key.strip())
    tenant = db.scalar(
        select(Tenant).where(
            Tenant.api_key_hash == key_hash,
            Tenant.active.is_(True),
        )
    )
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive tenant API key.",
        )
    return tenant


def require_admin_bootstrap_key(
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_admin_key: Annotated[str | None, Header(alias="X-Admin-Key")] = None,
) -> None:
    """Protect platform-level tenant onboarding endpoints with constant-time admin key check."""
    if not x_admin_key or not hmac.compare_digest(
        x_admin_key.strip(), settings.admin_bootstrap_key
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing X-Admin-Key header.",
        )


def resolve_authorized_appointment_for_dispatch(
    appointment_id: str,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    x_clinician_token: Annotated[str | None, Header(alias="X-Clinician-Token")] = None,
) -> tuple[Tenant, Appointment]:
    """Authorize en-route dispatch via Tenant X-API-Key OR appointment-scoped clinician token."""
    if x_api_key and x_api_key.strip():
        tenant = get_current_tenant(db=db, x_api_key=x_api_key)
        appointment = db.scalar(
            select(Appointment)
            .options(joinedload(Appointment.contact))
            .where(
                Appointment.tenant_id == tenant.id,
                Appointment.id == appointment_id,
            )
        )
        if appointment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Appointment not found.",
            )
        return tenant, appointment

    if x_clinician_token and x_clinician_token.strip():
        appointment = db.scalar(
            select(Appointment)
            .options(joinedload(Appointment.contact), joinedload(Appointment.tenant))
            .where(Appointment.id == appointment_id)
        )
        if (
            appointment is None
            or appointment.tenant is None
            or not appointment.tenant.active
            or not verify_clinician_token(
                token=x_clinician_token,
                tenant_id=appointment.tenant_id,
                appointment_id=appointment.id,
                secret=settings.clinician_token_secret,
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired clinician dispatch token.",
            )
        return appointment.tenant, appointment

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Provide X-API-Key or appointment-scoped X-Clinician-Token.",
    )
