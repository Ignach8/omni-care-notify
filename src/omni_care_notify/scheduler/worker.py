"""Standalone scheduler worker entrypoint for production & docker-compose."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal

from omni_care_notify.config import get_settings
from omni_care_notify.db.base import get_session_factory
from omni_care_notify.scheduler.jobs import create_async_scheduler

logger = logging.getLogger(__name__)


async def _serve_scheduler() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    session_factory = get_session_factory()
    scheduler = create_async_scheduler(session_factory=session_factory, settings=settings)
    scheduler.start()
    logger.info(
        "omni-care-notify scheduler worker started (interval=%s min, channel_mode=%s).",
        settings.reminder_scan_interval_minutes,
        settings.channel_mode,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    try:
        await stop_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        scheduler.shutdown(wait=False)
        logger.info("omni-care-notify scheduler worker stopped.")


def run_worker() -> None:
    """CLI entrypoint for `omni-care-scheduler`."""
    asyncio.run(_serve_scheduler())


if __name__ == "__main__":
    run_worker()
