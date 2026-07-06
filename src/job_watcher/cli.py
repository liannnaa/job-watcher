from __future__ import annotations

import argparse
import logging

from .config import load_config
from .logging_config import configure_logging

LOGGER = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Monitor career pages for new matching jobs.")
    parser.add_argument("--config", default="config.yaml", help="Path to your local config.yaml")
    parser.add_argument("--database", help="Override SQLite database path from local config.yaml")
    parser.add_argument("--dry-run", action="store_true", help="Print matches without alerting or updating SQLite")
    parser.add_argument("--schedule", action="store_true", help="Run continuously on the configured interval")
    parser.add_argument("--once", action="store_true", help="Run a single scan and exit")
    parser.add_argument("--discord-bot", action="store_true", help="Run the Discord /health bot")
    parser.add_argument("--health", action="store_true", help="Print the latest persisted health snapshot and exit")
    parser.add_argument("--interval-minutes", type=int, help="Override scheduler interval in minutes")
    parser.add_argument("--log-level", help="Override log level from local config.yaml")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config(args.config)

    if args.database:
        config = _replace_dataclass(config, database_path=args.database)
    if args.log_level:
        config = _replace_dataclass(config, log_level=args.log_level)

    configure_logging(config.log_level)

    if args.health:
        from .health import HealthStore, format_health_status

        print(format_health_status(HealthStore(config.database_path).read()))
        return 0

    if args.schedule and args.once:
        LOGGER.error("Use either --schedule or --once, not both")
        return 2

    if args.discord_bot and args.once:
        LOGGER.error("Use either --discord-bot or --once, not both")
        return 2

    if args.discord_bot:
        from .discord_bot import run_discord_health_bot

        if args.schedule:
            from .runner import JobWatcher
            from .scheduler import start_scheduler

            watcher = JobWatcher(config)
            interval = args.interval_minutes or config.scheduler.interval_minutes
            scheduler = start_scheduler(watcher, interval, dry_run=args.dry_run)
            try:
                run_discord_health_bot(config)
            finally:
                scheduler.shutdown(wait=False)
            return 0

        run_discord_health_bot(config)
        return 0

    from .runner import JobWatcher

    watcher = JobWatcher(config)

    if args.schedule:
        from .scheduler import run_scheduler

        interval = args.interval_minutes or config.scheduler.interval_minutes
        run_scheduler(watcher, interval, dry_run=args.dry_run)
        return 0

    summary = watcher.run_once(dry_run=args.dry_run)
    LOGGER.info("Finished", extra=summary.__dict__)
    return 0


def _replace_dataclass(instance, **changes):
    from dataclasses import replace

    return replace(instance, **changes)
