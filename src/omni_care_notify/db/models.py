"""Multi-tenant SQLAlchemy 2.0 ORM models for omni-care-notify."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from omni_care_notify.db.base import Base, TZDateTime


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ChannelType(StrEnum):
    WHATSAPP = "whatsapp"
    SMS = "sms"
    TELEGRAM = "telegram"


class AppointmentModality(StrEnum):
    IN_CLINIC = "in_clinic"
    HOME_VISIT = "home_visit"


class AppointmentStatus(StrEnum):
    BOOKED = "BOOKED"
    REMINDER_SENT = "REMINDER_SENT"
    CONFIRMED = "CONFIRMED"
    RESCHEDULE_REQUESTED = "RESCHEDULE_REQUESTED"
    CANCELLED = "CANCELLED"
    EN_ROUTE = "EN_ROUTE"
    COMPLETED = "COMPLETED"


class MessageDirection(StrEnum):
    OUTBOUND = "outbound"
    INBOUND = "inbound"


class EscalationStatus(StrEnum):
    PENDING = "PENDING"
    RESOLVED = "RESOLVED"


class Tenant(Base):
    """Isolated B2B organization (clinic, municipality, or home-care provider)."""

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    industry: Mapped[str] = mapped_column(String(64), default="healthcare", nullable=False)
    api_key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)

    whatsapp_phone_number_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    whatsapp_access_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    whatsapp_verify_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    whatsapp_app_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)

    timezone: Mapped[str] = mapped_column(String(64), default="America/Santiago", nullable=False)
    quiet_hours_start: Mapped[int] = mapped_column(Integer, default=21, nullable=False)
    quiet_hours_end: Mapped[int] = mapped_column(Integer, default=8, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(TZDateTime, default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, default=_utc_now, onupdate=_utc_now, nullable=False
    )

    contacts: Mapped[list[PatientContact]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )
    appointments: Mapped[list[Appointment]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )
    message_logs: Mapped[list[MessageLog]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )
    escalations: Mapped[list[HumanEscalation]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )


class PatientContact(Base):
    """Patient or citizen contact strictly scoped to a single Tenant."""

    __tablename__ = "patients_contacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "phone_e164", name="uq_patients_contacts_tenant_phone"),
        Index("ix_patients_contacts_tenant_phone", "tenant_id", "phone_e164"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    first_name: Mapped[str] = mapped_column(String(80), nullable=False)
    phone_e164: Mapped[str] = mapped_column(String(20), nullable=False)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    preferred_channel: Mapped[str] = mapped_column(
        String(20), default=ChannelType.WHATSAPP.value, nullable=False
    )
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(TZDateTime, default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, default=_utc_now, onupdate=_utc_now, nullable=False
    )

    tenant: Mapped[Tenant] = relationship(back_populates="contacts")
    appointments: Mapped[list[Appointment]] = relationship(back_populates="contact")


class Appointment(Base):
    """Clinical or municipal appointment / home visit strictly scoped to a Tenant."""

    __tablename__ = "appointments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "external_ref", name="uq_appointments_tenant_external_ref"),
        Index("ix_appointments_tenant_status_sched", "tenant_id", "status", "scheduled_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    external_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    contact_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("patients_contacts.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    professional_name: Mapped[str] = mapped_column(String(160), nullable=False)
    modality: Mapped[str] = mapped_column(
        String(24), default=AppointmentModality.IN_CLINIC.value, nullable=False
    )
    location_label: Mapped[str] = mapped_column(String(255), nullable=False)
    dest_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    dest_lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    scheduled_at: Mapped[datetime] = mapped_column(TZDateTime, index=True, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=AppointmentStatus.BOOKED.value, nullable=False
    )
    eta_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(TZDateTime, default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime, default=_utc_now, onupdate=_utc_now, nullable=False
    )

    tenant: Mapped[Tenant] = relationship(back_populates="appointments")
    contact: Mapped[PatientContact] = relationship(back_populates="appointments")
    message_logs: Mapped[list[MessageLog]] = relationship(back_populates="appointment")
    escalations: Mapped[list[HumanEscalation]] = relationship(back_populates="appointment")


class MessageLog(Base):
    """Idempotent audit ledger for all outbound and inbound messages."""

    __tablename__ = "message_logs"
    __table_args__ = (Index("ix_message_logs_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    appointment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("appointments.id", ondelete="SET NULL"), index=True, nullable=True
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(190), unique=True, index=True, nullable=False
    )
    channel: Mapped[str] = mapped_column(String(24), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    template_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(160), index=True, nullable=True)
    delivery_status: Mapped[str] = mapped_column(String(40), nullable=False)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, default=_utc_now, nullable=False)

    tenant: Mapped[Tenant] = relationship(back_populates="message_logs")
    appointment: Mapped[Appointment | None] = relationship(back_populates="message_logs")


class HumanEscalation(Base):
    """Human-in-the-loop review queue for ambiguous or clinical inbound replies."""

    __tablename__ = "human_escalations"
    __table_args__ = (Index("ix_human_escalations_tenant_status", "tenant_id", "status"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    appointment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("appointments.id", ondelete="SET NULL"), index=True, nullable=True
    )
    contact_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("patients_contacts.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    inbound_phone: Mapped[str | None] = mapped_column(String(24), nullable=True)
    raw_patient_message: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_intent: Mapped[str] = mapped_column(String(40), nullable=False)
    suggested_action: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=EscalationStatus.PENDING.value, nullable=False
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, default=_utc_now, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True)

    tenant: Mapped[Tenant] = relationship(back_populates="escalations")
    appointment: Mapped[Appointment | None] = relationship(back_populates="escalations")
    contact: Mapped[PatientContact | None] = relationship()
