"""Meta WhatsApp Cloud API two-way webhooks (GET challenge + POST HMAC-SHA256)."""

from __future__ import annotations

import hmac
import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from omni_care_notify.api.deps import (
    enforce_rate_limit,
    get_app_settings,
    get_current_tenant,
    get_secret_box,
    get_webhook_processor,
)
from omni_care_notify.config import Settings
from omni_care_notify.core.phone import to_meta_whatsapp_number
from omni_care_notify.core.security import SecretBox, verify_meta_signature
from omni_care_notify.db.base import get_db
from omni_care_notify.db.models import Tenant
from omni_care_notify.schemas.inbound import SimulateInboundRequest, SimulateInboundResponse
from omni_care_notify.services.webhook_processor import WebhookProcessor

router = APIRouter(tags=["webhooks"])


@router.get(
    "/webhooks/whatsapp/{tenant_slug}",
    response_class=PlainTextResponse,
    dependencies=[Depends(enforce_rate_limit("webhook"))],
)
def verify_whatsapp_webhook(
    tenant_slug: str,
    db: Annotated[Session, Depends(get_db)],
    hub_mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    hub_verify_token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    hub_challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
) -> PlainTextResponse:
    """Handle Meta's webhook verification handshake for a specific tenant."""
    tenant = db.scalar(
        select(Tenant).where(Tenant.slug == tenant_slug, Tenant.active.is_(True))
    )
    if tenant is None or not tenant.whatsapp_verify_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Webhook verification failed.",
        )

    if (
        hub_mode != "subscribe"
        or not hub_verify_token
        or not hub_challenge
        or not hmac.compare_digest(hub_verify_token, tenant.whatsapp_verify_token)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Webhook verification failed.",
        )

    return PlainTextResponse(content=hub_challenge, status_code=status.HTTP_200_OK)


@router.post(
    "/webhooks/whatsapp/{tenant_slug}",
    dependencies=[Depends(enforce_rate_limit("webhook"))],
)
async def receive_whatsapp_webhook(
    tenant_slug: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    secret_box: Annotated[SecretBox, Depends(get_secret_box)],
    processor: Annotated[WebhookProcessor, Depends(get_webhook_processor)],
    x_hub_signature_256: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
) -> dict[str, Any]:
    """Receive and strictly verify Meta WhatsApp Cloud API inbound events."""
    tenant = db.scalar(
        select(Tenant).where(Tenant.slug == tenant_slug, Tenant.active.is_(True))
    )
    if tenant is None or not tenant.whatsapp_app_secret_encrypted:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Webhook signature verification failed.",
        )

    raw_body = await request.body()
    app_secret = secret_box.decrypt(tenant.whatsapp_app_secret_encrypted)
    if not verify_meta_signature(
        app_secret=app_secret,
        raw_body=raw_body,
        signature_header=x_hub_signature_256,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid X-Hub-Signature-256 signature.",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed JSON webhook payload.",
        ) from exc

    summary = await processor.process_meta_payload(db, tenant=tenant, payload=payload)
    return {
        "status": "received",
        "processed_messages": summary.processed_messages,
        "skipped_duplicates": summary.skipped_duplicates,
        "status_updates": summary.status_updates,
        "outcomes": summary.outcomes,
    }


@router.post(
    "/v1/demo/simulate-inbound",
    response_model=SimulateInboundResponse,
    dependencies=[Depends(enforce_rate_limit("api"))],
)
async def simulate_inbound_whatsapp_reply(
    payload: SimulateInboundRequest,
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    processor: Annotated[WebhookProcessor, Depends(get_webhook_processor)],
) -> SimulateInboundResponse:
    """Simulate an incoming WhatsApp patient reply for zero-cost client demos."""
    if not settings.allow_webhook_simulation:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inbound webhook simulation is disabled in this environment.",
        )
    if not payload.text and not payload.button_payload:
        raise HTTPException(
            status_code=422,
            detail="Provide either 'text' or 'button_payload'.",
        )

    meta_phone = to_meta_whatsapp_number(payload.from_phone)
    msg_id = f"wamid.sim.{uuid.uuid4().hex[:16]}"
    if payload.button_payload:
        msg_obj: dict[str, Any] = {
            "from": meta_phone,
            "id": msg_id,
            "type": "button",
            "button": {
                "payload": payload.button_payload,
                "text": payload.text or payload.button_payload,
            },
        }
    else:
        msg_obj = {
            "from": meta_phone,
            "id": msg_id,
            "type": "text",
            "text": {"body": payload.text or ""},
        }

    synthetic_meta_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": tenant.whatsapp_phone_number_id or "demo-waba",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [msg_obj],
                        },
                    }
                ],
            }
        ],
    }

    summary = await processor.process_meta_payload(
        db, tenant=tenant, payload=synthetic_meta_payload
    )
    return SimulateInboundResponse(
        processed_messages=summary.processed_messages,
        skipped_duplicates=summary.skipped_duplicates,
        outcomes=summary.outcomes or [],
    )
