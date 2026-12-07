"""Standalone daily scheduler (foreground). In the host project, register job.run with its scheduler."""

from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from .bootstrap import build_job, resolve_run_date
from .settings import Settings

log = logging.getLogger(__name__)


def run_scheduler(settings: Settings | None = None, *, run_now: bool = False) -> None:
    settings = settings or Settings()
    job = build_job(settings)
    tz = job.config.run.timezone

    def daily() -> None:
        try:
            job.run(resolve_run_date(job.config), trigger="scheduled")
        except Exception:  # keep the scheduler alive; next run retries
            log.exception("Scheduled run failed")

    if job.config.run.run_date:
        log.warning("config run.run_date is fixed at %s; set it to null for real daily dates", job.config.run.run_date)
    scheduler = BlockingScheduler(timezone=tz)
    scheduler.add_job(daily, CronTrigger(hour=settings.schedule_hour, minute=settings.schedule_minute, timezone=tz),
                      id="password_expiry_daily", max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    log.info("Scheduler started: daily at %02d:%02d %s (Ctrl+C to stop)", settings.schedule_hour,
             settings.schedule_minute, tz)
    if run_now:
        daily()
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Scheduler stopped")
