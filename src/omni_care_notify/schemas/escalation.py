"""Human-in-the-loop (HITL) escalation schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from omni_care_notify.db.models import AppointmentStatus


class HumanEscalationOut(BaseModel):
    """Serialized HITL escalation item for clinic/municipal staff."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    appointment_id: str | None
    raw_patient_message: str
    parsed_intent: str
    suggested_action: str
    status: str
    resolution_note: str | None
    created_at: datetime
    resolved_at: datetime | None
    patient_name: str | None = None
    patient_phone: str | None = None


class EscalationResolveRequest(BaseModel):
    """Staff decision resolving a pending HITL escalation."""

    resolution_note: str = Field(..., min_length=2, max_length=500)
    new_appointment_status: AppointmentStatus | None = Field(
        default=None,
        description="Optional explicit status change approved by human staff.",
    )
    reply_message: str | None = Field(
        default=None,
        max_length=500,
        description="Optional free-form follow-up reply sent inside Meta's 24h window.",
    )
