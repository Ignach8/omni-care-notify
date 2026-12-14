"""Idempotent, PHI-guarded notification dispatch orchestrator."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from omni_care_notify.channels.base import (
    ChannelSendResult,
    QuickReplyButton,
    TemplateMessage,
    TextMessage,
)
from omni_care_notify.channels.factory import ChannelFactory
from omni_care_notify.config import Settings
from omni_care_notify.core.phi_guard import PHIViolationError, assert_no_phi
from omni_care_notify.db.models import (
    Appointment,
    MessageDirection,
    MessageLog,
    PatientContact,
    Tenant,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DispatchOutcome:
    """Result of an idempotent outbound notification attempt."""

    sent: bool
    idempotent_replay: bool
    delivery_status: str
    channel_used: str | None
    provider_message_id: str | None
    preview_text: str
    error_detail: str | None = None


def format_chilean_datetime(scheduled_at: datetime, timezone_name: str) -> tuple[str, str]:
    """Format a timezone-aware UTC datetime into Chilean local date & 24h time strings."""
    local_dt = scheduled_at.astimezone(ZoneInfo(timezone_name))
    return local_dt.strftime("%d/%m/%Y"), local_dt.strftime("%H:%M")


class MessagingService:
    """Dispatches templates and 24h replies with strict idempotency, opt-out, and PHI checks."""

    def __init__(self, settings: Settings, channel_factory: ChannelFactory) -> None:
        self.settings = settings
        self.channel_factory = channel_factory

    def build_booking_confirmed_template(
        self,
        tenant: Tenant,
        appointment: Appointment,
        contact: PatientContact,
    ) -> TemplateMessage:
        date_str, time_str = format_chilean_datetime(appointment.scheduled_at, tenant.timezone)
        params = [
            contact.first_name,
            tenant.name,
            date_str,
            time_str,
            appointment.professional_name,
            appointment.location_label,
        ]
        fallback_text = (
            f"Hola {contact.first_name}, tu hora en {tenant.name} quedó agendada para el "
            f"{date_str} a las {time_str} con {appointment.professional_name} "
            f"({appointment.location_label})."
        )
        return TemplateMessage(
            to_phone_e164=contact.phone_e164,
            template_name="booking_confirmed",
            language_code=self.settings.whatsapp_template_language,
            body_params=params,
            fallback_text=fallback_text,
            telegram_chat_id=contact.telegram_chat_id,
        )

    def build_reminder_24h_template(
        self,
        tenant: Tenant,
        appointment: Appointment,
        contact: PatientContact,
    ) -> TemplateMessage:
        date_str, time_str = format_chilean_datetime(appointment.scheduled_at, tenant.timezone)
        params = [
            contact.first_name,
            date_str,
            time_str,
            appointment.professional_name,
            appointment.location_label,
        ]
        fallback_text = (
            f"Hola {contact.first_name}, te recordamos tu cita para mañana {date_str} a las "
            f"{time_str} con {appointment.professional_name} ({appointment.location_label}). "
            f"Por favor confirma tu asistencia."
        )
        return TemplateMessage(
            to_phone_e164=contact.phone_e164,
            template_name="appointment_reminder_24h",
            language_code=self.settings.whatsapp_template_language,
            body_params=params,
            quick_reply_buttons=[
                QuickReplyButton(index=0, payload="CONFIRMAR", label="CONFIRMAR"),
                QuickReplyButton(index=1, payload="REAGENDAR", label="REAGENDAR"),
            ],
            fallback_text=fallback_text,
            telegram_chat_id=contact.telegram_chat_id,
        )

    def build_home_visit_en_route_template(
        self,
        appointment: Appointment,
        contact: PatientContact,
        eta_minutes: int,
    ) -> TemplateMessage:
        params = [
            contact.first_name,
            appointment.professional_name,
            str(eta_minutes),
        ]
        fallback_text = (
            f"Hola {contact.first_name}, {appointment.professional_name} ya va en camino a tu "
            f"domicilio. Llegará en aprox. {eta_minutes} minutos."
        )
        return TemplateMessage(
            to_phone_e164=contact.phone_e164,
            template_name="home_visit_en_route",
            language_code=self.settings.whatsapp_template_language,
            body_params=params,
            fallback_text=fallback_text,
            telegram_chat_id=contact.telegram_chat_id,
        )

    async def send_idempotent_template(
        self,
        db: Session,
        *,
        tenant: Tenant,
        appointment: Appointment,
        contact: PatientContact,
        idempotency_key: str,
        template: TemplateMessage,
        allow_fallback: bool = True,
    ) -> DispatchOutcome:
        """Send a Utility template exactly once per `idempotency_key`."""
        existing = db.scalar(
            select(MessageLog).where(MessageLog.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return DispatchOutcome(
                sent=False,
                idempotent_replay=True,
                delivery_status=existing.delivery_status,
                channel_used=existing.channel,
                provider_message_id=existing.provider_message_id,
                preview_text=template.fallback_text,
                error_detail=existing.error_detail,
            )

        # Enforce PHI minimization before any outbound channel call.
        try:
            assert_no_phi(
                {
                    f"param_{idx}": val
                    for idx, val in enumerate(template.body_params, start=1)
                }
            )
        except PHIViolationError as exc:
            self._insert_log_safe(
                db,
                MessageLog(
                    tenant_id=tenant.id,
                    appointment_id=appointment.id,
                    idempotency_key=idempotency_key,
                    channel=contact.preferred_channel,
                    direction=MessageDirection.OUTBOUND.value,
                    template_name=template.template_name,
                    provider_message_id=None,
                    delivery_status="BLOCKED_PHI",
                    error_detail=str(exc),
                ),
            )
            raise

        if contact.opted_out:
            self._insert_log_safe(
                db,
                MessageLog(
                    tenant_id=tenant.id,
                    appointment_id=appointment.id,
                    idempotency_key=idempotency_key,
                    channel=contact.preferred_channel,
                    direction=MessageDirection.OUTBOUND.value,
                    template_name=template.template_name,
                    provider_message_id=None,
                    delivery_status="SKIPPED_OPTED_OUT",
                    error_detail="Patient contact has opted out of notifications.",
                ),
            )
            return DispatchOutcome(
                sent=False,
                idempotent_replay=False,
                delivery_status="SKIPPED_OPTED_OUT",
                channel_used=contact.preferred_channel,
                provider_message_id=None,
                preview_text=template.fallback_text,
                error_detail="Contact opted out.",
            )

        # Reserve the idempotency slot before dispatching to prevent concurrent duplicates.
        log_row = MessageLog(
            tenant_id=tenant.id,
            appointment_id=appointment.id,
            idempotency_key=idempotency_key,
            channel=contact.preferred_channel,
            direction=MessageDirection.OUTBOUND.value,
            template_name=template.template_name,
            provider_message_id=None,
            delivery_status="DISPATCHING",
            error_detail=None,
        )
        if not self._insert_log_safe(db, log_row):
            existing_after_race = db.scalar(
                select(MessageLog).where(MessageLog.idempotency_key == idempotency_key)
            )
            return DispatchOutcome(
                sent=False,
                idempotent_replay=True,
                delivery_status=(
                    existing_after_race.delivery_status if existing_after_race else "DUPLICATE"
                ),
                channel_used=existing_after_race.channel if existing_after_race else None,
                provider_message_id=(
                    existing_after_race.provider_message_id if existing_after_race else None
                ),
                preview_text=template.fallback_text,
            )

        chain = self.channel_factory.build_chain(
            tenant, contact, allow_fallback=allow_fallback
        )
        final_result: ChannelSendResult | None = None
        for adapter in chain:
            result = await adapter.send_template(template)
            final_result = result
            if result.success:
                break

        if final_result is None:
            log_row.delivery_status = "FAILED"
            log_row.error_detail = "No notification channels configured."
            db.commit()
            return DispatchOutcome(
                sent=False,
                idempotent_replay=False,
                delivery_status="FAILED",
                channel_used=None,
                provider_message_id=None,
                preview_text=template.fallback_text,
                error_detail=log_row.error_detail,
            )

        log_row.channel = final_result.channel
        log_row.provider_message_id = final_result.provider_message_id
        log_row.delivery_status = final_result.delivery_status
        log_row.error_detail = final_result.error_detail
        db.commit()

        return DispatchOutcome(
            sent=final_result.success,
            idempotent_replay=False,
            delivery_status=final_result.delivery_status,
            channel_used=final_result.channel,
            provider_message_id=final_result.provider_message_id,
            preview_text=final_result.rendered_preview or template.fallback_text,
            error_detail=final_result.error_detail,
        )

    async def send_service_window_text(
        self,
        db: Session,
        *,
        tenant: Tenant,
        contact: PatientContact,
        appointment_id: str | None,
        idempotency_key: str,
        body: str,
        bypass_opt_out: bool = False,
    ) -> DispatchOutcome:
        """Send an idempotent free-form reply inside Meta's 24-hour customer service window."""
        existing = db.scalar(
            select(MessageLog).where(MessageLog.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return DispatchOutcome(
                sent=False,
                idempotent_replay=True,
                delivery_status=existing.delivery_status,
                channel_used=existing.channel,
                provider_message_id=existing.provider_message_id,
                preview_text=body,
            )

        assert_no_phi({"body": body})

        if contact.opted_out and not bypass_opt_out:
            return DispatchOutcome(
                sent=False,
                idempotent_replay=False,
                delivery_status="SKIPPED_OPTED_OUT",
                channel_used=contact.preferred_channel,
                provider_message_id=None,
                preview_text=body,
            )

        log_row = MessageLog(
            tenant_id=tenant.id,
            appointment_id=appointment_id,
            idempotency_key=idempotency_key,
            channel=contact.preferred_channel,
            direction=MessageDirection.OUTBOUND.value,
            template_name=None,
            provider_message_id=None,
            delivery_status="DISPATCHING",
            error_detail=None,
        )
        if not self._insert_log_safe(db, log_row):
            return DispatchOutcome(
                sent=False,
                idempotent_replay=True,
                delivery_status="DUPLICATE",
                channel_used=contact.preferred_channel,
                provider_message_id=None,
                preview_text=body,
            )

        message = TextMessage(
            to_phone_e164=contact.phone_e164,
            body=body,
            telegram_chat_id=contact.telegram_chat_id,
        )
        chain = self.channel_factory.build_chain(tenant, contact, allow_fallback=False)
        result = await chain[0].send_text(message)

        log_row.channel = result.channel
        log_row.provider_message_id = result.provider_message_id
        log_row.delivery_status = result.delivery_status
        log_row.error_detail = result.error_detail
        db.commit()

        return DispatchOutcome(
            sent=result.success,
            idempotent_replay=False,
            delivery_status=result.delivery_status,
            channel_used=result.channel,
            provider_message_id=result.provider_message_id,
            preview_text=body,
            error_detail=result.error_detail,
        )

    @staticmethod
    def _insert_log_safe(db: Session, log_row: MessageLog) -> bool:
        try:
            db.add(log_row)
            db.commit()
            return True
        except IntegrityError:
            db.rollback()
            return False
