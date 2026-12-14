"""Appointment, patient contact, en-route ETA, and message log schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from omni_care_notify.core.phone import normalize_chilean_phone
from omni_care_notify.db.models import AppointmentModality, AppointmentStatus, ChannelType


class PatientContactInput(BaseModel):
    """Patient contact input with automatic Chilean E.164 normalization."""

    full_name: str = Field(..., min_length=2, max_length=160)
    first_name: str | None = Field(default=None, max_length=80)
    phone: str = Field(..., min_length=8, max_length=32)
    preferred_channel: ChannelType = Field(default=ChannelType.WHATSAPP)
    telegram_chat_id: str | None = Field(default=None, max_length=64)

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, value: str) -> str:
        return normalize_chilean_phone(value)

    def resolved_first_name(self) -> str:
        if self.first_name and self.first_name.strip():
            return self.first_name.strip()
        return self.full_name.strip().split()[0]


class PatientContactOut(BaseModel):
    """Serialized patient contact."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    full_name: str
    first_name: str
    phone_e164: str
    opted_out: bool
    preferred_channel: str


class AppointmentCreate(BaseModel):
    """Create a new appointment and immediately dispatch booking confirmation."""

    external_ref: str | None = Field(default=None, max_length=128)
    patient: PatientContactInput
    professional_name: str = Field(..., min_length=2, max_length=160)
    modality: AppointmentModality = Field(default=AppointmentModality.IN_CLINIC)
    location_label: str = Field(..., min_length=2, max_length=255)
    dest_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    dest_lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    scheduled_at: datetime
    send_booking_confirmation: bool = Field(default=True)


class AppointmentStatusUpdate(BaseModel):
    """Explicit staff status override for an appointment."""

    status: AppointmentStatus


class AppointmentOut(BaseModel):
    """Appointment summary returned to tenant API callers and Admin UI."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    external_ref: str | None
    contact_id: str
    professional_name: str
    modality: str
    location_label: str
    dest_lat: float | None
    dest_lon: float | None
    scheduled_at: datetime
    status: str
    eta_minutes: int | None
    created_at: datetime
    contact: PatientContactOut
    clinician_url: str | None = None


class EnRouteRequest(BaseModel):
    """Clinician GPS position or manual ETA override for Home-Visit En Route dispatch."""

    current_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    current_lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    override_eta_minutes: int | None = Field(default=None, ge=1, le=240)


class EnRouteResponse(BaseModel):
    """Response from Home-Visit En Route dispatch."""

    appointment_id: str
    status: str
    eta_minutes: int
    distance_km: float | None
    eta_source: str
    message_sent: bool
    idempotent_replay: bool
    provider_message_id: str | None
    channel_used: str | None
    preview_text: str


class MessageLogOut(BaseModel):
    """Audit log item for outbound and inbound notifications."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    appointment_id: str | None
    idempotency_key: str
    channel: str
    direction: str
    template_name: str | None
    provider_message_id: str | None
    delivery_status: str
    error_detail: str | None
    created_at: datetime
