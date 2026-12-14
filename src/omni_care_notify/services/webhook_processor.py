"""Two-way Meta WhatsApp Cloud API inbound webhook processor."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from omni_care_notify.core.phone import PhoneNormalizationError, normalize_chilean_phone
from omni_care_notify.db.models import (
    Appointment,
    AppointmentStatus,
    ChannelType,
    EscalationStatus,
    HumanEscalation,
    MessageDirection,
    MessageLog,
    PatientContact,
    Tenant,
)
from omni_care_notify.services.inbound_parser import InboundParser
from omni_care_notify.services.messaging import MessagingService

logger = logging.getLogger(__name__)

_ACTIVE_APPOINTMENT_STATUSES = (
    AppointmentStatus.REMINDER_SENT.value,
    AppointmentStatus.BOOKED.value,
    AppointmentStatus.CONFIRMED.value,
    AppointmentStatus.RESCHEDULE_REQUESTED.value,
    AppointmentStatus.EN_ROUTE.value,
)


@dataclass
class WebhookProcessingSummary:
    """Summary of inbound Meta webhook messages & status updates processed."""

    processed_messages: int = 0
    skipped_duplicates: int = 0
    status_updates: int = 0
    outcomes: list[dict[str, str | None]] | None = None

    def __post_init__(self) -> None:
        if self.outcomes is None:
            self.outcomes = []


class WebhookProcessor:
    """Processes verified Meta WhatsApp Cloud API webhook events per Tenant."""

    def __init__(
        self,
        inbound_parser: InboundParser,
        messaging_service: MessagingService,
    ) -> None:
        self.inbound_parser = inbound_parser
        self.messaging_service = messaging_service

    async def process_meta_payload(
        self,
        db: Session,
        *,
        tenant: Tenant,
        payload: dict[str, Any],
    ) -> WebhookProcessingSummary:
        """Process all entries/changes inside a Meta WhatsApp webhook POST body."""
        summary = WebhookProcessingSummary()
        entries = payload.get("entry") or []

        for entry in entries:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                for status_event in value.get("statuses") or []:
                    if self._apply_delivery_status(db, tenant.id, status_event):
                        summary.status_updates += 1

                for msg in value.get("messages") or []:
                    outcome = await self._handle_inbound_message(db, tenant=tenant, msg=msg)
                    if outcome.get("duplicate") == "true":
                        summary.skipped_duplicates += 1
                    else:
                        summary.processed_messages += 1
                    assert summary.outcomes is not None
                    summary.outcomes.append(outcome)

        return summary

    @staticmethod
    def _apply_delivery_status(
        db: Session,
        tenant_id: str,
        status_event: dict[str, Any],
    ) -> bool:
        provider_id = status_event.get("id")
        new_status = status_event.get("status")
        if not provider_id or not new_status:
            return False

        log = db.scalar(
            select(MessageLog).where(
                MessageLog.tenant_id == tenant_id,
                MessageLog.provider_message_id == str(provider_id),
            )
        )
        if log is None:
            return False

        log.delivery_status = str(new_status).upper()
        errors = status_event.get("errors")
        if errors:
            log.error_detail = str(errors[0].get("message", errors[0]))[:500]
        db.commit()
        return True

    async def _handle_inbound_message(
        self,
        db: Session,
        *,
        tenant: Tenant,
        msg: dict[str, Any],
    ) -> dict[str, str | None]:
        provider_msg_id = str(msg.get("id") or "")
        raw_from = str(msg.get("from") or "")
        text_body, button_payload = self._extract_message_content(msg)

        if not provider_msg_id:
            return {"status": "ignored", "reason": "missing_message_id", "duplicate": "false"}

        idempotency_key = f"inbound:{tenant.id}:{provider_msg_id}"
        if db.scalar(select(MessageLog).where(MessageLog.idempotency_key == idempotency_key)):
            return {
                "provider_message_id": provider_msg_id,
                "status": "duplicate_ignored",
                "duplicate": "true",
            }

        try:
            phone_e164 = normalize_chilean_phone(raw_from)
        except PhoneNormalizationError:
            phone_e164 = raw_from

        contact = db.scalar(
            select(PatientContact).where(
                PatientContact.tenant_id == tenant.id,
                PatientContact.phone_e164 == phone_e164,
            )
        )
        appointment = (
            self._find_active_appointment(db, tenant_id=tenant.id, contact_id=contact.id)
            if contact is not None
            else None
        )

        # Persist inbound message audit log atomically (idempotent).
        inbound_log = MessageLog(
            tenant_id=tenant.id,
            appointment_id=appointment.id if appointment else None,
            idempotency_key=idempotency_key,
            channel=ChannelType.WHATSAPP.value,
            direction=MessageDirection.INBOUND.value,
            template_name=None,
            provider_message_id=provider_msg_id,
            delivery_status="RECEIVED",
            error_detail=None,
        )
        try:
            db.add(inbound_log)
            db.commit()
        except IntegrityError:
            db.rollback()
            return {
                "provider_message_id": provider_msg_id,
                "status": "duplicate_ignored",
                "duplicate": "true",
            }

        parsed = await self.inbound_parser.parse(
            text=text_body,
            button_payload=button_payload,
        )
        raw_display = text_body or button_payload or "(mensaje sin texto)"

        escalation_id: str | None = None
        reply_text: str | None = None

        if parsed.intent == "opt_out":
            if contact is not None:
                contact.opted_out = True
                db.commit()
                reply_text = (
                    "Entendido. Hemos registrado tu baja y no te enviaremos más recordatorios "
                    "automáticos por este medio."
                )
        elif not parsed.requires_human_escalation:
            # Tier 1 deterministic actions (CONFIRMAR / simple sí / simple cancelar)
            if parsed.intent == "confirm" and appointment is not None:
                appointment.status = AppointmentStatus.CONFIRMED.value
                db.commit()
                reply_text = (
                    f"¡Gracias, {contact.first_name if contact else ''}! "
                    "Tu asistencia quedó confirmada. Te esperamos."
                ).replace(", !", "!")
            elif parsed.intent == "cancel" and appointment is not None:
                appointment.status = AppointmentStatus.CANCELLED.value
                db.commit()
                reply_text = (
                    "Hemos registrado la cancelación de tu cita. Si necesitas una nueva hora, "
                    "escríbenos cuando gustes."
                )
        else:
            # Tier 2 selective LLM OR explicit REAGENDAR button -> Human-in-the-Loop queue!
            # Only deterministic REAGENDAR button updates status to RESCHEDULE_REQUESTED;
            # Tier 2 ambiguous/clinical replies NEVER modify appointment status blindly.
            if (
                parsed.parser_tier == "deterministic"
                and parsed.intent == "reschedule"
                and appointment is not None
            ):
                appointment.status = AppointmentStatus.RESCHEDULE_REQUESTED.value

            escalation = HumanEscalation(
                tenant_id=tenant.id,
                appointment_id=appointment.id if appointment else None,
                contact_id=contact.id if contact else None,
                inbound_phone=phone_e164 or None,
                raw_patient_message=raw_display,
                parsed_intent=parsed.intent,
                suggested_action=parsed.suggested_action,
                status=EscalationStatus.PENDING.value,
            )
            db.add(escalation)
            db.commit()
            db.refresh(escalation)
            escalation_id = escalation.id

            if parsed.intent == "clinical_alert":
                reply_text = (
                    "Gracias por avisarnos. Derivamos tu mensaje de forma prioritaria a nuestro "
                    "equipo para contactarte a la brevedad. Si es una urgencia vital, acude al "
                    "servicio de urgencias más cercano o llama al 131."
                )
            else:
                reply_text = (
                    "Gracias por tu mensaje. Nuestro equipo revisará tu solicitud y te contactará "
                    "a la brevedad."
                )

        if contact is not None and reply_text is not None:
            await self.messaging_service.send_service_window_text(
                db,
                tenant=tenant,
                contact=contact,
                appointment_id=appointment.id if appointment else None,
                idempotency_key=f"inbound_ack:{tenant.id}:{provider_msg_id}",
                body=reply_text,
                bypass_opt_out=(parsed.intent == "opt_out"),
            )

        return {
            "provider_message_id": provider_msg_id,
            "contact_id": contact.id if contact else None,
            "appointment_id": appointment.id if appointment else None,
            "appointment_status": appointment.status if appointment else None,
            "parsed_intent": parsed.intent,
            "parser_tier": parsed.parser_tier,
            "escalation_id": escalation_id,
            "duplicate": "false",
        }

    @staticmethod
    def _find_active_appointment(
        db: Session,
        *,
        tenant_id: str,
        contact_id: str,
    ) -> Appointment | None:
        """Find the patient's most relevant active upcoming appointment in this tenant."""
        # Prefer appointments awaiting confirmation (REMINDER_SENT) first, then earliest upcoming.
        reminder_sent = db.scalar(
            select(Appointment)
            .where(
                Appointment.tenant_id == tenant_id,
                Appointment.contact_id == contact_id,
                Appointment.status == AppointmentStatus.REMINDER_SENT.value,
            )
            .order_by(Appointment.scheduled_at.asc())
        )
        if reminder_sent is not None:
            return reminder_sent

        return db.scalar(
            select(Appointment)
            .where(
                Appointment.tenant_id == tenant_id,
                Appointment.contact_id == contact_id,
                Appointment.status.in_(_ACTIVE_APPOINTMENT_STATUSES),
            )
            .order_by(Appointment.scheduled_at.asc())
        )

    @staticmethod
    def _extract_message_content(msg: dict[str, Any]) -> tuple[str | None, str | None]:
        """Extract free-form text and/or Quick Reply button payload from a Meta message."""
        msg_type = msg.get("type")
        if msg_type == "text":
            return str(msg.get("text", {}).get("body") or ""), None
        if msg_type == "button":
            btn = msg.get("button") or {}
            return str(btn.get("text") or ""), str(btn.get("payload") or btn.get("text") or "")
        if msg_type == "interactive":
            interactive = msg.get("interactive") or {}
            btn_reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
            return str(btn_reply.get("title") or ""), str(btn_reply.get("id") or "")
        return None, None
