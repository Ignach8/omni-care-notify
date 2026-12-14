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


_STATUS_DEFAULT_NOTES: dict[str, str] = {
    "RESCHEDULE_REQUESTED": "Resuelto por operador: marcado para reagendar.",
    "CONFIRMED": "Resuelto por operador: cita confirmada.",
    "CANCELLED": "Resuelto por operador: cita cancelada.",
}


def _to_out(esc: HumanEscalation) -> HumanEscalationOut:
    appt = esc.appointment
    contact = esc.contact or (appt.contact if appt is not None else None)

    patient_name = contact.full_name if contact is not None else None
    phone_e164 = contact.phone_e164 if contact is not None else esc.inbound_phone

    return HumanEscalationOut(
        id=esc.id,
        tenant_id=esc.tenant_id,
        appointment_id=esc.appointment_id,
        contact_id=contact.id if contact is not None else esc.contact_id,
        raw_patient_message=esc.raw_patient_message,
        parsed_intent=esc.parsed_intent,
        suggested_action=esc.suggested_action,
        status=esc.status,
        resolution_note=esc.resolution_note,
        created_at=esc.created_at,
        resolved_at=esc.resolved_at,
        patient_name=patient_name,
        phone_e164=phone_e164,
        patient_phone=phone_e164,
        inbound_phone=esc.inbound_phone or phone_e164,
        scheduled_at=appt.scheduled_at if appt is not None else None,
        professional_name=appt.professional_name if appt is not None else None,
        modality=appt.modality if appt is not None else None,
        location_label=appt.location_label if appt is not None else None,
        appointment_status=appt.status if appt is not None else None,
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
        .options(
            joinedload(HumanEscalation.contact),
            joinedload(HumanEscalation.appointment).joinedload(Appointment.contact),
        )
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
        .options(
            joinedload(HumanEscalation.contact),
            joinedload(HumanEscalation.appointment).joinedload(Appointment.contact),
        )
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

    contact = esc.contact or (esc.appointment.contact if esc.appointment is not None else None)
    if payload.reply_message and contact is not None:
        try:
            await messaging_service.send_service_window_text(
                db,
                tenant=tenant,
                contact=contact,
                appointment_id=esc.appointment_id,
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

    cleaned_note = (payload.resolution_note or "").strip()
    if not cleaned_note:
        status_key = (
            payload.new_appointment_status.value
            if payload.new_appointment_status is not None
            else ""
        )
        cleaned_note = _STATUS_DEFAULT_NOTES.get(
            status_key, "Alerta cerrada por operador sin cambio de estado."
        )

    esc.status = EscalationStatus.RESOLVED.value
    esc.resolution_note = cleaned_note
    esc.resolved_at = datetime.now(UTC)
    db.commit()
    db.refresh(esc)
    return _to_out(esc)
