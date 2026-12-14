"""Excel/CSV bulk import validation and summary schemas."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

from omni_care_notify.core.phone import normalize_chilean_phone
from omni_care_notify.db.models import AppointmentModality, ChannelType


class ExcelAppointmentRow(BaseModel):
    """Validated row parsed from an uploaded `.xlsx` or `.csv` agenda sheet."""

    external_ref: str | None = Field(default=None, max_length=128)
    full_name: str = Field(..., min_length=2, max_length=160)
    first_name: str | None = Field(default=None, max_length=80)
    phone_e164: str
    professional_name: str = Field(..., min_length=2, max_length=160)
    modality: AppointmentModality = Field(default=AppointmentModality.IN_CLINIC)
    location_label: str = Field(..., min_length=2, max_length=255)
    dest_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    dest_lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    scheduled_at: datetime
    preferred_channel: ChannelType = Field(default=ChannelType.WHATSAPP)

    @field_validator("phone_e164", mode="before")
    @classmethod
    def _normalize_phone(cls, value: object) -> str:
        return normalize_chilean_phone(str(value))

    @field_validator("modality", mode="before")
    @classmethod
    def _normalize_modality(cls, value: object) -> str:
        raw = str(value or "in_clinic").strip().lower()
        mapping = {
            "in_clinic": "in_clinic",
            "clinica": "in_clinic",
            "clínica": "in_clinic",
            "presencial": "in_clinic",
            "consulta": "in_clinic",
            "home_visit": "home_visit",
            "domicilio": "home_visit",
            "domiciliaria": "home_visit",
            "visita_domiciliaria": "home_visit",
        }
        if raw in mapping:
            return mapping[raw]
        raise ValueError(f"Unsupported modality: {value!r} (use 'in_clinic' or 'home_visit')")

    def localized_scheduled_at(self, tenant_tz: str) -> datetime:
        if self.scheduled_at.tzinfo is None:
            return self.scheduled_at.replace(tzinfo=ZoneInfo(tenant_tz))
        return self.scheduled_at


class ExcelRowError(BaseModel):
    """Per-row validation error reported back to operations staff."""

    row_number: int
    external_ref: str | None = None
    error: str


class ExcelImportSummary(BaseModel):
    """Detailed result returned by `POST /v1/import/excel`."""

    filename: str
    total_rows: int
    imported_count: int
    skipped_duplicate_count: int
    error_count: int
    created_appointment_ids: list[str] = Field(default_factory=list)
    errors: list[ExcelRowError] = Field(default_factory=list)
