from __future__ import annotations

import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from socket import gethostname
from typing import Any

from . import __version__


HEALTH_FIELDS = (
    "process_started_at",
    "last_scan_started_at",
    "last_scan_completed_at",
    "last_successful_scan_at",
    "next_scheduled_run_at",
    "scheduler_interval_minutes",
    "companies_checked",
    "companies_total",
    "jobs_discovered",
    "matching_jobs",
    "new_jobs",
    "warning_jobs",
    "consecutive_failures",
    "last_error",
    "scrape_failures",
    "discord_notification_status",
    "host",
    "version",
    "updated_at",
)


@dataclass(frozen=True)
class HealthSnapshot:
    process_started_at: str = ""
    last_scan_started_at: str = ""
    last_scan_completed_at: str = ""
    last_successful_scan_at: str = ""
    next_scheduled_run_at: str = ""
    scheduler_interval_minutes: int = 0
    companies_checked: int = 0
    companies_total: int = 0
    jobs_discovered: int = 0
    matching_jobs: int = 0
    new_jobs: int = 0
    warning_jobs: int = 0
    consecutive_failures: int = 0
    last_error: str = ""
    scrape_failures: str = ""
    discord_notification_status: str = "not attempted"
    host: str = ""
    version: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class HealthCheck:
    healthy: bool
    reasons: tuple[str, ...] = ()


