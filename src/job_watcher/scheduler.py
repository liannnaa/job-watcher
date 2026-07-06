from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.blocking import BlockingScheduler

from .runner import JobWatcher

LOGGER = logging.getLogger(__name__)


def run_scheduler(watcher: JobWatcher, interval_minutes: int, dry_run: bool = False) -> None:
    scheduler = BlockingScheduler()
    _configure_scheduler(scheduler, watcher, interval_minutes, dry_run=dry_run)
    LOGGER.info("Scheduler started", extra={"interval_minutes": interval_minutes, "dry_run": dry_run})
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        LOGGER.info("Scheduler stopped")


def start_scheduler(watcher: JobWatcher, interval_minutes: int, dry_run: bool = False) -> BackgroundScheduler:
    scheduler = BackgroundScheduler()
    _configure_scheduler(scheduler, watcher, interval_minutes, dry_run=dry_run)
    scheduler.start()
    LOGGER.info("Scheduler started in background", extra={"interval_minutes": interval_minutes, "dry_run": dry_run})
    return scheduler


def _configure_scheduler(scheduler, watcher: JobWatcher, interval_minutes: int, dry_run: bool) -> None:
    if not dry_run:
        watcher.record_next_scheduled_run(datetime.now(timezone.utc), interval_minutes)
    scheduler.add_job(
        _run_scheduled_scan,
        "interval",
        minutes=interval_minutes,
        args=[watcher, interval_minutes, dry_run],
        next_run_time=datetime.now(),
        max_instances=1,
        coalesce=True,
        id="job-watcher-scan",
    )


def _run_scheduled_scan(watcher: JobWatcher, interval_minutes: int, dry_run: bool) -> None:
    try:
        watcher.run_once(dry_run=dry_run)
    finally:
        if not dry_run:
            watcher.record_next_scheduled_run(
                datetime.now(timezone.utc) + timedelta(minutes=interval_minutes),
                interval_minutes,
            )
