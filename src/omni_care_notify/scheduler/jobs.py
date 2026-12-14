"""T-24h appointment reminder scanner respecting tenant timezone and quiet hours."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, sessionmaker

from omni_care_notify.channels.factory import ChannelFactory
from omni_care_notify.config import Settings
from omni_care_notify.core.phi_guard import PHIViolationError
from omni_care_notify.core.security import SecretBox
from omni_care_notify.db.models import Appointment, AppointmentStatus, Tenant
from omni_care_notify.services.messaging import MessagingService

logger = logging.getLogger(__name__)


@dataclass
class ReminderScanStats:
    """Telemetry returned by a single T-24h reminder scan pass."""

    tenants_scanned: int = 0
    tenants_skipped_quiet_hours: int = 0
    appointments_checked: int = 0
    reminders_sent: int = 0
    reminders_replayed: int = 0
    reminders_skipped_opted_out: int = 0
    reminders_failed: int = 0


def is_within_quiet_hours(now_utc: datetime, tenant: Tenant) -> bool:
    """Return True if `now_utc` falls inside the tenant's configured local quiet hours.

    Default quiet hours are 21:00 -> 08:00 local time (America/Santiago), so notifications
    are never sent during nighttime rest hours.
    """
    local_hour = now_utc.astimezone(ZoneInfo(tenant.timezone)).hour
    start = tenant.quiet_hours_start
    end = tenant.quiet_hours_end

    if start == end:
        return False
    if start > end:
        # Overnight window, e.g., 21:00 -> 08:00
        return local_hour >= start or local_hour < end
    # Same-day window, e.g., 13:00 -> 15:00
    return start <= local_hour < end


async def run_t24h_reminder_scan(
    db: Session,
    *,
    settings: Settings,
    messaging_service: MessagingService,
    now_utc: datetime | None = None,
) -> ReminderScanStats:
    """Scan all active tenants for appointments ~24h ahead and dispatch reminders idempotently."""
    now = now_utc or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)

    lookahead_end = now + timedelta(hours=settings.reminder_lookahead_hours, minutes=15)
    stats = ReminderScanStats()

    tenants = list(db.scalars(select(Tenant).where(Tenant.active.is_(True))).all())
    for tenant in tenants:
        stats.tenants_scanned += 1
        if is_within_quiet_hours(now, tenant):
            stats.tenants_skipped_quiet_hours += 1
            logger.debug(
                "Skipping reminder scan for tenant=%s during quiet hours (%s:00-%s:00 %s).",
                tenant.slug,
                tenant.quiet_hours_start,
                tenant.quiet_hours_end,
                tenant.timezone,
            )
            continue

        appointments = list(
            db.scalars(
                select(Appointment)
                .options(joinedload(Appointment.contact))
                .where(
                    Appointment.tenant_id == tenant.id,
                    Appointment.status == AppointmentStatus.BOOKED.value,
                    Appointment.scheduled_at > now,
                    Appointment.scheduled_at <= lookahead_end,
                )
                .order_by(Appointment.scheduled_at.asc())
            ).all()
        )

        for appt in appointments:
            stats.appointments_checked += 1
            template = messaging_service.build_reminder_24h_template(
                tenant=tenant,
                appointment=appt,
                contact=appt.contact,
            )
            try:
                outcome = await messaging_service.send_idempotent_template(
                    db,
                    tenant=tenant,
                    appointment=appt,
                    contact=appt.contact,
                    idempotency_key=f"reminder_24h:{tenant.id}:{appt.id}",
                    template=template,
                    allow_fallback=True,
                )
            except PHIViolationError as exc:
                logger.error(
                    "Reminder blocked by PHI policy for tenant=%s appt=%s: %s",
                    tenant.slug,
                    appt.id,
                    exc,
                )
                stats.reminders_failed += 1
                continue

            if outcome.delivery_status == "SKIPPED_OPTED_OUT":
                stats.reminders_skipped_opted_out += 1
            elif outcome.idempotent_replay:
                stats.reminders_replayed += 1
                if (
                    appt.status == AppointmentStatus.BOOKED.value
                    and outcome.delivery_status not in {"BLOCKED_PHI", "FAILED"}
                ):
                    appt.status = AppointmentStatus.REMINDER_SENT.value
                    db.commit()
            elif outcome.sent:
                appt.status = AppointmentStatus.REMINDER_SENT.value
                db.commit()
                stats.reminders_sent += 1
            else:
                stats.reminders_failed += 1

    return stats


def create_async_scheduler(
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> AsyncIOScheduler:
    """Create an APScheduler AsyncIOScheduler wired to run T-24h reminder scans."""
    secret_box = SecretBox(settings.fernet_encryption_key)
    channel_factory = ChannelFactory(settings=settings, secret_box=secret_box)
    messaging_service = MessagingService(settings=settings, channel_factory=channel_factory)

    async def _scheduled_job() -> None:
        session = session_factory()
        try:
            stats = await run_t24h_reminder_scan(
                session,
                settings=settings,
                messaging_service=messaging_service,
            )
            if stats.reminders_sent > 0 or stats.reminders_failed > 0:
                logger.info("T-24h reminder scan complete: %s", stats)
        except Exception:
            logger.exception("Unhandled error during T-24h reminder scan.")
        finally:
            session.close()

    scheduler = AsyncIOScheduler(timezone=UTC)
    scheduler.add_job(
        _scheduled_job,
        trigger="interval",
        minutes=max(1, settings.reminder_scan_interval_minutes),
        id="t24h_reminder_scan",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )
    return scheduler
