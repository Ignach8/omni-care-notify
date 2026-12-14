"""Human-in-the-Loop (HITL) escalation review and resolution routes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from omni_care_notify.api.deps import (
    enforce_rate_limit,
    get_current_tenant,
    get_messaging_service,
)
from omni_care_notify.core.phi_guard import PHIViolationError
from omni_care_notify.db.base import get_db
from omni_care_notify.db.models import (
    Appointment,
    EscalationStatus,
    HumanEscalation,
    Tenant,
)
from omni_care_notify.schemas.escalation import (
    EscalationResolveRequest,
    HumanEscalationOut,
)
from omni_care_notify.services.messaging import MessagingService

router = APIRouter(prefix="/v1/escalations", tags=["escalations"])


def _to_out(esc: HumanEscalation) -> HumanEscalationOut:
    patient_name: str | None = None
    patient_phone: str | None = None
    if esc.appointment is not None and esc.appointment.contact is not None:
        patient_name = esc.appointment.contact.full_name
        patient_phone = esc.appointment.contact.phone_e164

    return HumanEscalationOut(
        id=esc.id,
        tenant_id=esc.tenant_id,
        appointment_id=esc.appointment_id,
        raw_patient_message=esc.raw_patient_message,
        parsed_intent=esc.parsed_intent,
        suggested_action=esc.suggested_action,
        status=esc.status,
        resolution_note=esc.resolution_note,
        created_at=esc.created_at,
        resolved_at=esc.resolved_at,
        patient_name=patient_name,
        patient_phone=patient_phone,
    )


@router.get(
    "",
    response_model=list[HumanEscalationOut],
    dependencies=[Depends(enforce_rate_limit("api"))],
)
def list_escalations(
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> list[HumanEscalationOut]:
    """List HITL escalations strictly scoped to the authenticated tenant."""
    stmt = (
        select(HumanEscalation)
        .options(joinedload(HumanEscalation.appointment).joinedload(Appointment.contact))
        .where(HumanEscalation.tenant_id == tenant.id)
        .order_by(HumanEscalation.created_at.desc())
    )
    if status_filter:
        stmt = stmt.where(HumanEscalation.status == status_filter)
    rows = list(db.scalars(stmt).all())
    return [_to_out(row) for row in rows]


@router.post(
    "/{escalation_id}/resolve",
    response_model=HumanEscalationOut,
    dependencies=[Depends(enforce_rate_limit("api"))],
)
async def resolve_escalation(
    escalation_id: str,
    payload: EscalationResolveRequest,
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    messaging_service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> HumanEscalationOut:
    """Resolve a pending HITL escalation and optionally apply staff-approved updates."""
    esc = db.scalar(
        select(HumanEscalation)
        .options(joinedload(HumanEscalation.appointment).joinedload(Appointment.contact))
        .where(
            HumanEscalation.tenant_id == tenant.id,
            HumanEscalation.id == escalation_id,
        )
    )
    if esc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Escalation not found.",
        )

    if (
        payload.reply_message
        and esc.appointment is not None
        and esc.appointment.contact is not None
    ):
        try:
            await messaging_service.send_service_window_text(
                db,
                tenant=tenant,
                contact=esc.appointment.contact,
                appointment_id=esc.appointment.id,
                idempotency_key=f"escalation_reply:{tenant.id}:{esc.id}",
                body=payload.reply_message,
            )
        except PHIViolationError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

    if payload.new_appointment_status is not None and esc.appointment is not None:
        esc.appointment.status = payload.new_appointment_status.value

    esc.status = EscalationStatus.RESOLVED.value
    esc.resolution_note = payload.resolution_note
    esc.resolved_at = datetime.now(UTC)
    db.commit()
    db.refresh(esc)
    return _to_out(esc)
