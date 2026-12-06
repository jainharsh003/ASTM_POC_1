"""Standalone daily scheduler for the POC. In the host project, register run_once with its own scheduler instead."""

from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from .bootstrap import build_service, today_in
from .engine import AutomationEngine
from .reporting import format_short_summary
from .settings import Settings

log = logging.getLogger(__name__)


def run_scheduler(settings: Settings | None = None, *, run_now: bool = False) -> None:
    settings = settings or Settings()

    def job() -> None:
        try:
            engine = AutomationEngine(build_service(settings))
            result = engine.cycle(today_in(settings.timezone), trigger="scheduled")
            log.info("%s (IAM-completed tickets synced: %d)", format_short_summary(result.report), result.completed)
        except Exception:  # keep the scheduler alive; next run retries
            log.exception("Scheduled password-expiry run failed")

    scheduler = BlockingScheduler(timezone=settings.timezone)
    scheduler.add_job(
        job,
        CronTrigger(hour=settings.schedule_hour, minute=settings.schedule_minute, timezone=settings.timezone),
        id="password_expiry_daily",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    log.info(
        "Scheduler started: daily at %02d:%02d %s (Ctrl+C to stop)",
        settings.schedule_hour,
        settings.schedule_minute,
        settings.timezone,
    )
    if run_now:
        job()
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Scheduler stopped")
