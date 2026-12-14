"""Tenant-scoped appointment lifecycle and Home-Visit En Route dispatch service."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from omni_care_notify.config import Settings
from omni_care_notify.core.phi_guard import assert_no_phi
from omni_care_notify.core.security import create_clinician_token
from omni_care_notify.db.models import (
    Appointment,
    AppointmentModality,
    AppointmentStatus,
    PatientContact,
    Tenant,
)
from omni_care_notify.schemas.appointment import (
    AppointmentCreate,
    AppointmentOut,
    EnRouteRequest,
    EnRouteResponse,
    PatientContactOut,
)
from omni_care_notify.services.eta import ETAService
from omni_care_notify.services.messaging import MessagingService


class AppointmentService:
    """Manages tenant-isolated appointment creation, queries, and En Route dispatch."""

    def __init__(
        self,
        settings: Settings,
        messaging_service: MessagingService,
        eta_service: ETAService,
    ) -> None:
        self.settings = settings
        self.messaging_service = messaging_service
        self.eta_service = eta_service

    def upsert_contact(
        self,
        db: Session,
        *,
        tenant_id: str,
        full_name: str,
        first_name: str,
        phone_e164: str,
        preferred_channel: str,
        telegram_chat_id: str | None = None,
    ) -> PatientContact:
        """Fetch or create a contact strictly inside `tenant_id`."""
        contact = db.scalar(
            select(PatientContact).where(
                PatientContact.tenant_id == tenant_id,
                PatientContact.phone_e164 == phone_e164,
            )
        )
        if contact is not None:
            contact.full_name = full_name
            contact.first_name = first_name
            contact.preferred_channel = preferred_channel
            if telegram_chat_id:
                contact.telegram_chat_id = telegram_chat_id
            db.flush()
            return contact

        contact = PatientContact(
            tenant_id=tenant_id,
            full_name=full_name,
            first_name=first_name,
            phone_e164=phone_e164,
            preferred_channel=preferred_channel,
            telegram_chat_id=telegram_chat_id,
        )
        db.add(contact)
        db.flush()
        return contact

    async def create_appointment(
        self,
        db: Session,
        *,
        tenant: Tenant,
        payload: AppointmentCreate,
    ) -> tuple[Appointment, bool]:
        """Create an appointment (idempotent by external_ref) and send booking confirmation.

        Returns:
            (appointment, created_new)
        """
        # Validate outbound fields against PHI policy BEFORE persisting.
        assert_no_phi(
            {
                "first_name": payload.patient.resolved_first_name(),
                "professional_name": payload.professional_name,
                "location_label": payload.location_label,
            }
        )

        if payload.external_ref:
            existing = db.scalar(
                select(Appointment)
                .options(joinedload(Appointment.contact))
                .where(
                    Appointment.tenant_id == tenant.id,
                    Appointment.external_ref == payload.external_ref,
                )
            )
            if existing is not None:
                return existing, False

        contact = self.upsert_contact(
            db,
            tenant_id=tenant.id,
            full_name=payload.patient.full_name,
            first_name=payload.patient.resolved_first_name(),
            phone_e164=payload.patient.phone,
            preferred_channel=payload.patient.preferred_channel.value,
            telegram_chat_id=payload.patient.telegram_chat_id,
        )

        scheduled_at = payload.scheduled_at
        if scheduled_at.tzinfo is None:
            scheduled_at = scheduled_at.replace(tzinfo=ZoneInfo(tenant.timezone))

        appointment = Appointment(
            tenant_id=tenant.id,
            external_ref=payload.external_ref,
            contact_id=contact.id,
            professional_name=payload.professional_name,
            modality=payload.modality.value,
            location_label=payload.location_label,
            dest_lat=payload.dest_lat,
            dest_lon=payload.dest_lon,
            scheduled_at=scheduled_at,
            status=AppointmentStatus.BOOKED.value,
        )
        db.add(appointment)
        db.commit()
        db.refresh(appointment)
        appointment.contact = contact

        if payload.send_booking_confirmation:
            template = self.messaging_service.build_booking_confirmed_template(
                tenant=tenant, appointment=appointment, contact=contact
            )
            await self.messaging_service.send_idempotent_template(
                db,
                tenant=tenant,
                appointment=appointment,
                contact=contact,
                idempotency_key=f"booking_confirmed:{tenant.id}:{appointment.id}",
                template=template,
            )

        return appointment, True

    def list_appointments(
        self,
        db: Session,
        *,
        tenant_id: str,
        status: str | None = None,
        modality: str | None = None,
    ) -> list[Appointment]:
        """List appointments strictly scoped to `tenant_id`."""
        stmt = (
            select(Appointment)
            .options(joinedload(Appointment.contact))
            .where(Appointment.tenant_id == tenant_id)
            .order_by(Appointment.scheduled_at.asc())
        )
        if status:
            stmt = stmt.where(Appointment.status == status)
        if modality:
            stmt = stmt.where(Appointment.modality == modality)
        return list(db.scalars(stmt).all())

    def get_appointment(
        self,
        db: Session,
        *,
        tenant_id: str,
        appointment_id: str,
    ) -> Appointment | None:
        """Fetch a single appointment strictly scoped to `tenant_id`."""
        return db.scalar(
            select(Appointment)
            .options(joinedload(Appointment.contact))
            .where(
                Appointment.tenant_id == tenant_id,
                Appointment.id == appointment_id,
            )
        )

    async def trigger_en_route(
        self,
        db: Session,
        *,
        tenant: Tenant,
        appointment: Appointment,
        request: EnRouteRequest,
        departure_time: datetime | None = None,
    ) -> EnRouteResponse:
        """Compute road ETA and send a one-time idempotent 'En Route' home-visit notice."""
        if appointment.modality != AppointmentModality.HOME_VISIT.value:
            raise ValueError(
                "En-route ETA dispatch is only available for 'home_visit' appointments."
            )
        if appointment.status in {
            AppointmentStatus.CANCELLED.value,
            AppointmentStatus.COMPLETED.value,
        }:
            raise ValueError(
                "Cannot dispatch en-route notification for appointment in status "
                f"'{appointment.status}'."
            )

        eta = await self.eta_service.calculate_eta(
            origin_lat=request.current_lat,
            origin_lon=request.current_lon,
            dest_lat=appointment.dest_lat,
            dest_lon=appointment.dest_lon,
            override_eta_minutes=request.override_eta_minutes,
            departure_time=departure_time,
            timezone_name=tenant.timezone,
        )

        # Preserve original ETA on idempotent replay so repeated taps remain deterministic.
        effective_eta = (
            appointment.eta_minutes
            if appointment.status == AppointmentStatus.EN_ROUTE.value
            and appointment.eta_minutes is not None
            else eta.eta_minutes
        )

        contact = appointment.contact
        template = self.messaging_service.build_home_visit_en_route_template(
            appointment=appointment,
            contact=contact,
            eta_minutes=effective_eta,
        )

        outcome = await self.messaging_service.send_idempotent_template(
            db,
            tenant=tenant,
            appointment=appointment,
            contact=contact,
            idempotency_key=f"en_route:{tenant.id}:{appointment.id}",
            template=template,
            allow_fallback=True,
        )

        if not outcome.idempotent_replay:
            appointment.status = AppointmentStatus.EN_ROUTE.value
            appointment.eta_minutes = effective_eta
            db.commit()
            db.refresh(appointment)

        return EnRouteResponse(
            appointment_id=appointment.id,
            status=appointment.status,
            eta_minutes=appointment.eta_minutes or effective_eta,
            distance_km=eta.distance_km,
            eta_source=eta.source,
            message_sent=outcome.sent,
            idempotent_replay=outcome.idempotent_replay,
            provider_message_id=outcome.provider_message_id,
            channel_used=outcome.channel_used,
            preview_text=outcome.preview_text,
        )

    def to_out(self, appointment: Appointment) -> AppointmentOut:
        """Convert ORM Appointment to AppointmentOut including signed clinician mobile URL."""
        clinician_url: str | None = None
        if appointment.modality == AppointmentModality.HOME_VISIT.value:
            token = create_clinician_token(
                tenant_id=appointment.tenant_id,
                appointment_id=appointment.id,
                secret=self.settings.clinician_token_secret,
            )
            clinician_url = f"/clinician/{appointment.id}?token={token}"

        return AppointmentOut(
            id=appointment.id,
            tenant_id=appointment.tenant_id,
            external_ref=appointment.external_ref,
            contact_id=appointment.contact_id,
            professional_name=appointment.professional_name,
            modality=appointment.modality,
            location_label=appointment.location_label,
            dest_lat=appointment.dest_lat,
            dest_lon=appointment.dest_lon,
            scheduled_at=appointment.scheduled_at,
            status=appointment.status,
            eta_minutes=appointment.eta_minutes,
            created_at=appointment.created_at,
            contact=PatientContactOut.model_validate(appointment.contact),
            clinician_url=clinician_url,
        )
