"""Tests for T-24h reminder scheduler: timezone, quiet hours (21:00-08:00), opt-out, idempotency."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from omni_care_notify.channels.factory import ChannelFactory
from omni_care_notify.channels.mock import mock_outbox
from omni_care_notify.config import Settings
from omni_care_notify.core.security import SecretBox
from omni_care_notify.db.base import get_session_factory
from omni_care_notify.db.models import Appointment, AppointmentStatus, PatientContact
from omni_care_notify.scheduler.jobs import run_t24h_reminder_scan
from omni_care_notify.services.messaging import MessagingService
from tests.conftest import TenantFixture


@pytest.mark.asyncio
async def test_t24h_reminder_respects_quiet_hours_and_is_idempotent(
    client: TestClient,
    test_settings: Settings,
    tenant_a: TenantFixture,
) -> None:
    tz = ZoneInfo("America/Santiago")
    # Schedule appointment for 2026-06-11 10:00 America/Santiago
    appt_local = datetime(2026, 6, 11, 10, 0, tzinfo=tz)

    created = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Carlos Muñoz", "phone": "9 7654 3210"},
            "professional_name": "Klga. Francisca Silva",
            "modality": "in_clinic",
            "location_label": "Sucursal Providencia · Box 3",
            "scheduled_at": appt_local.isoformat(),
            "send_booking_confirmation": False,
        },
    )
    assert created.status_code == 201
    appt_id = created.json()["id"]

    # Also create an opted-out patient appointment in the same window
    created_optout = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Paciente Baja", "phone": "9 3333 4444"},
            "professional_name": "Klga. Francisca Silva",
            "modality": "in_clinic",
            "location_label": "Sucursal Providencia · Box 1",
            "scheduled_at": appt_local.isoformat(),
            "send_booking_confirmation": False,
        },
    )
    assert created_optout.status_code == 201

    secret_box = SecretBox(test_settings.fernet_encryption_key)
    messaging = MessagingService(
        settings=test_settings,
        channel_factory=ChannelFactory(settings=test_settings, secret_box=secret_box),
    )

    session = get_session_factory()()
    try:
        optout_contact = session.query(PatientContact).filter_by(phone_e164="+56933334444").one()
        optout_contact.opted_out = True
        session.commit()

        # 1. Run at 22:30 America/Santiago (inside quiet hours 21:00-08:00) -> MUST NOT SEND
        quiet_night = datetime(2026, 6, 10, 22, 30, tzinfo=tz)
        stats_quiet = await run_t24h_reminder_scan(
            session,
            settings=test_settings,
            messaging_service=messaging,
            now_utc=quiet_night,
        )
        assert stats_quiet.tenants_skipped_quiet_hours == 1
        assert stats_quiet.reminders_sent == 0
        assert len(mock_outbox.list_entries()) == 0

        # 2. Run at 06:15 America/Santiago (still inside quiet hours) -> MUST NOT SEND
        quiet_morning = datetime(2026, 6, 11, 6, 15, tzinfo=tz)
        stats_early = await run_t24h_reminder_scan(
            session,
            settings=test_settings,
            messaging_service=messaging,
            now_utc=quiet_morning,
        )
        assert stats_early.tenants_skipped_quiet_hours == 1
        assert stats_early.reminders_sent == 0

        # 3. Run at 10:30 America/Santiago the day before (T-23.5h, active hours) -> SENDS ONCE
        active_day = appt_local - timedelta(hours=23, minutes=30)
        stats_active = await run_t24h_reminder_scan(
            session,
            settings=test_settings,
            messaging_service=messaging,
            now_utc=active_day,
        )
        assert stats_active.reminders_sent == 1
        assert stats_active.reminders_skipped_opted_out == 1

        entries = mock_outbox.list_entries()
        assert len(entries) == 1
        assert entries[0].template_name == "appointment_reminder_24h"
        assert entries[0].quick_reply_payloads == ["CONFIRMAR", "REAGENDAR"]

        appt = session.get(Appointment, appt_id)
        assert appt is not None
        assert appt.status == AppointmentStatus.REMINDER_SENT.value

        # 4. Rollback status + second scan: DB idempotency still prevents duplicate sends
        appt.status = AppointmentStatus.BOOKED.value
        session.commit()

        stats_replay = await run_t24h_reminder_scan(
            session,
            settings=test_settings,
            messaging_service=messaging,
            now_utc=active_day,
        )
        assert stats_replay.reminders_sent == 0
        assert stats_replay.reminders_replayed == 1
        assert stats_replay.reminders_skipped_opted_out == 1
        assert len(mock_outbox.list_entries()) == 1

        # Opted-out appointment must NEVER be falsely marked REMINDER_SENT
        optout_appt = session.get(Appointment, created_optout.json()["id"])
        assert optout_appt is not None
        assert optout_appt.status == AppointmentStatus.BOOKED.value
    finally:
        session.close()