class HealthStore:
    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def read(self) -> HealthSnapshot:
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT {', '.join(HEALTH_FIELDS)} FROM watcher_health WHERE id = 1"
            ).fetchone()
        if not row:
            return HealthSnapshot()
        values = dict(zip(HEALTH_FIELDS, row))
        return HealthSnapshot(
            **{
                key: int(value)
                if key
                in {
                    "scheduler_interval_minutes",
                    "companies_checked",
                    "companies_total",
                    "jobs_discovered",
                    "matching_jobs",
                    "new_jobs",
                    "warning_jobs",
                    "consecutive_failures",
                }
                else value or ""
                for key, value in values.items()
            }
        )

    def mark_process_started(self, *, companies_total: int) -> None:
        self._upsert(
            process_started_at=_utc_now().isoformat(),
            companies_total=companies_total,
            host=current_host(),
            version=current_version(),
        )

    def record_scan_started(self, *, companies_total: int) -> None:
        self._upsert(
            last_scan_started_at=_utc_now().isoformat(),
            companies_total=companies_total,
        )

    def record_scan_completed(
        self,
        *,
        success: bool,
        companies_checked: int,
        companies_total: int,
        jobs_discovered: int,
        matching_jobs: int,
        new_jobs: int,
        warning_jobs: int,
        discord_notification_status: str,
        error: str = "",
        scrape_failures: str = "",
    ) -> None:
        now = _utc_now().isoformat()
        snapshot = self.read()
        changes: dict[str, Any] = {
            "last_scan_completed_at": now,
            "companies_checked": companies_checked,
            "companies_total": companies_total,
            "jobs_discovered": jobs_discovered,
            "matching_jobs": matching_jobs,
            "new_jobs": new_jobs,
            "warning_jobs": warning_jobs,
            "discord_notification_status": discord_notification_status,
            "scrape_failures": scrape_failures,
        }
        if success:
            changes.update(
                last_successful_scan_at=now,
                consecutive_failures=0,
                last_error="",
            )
        else:
            changes.update(
                consecutive_failures=snapshot.consecutive_failures + 1,
                last_error=error or "Scan did not complete successfully",
            )
        self._upsert(**changes)

    def record_next_scheduled_run(self, *, next_run_at: datetime, interval_minutes: int) -> None:
        self._upsert(
            next_scheduled_run_at=_as_utc(next_run_at).isoformat(),
            scheduler_interval_minutes=interval_minutes,
        )

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS watcher_health (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    process_started_at TEXT NOT NULL DEFAULT '',
                    last_scan_started_at TEXT NOT NULL DEFAULT '',
                    last_scan_completed_at TEXT NOT NULL DEFAULT '',
                    last_successful_scan_at TEXT NOT NULL DEFAULT '',
                    next_scheduled_run_at TEXT NOT NULL DEFAULT '',
                    scheduler_interval_minutes INTEGER NOT NULL DEFAULT 0,
                    companies_checked INTEGER NOT NULL DEFAULT 0,
                    companies_total INTEGER NOT NULL DEFAULT 0,
                    jobs_discovered INTEGER NOT NULL DEFAULT 0,
                    matching_jobs INTEGER NOT NULL DEFAULT 0,
                    new_jobs INTEGER NOT NULL DEFAULT 0,
                    warning_jobs INTEGER NOT NULL DEFAULT 0,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    scrape_failures TEXT NOT NULL DEFAULT '',
                    discord_notification_status TEXT NOT NULL DEFAULT 'not attempted',
                    host TEXT NOT NULL DEFAULT '',
                    version TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            self._ensure_columns(connection)

    def _ensure_columns(self, connection: sqlite3.Connection) -> None:
        existing = {
            row[1]
            for row in connection.execute("PRAGMA table_info(watcher_health)").fetchall()
        }
        if "scrape_failures" not in existing:
            connection.execute(
                "ALTER TABLE watcher_health ADD COLUMN scrape_failures TEXT NOT NULL DEFAULT ''"
            )

    def _upsert(self, **changes: Any) -> None:
        now = _utc_now().isoformat()
        snapshot = self.read()
        row = {field: getattr(snapshot, field) for field in HEALTH_FIELDS}
        row.update(changes)
        row["updated_at"] = now

        fields = ", ".join(HEALTH_FIELDS)
        placeholders = ", ".join("?" for _ in HEALTH_FIELDS)
        updates = ", ".join(f"{field} = excluded.{field}" for field in HEALTH_FIELDS)
        values = [row[field] for field in HEALTH_FIELDS]
        with self._connect() as connection:
            connection.execute(
                f"""
                INSERT INTO watcher_health (id, {fields})
                VALUES (1, {placeholders})
                ON CONFLICT(id) DO UPDATE SET {updates}
                """,
                values,
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database_path)


def evaluate_health(snapshot: HealthSnapshot, now: datetime | None = None) -> HealthCheck:
    now = _as_utc(now or _utc_now())
    reasons: list[str] = []

    if not snapshot.updated_at:
        reasons.append("No health record has been written yet")
        return HealthCheck(healthy=False, reasons=tuple(reasons))

    if not snapshot.process_started_at:
        reasons.append("Process start time is unknown")
    if not snapshot.last_scan_completed_at:
        reasons.append("No scan has completed yet")
    if not snapshot.last_successful_scan_at:
        reasons.append("No successful scan has completed yet")
    if snapshot.consecutive_failures:
        reasons.append(f"Consecutive failures: {snapshot.consecutive_failures}")
    if snapshot.companies_total and snapshot.companies_checked < snapshot.companies_total:
        reasons.append(f"Only checked {snapshot.companies_checked}/{snapshot.companies_total} companies")
    if snapshot.scrape_failures:
        reasons.append("Scrape failures: " + _scrape_failure_names(snapshot.scrape_failures))
    if snapshot.discord_notification_status == "failed":
        reasons.append("Last Discord notification attempt failed")
    if _is_next_run_overdue(snapshot, now):
        reasons.append("Next scheduled run is overdue")

    return HealthCheck(healthy=not reasons, reasons=tuple(reasons))


def format_health_status(snapshot: HealthSnapshot, now: datetime | None = None) -> str:
    now = _as_utc(now or _utc_now())
    check = evaluate_health(snapshot, now)
    heading = "✅ Job Watcher is healthy" if check.healthy else "⚠️ Job Watcher needs attention"
    lines = [heading]
    if check.reasons:
        lines.append("Attention: " + "; ".join(check.reasons))
    lines.extend(
        [
            "",
            f"Process uptime: {_format_uptime(snapshot.process_started_at, now)}",
            f"Last scan started: {_format_time(snapshot.last_scan_started_at)}",
            f"Last scan completed: {_format_time(snapshot.last_scan_completed_at)}",
            f"Last successful scan: {_format_time(snapshot.last_successful_scan_at)}",
            f"Next scan: {_format_time(snapshot.next_scheduled_run_at)}",
            f"Companies checked: {snapshot.companies_checked}/{snapshot.companies_total}",
            f"Jobs discovered: {snapshot.jobs_discovered}",
            f"Matching jobs: {snapshot.matching_jobs}",
            f"New jobs found: {snapshot.new_jobs}",
            f"Missing-info warnings: {snapshot.warning_jobs}",
            f"Consecutive failures: {snapshot.consecutive_failures}",
            f"Scrape failures: {_format_scrape_failures(snapshot.scrape_failures)}",
            f"Discord notification status: {snapshot.discord_notification_status or 'unknown'}",
            f"Last error: {snapshot.last_error or 'none'}",
            f"Host: {snapshot.host or 'unknown'}",
            f"Version: {snapshot.version or 'unknown'}",
        ]
    )
    return "\n".join(lines)


def current_host() -> str:
    return gethostname().split(".", 1)[0]


def _scrape_failure_names(value: str) -> str:
    names = []
    for line in value.splitlines():
        name = line.split(":", 1)[0].strip()
        if name:
            names.append(name)
    return ", ".join(names) or "unknown"


def _format_scrape_failures(value: str) -> str:
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    if not lines:
        return "none"
    return "\n" + "\n".join(f"- {line}" for line in lines)


def current_version() -> str:
    repo_root = Path(__file__).resolve().parents[2]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return __version__
    return result.stdout.strip() or __version__


def _is_next_run_overdue(snapshot: HealthSnapshot, now: datetime) -> bool:
    next_run = _parse_dt(snapshot.next_scheduled_run_at)
    if not next_run:
        return False
    grace = timedelta(minutes=max(5, snapshot.scheduler_interval_minutes or 0))
    return now > next_run + grace


def _format_uptime(started_at: str, now: datetime) -> str:
    started = _parse_dt(started_at)
    if not started:
        return "unknown"
    delta = max(timedelta(0), now - started)
    days = delta.days
    hours = delta.seconds // 3600
    minutes = (delta.seconds % 3600) // 60
    pieces: list[str] = []
    if days:
        pieces.append(f"{days} day{'s' if days != 1 else ''}")
    if hours:
        pieces.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if not pieces:
        pieces.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    return ", ".join(pieces)


def _format_time(value: str) -> str:
    parsed = _parse_dt(value)
    if not parsed:
        return "unknown"
    local = parsed.astimezone()
    return local.strftime("%b %-d, %-I:%M %p")


def _parse_dt(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return _as_utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
