"""Multi-tenant onboarding and tenant self-inspection routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from omni_care_notify.api.deps import (
    enforce_rate_limit,
    get_current_tenant,
    get_secret_box,
    require_admin_bootstrap_key,
)
from omni_care_notify.core.security import SecretBox, generate_api_key, hash_api_key
from omni_care_notify.db.base import get_db
from omni_care_notify.db.models import Tenant
from omni_care_notify.schemas.tenant import TenantCreate, TenantCreatedResponse, TenantPublic

router = APIRouter(prefix="/v1/tenants", tags=["tenants"])


def _to_public(tenant: Tenant) -> TenantPublic:
    return TenantPublic(
        id=tenant.id,
        slug=tenant.slug,
        name=tenant.name,
        industry=tenant.industry,
        whatsapp_phone_number_id=tenant.whatsapp_phone_number_id,
        whatsapp_verify_token=tenant.whatsapp_verify_token,
        timezone=tenant.timezone,
        quiet_hours_start=tenant.quiet_hours_start,
        quiet_hours_end=tenant.quiet_hours_end,
        active=tenant.active,
        has_whatsapp_credentials=bool(
            tenant.whatsapp_phone_number_id and tenant.whatsapp_access_token_encrypted
        ),
        created_at=tenant.created_at,
    )


@router.post(
    "",
    response_model=TenantCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(enforce_rate_limit("admin")),
        Depends(require_admin_bootstrap_key),
    ],
)
def create_tenant(
    payload: TenantCreate,
    db: Annotated[Session, Depends(get_db)],
    secret_box: Annotated[SecretBox, Depends(get_secret_box)],
) -> TenantCreatedResponse:
    """Onboard an isolated clinic, municipality, or home-care tenant."""
    existing = db.scalar(select(Tenant).where(Tenant.slug == payload.slug))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Tenant slug '{payload.slug}' already exists.",
        )

    raw_api_key = generate_api_key()
    tenant = Tenant(
        slug=payload.slug,
        name=payload.name,
        industry=payload.industry,
        api_key_hash=hash_api_key(raw_api_key),
        whatsapp_phone_number_id=payload.whatsapp_phone_number_id,
        whatsapp_access_token_encrypted=secret_box.encrypt_optional(
            payload.whatsapp_access_token
        ),
        whatsapp_verify_token=payload.whatsapp_verify_token,
        whatsapp_app_secret_encrypted=secret_box.encrypt_optional(payload.whatsapp_app_secret),
        timezone=payload.timezone,
        quiet_hours_start=payload.quiet_hours_start,
        quiet_hours_end=payload.quiet_hours_end,
        active=True,
    )
    db.add(tenant)
    db.commit()
    db.refresh(tenant)
    return TenantCreatedResponse(tenant=_to_public(tenant), api_key=raw_api_key)


@router.get(
    "/me",
    response_model=TenantPublic,
    dependencies=[Depends(enforce_rate_limit("api"))],
)
def get_my_tenant(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
) -> TenantPublic:
    """Return metadata for the currently authenticated tenant."""
    return _to_public(tenant)
