"""Tenant onboarding and public metadata schemas."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TenantCreate(BaseModel):
    """Payload to onboard a new isolated B2B tenant."""

    slug: str = Field(
        ...,
        min_length=2,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
        description="URL-safe unique tenant slug used in webhook URLs.",
    )
    name: str = Field(..., min_length=2, max_length=160)
    industry: str = Field(default="healthcare", max_length=64)
    whatsapp_phone_number_id: str | None = Field(default=None, max_length=64)
    whatsapp_access_token: str | None = Field(default=None, min_length=8)
    whatsapp_verify_token: str | None = Field(default=None, max_length=128)
    whatsapp_app_secret: str | None = Field(default=None, min_length=8)
    timezone: str = Field(default="America/Santiago", max_length=64)
    quiet_hours_start: int = Field(default=21, ge=0, le=23)
    quiet_hours_end: int = Field(default=8, ge=0, le=23)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown IANA timezone: {value!r}") from exc
        return value


class TenantPublic(BaseModel):
    """Safe tenant view that never exposes API key hashes or decrypted secrets."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    name: str
    industry: str
    whatsapp_phone_number_id: str | None
    whatsapp_verify_token: str | None
    timezone: str
    quiet_hours_start: int
    quiet_hours_end: int
    active: bool
    has_whatsapp_credentials: bool = False
    created_at: datetime


class TenantCreatedResponse(BaseModel):
    """Returned once upon tenant creation with the plaintext API key."""

    tenant: TenantPublic
    api_key: str = Field(
        ..., description="Store securely: this plaintext API key is shown only once."
    )
