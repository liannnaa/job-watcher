import sqlite3
from datetime import datetime, timezone

from job_watcher.health import HealthSnapshot
from job_watcher.health import HealthStore
from job_watcher.health import evaluate_health
from job_watcher.health import format_health_status


def test_health_store_round_trips_scan_state(tmp_path) -> None:
    store = HealthStore(tmp_path / "seen.sqlite3")

    store.mark_process_started(companies_total=2)
    store.record_scan_started(companies_total=2)
    store.record_scan_completed(
        success=True,
        companies_checked=2,
        companies_total=2,
        jobs_discovered=8,
        matching_jobs=3,
        new_jobs=1,
        warning_jobs=0,
        discord_notification_status="succeeded",
        scrape_failures="",
    )

    snapshot = store.read()

    assert snapshot.process_started_at
    assert snapshot.last_scan_completed_at
    assert snapshot.last_successful_scan_at
    assert snapshot.companies_checked == 2
    assert snapshot.companies_total == 2
    assert snapshot.jobs_discovered == 8
    assert snapshot.new_jobs == 1
    assert snapshot.consecutive_failures == 0
    assert snapshot.discord_notification_status == "succeeded"


def test_format_health_status_reports_healthy_snapshot() -> None:
    snapshot = HealthSnapshot(
        process_started_at="2026-07-16T10:00:00+00:00",
        last_scan_started_at="2026-07-16T11:00:00+00:00",
        last_scan_completed_at="2026-07-16T11:02:00+00:00",
        last_successful_scan_at="2026-07-16T11:02:00+00:00",
        next_scheduled_run_at="2026-07-16T12:00:00+00:00",
        scheduler_interval_minutes=60,
        companies_checked=18,
        companies_total=18,
        jobs_discovered=42,
        matching_jobs=3,
        new_jobs=3,
        warning_jobs=0,
        consecutive_failures=0,
        discord_notification_status="succeeded",
        host="bowie",
        version="a81d52f",
        updated_at="2026-07-16T11:02:00+00:00",
    )

    message = format_health_status(snapshot, now=datetime(2026, 7, 16, 11, 5, tzinfo=timezone.utc))

    assert message.startswith("✅ Job Watcher is healthy")
    assert "Process uptime: 1 hour" in message
    assert "Companies checked: 18/18" in message
    assert "New jobs found: 3" in message
    assert "Version: a81d52f" in message


def test_evaluate_health_flags_partial_or_stale_scans() -> None:
    snapshot = HealthSnapshot(
        process_started_at="2026-07-16T10:00:00+00:00",
        last_scan_started_at="2026-07-16T10:00:00+00:00",
        last_scan_completed_at="2026-07-16T10:02:00+00:00",
        last_successful_scan_at="2026-07-16T10:02:00+00:00",
        next_scheduled_run_at="2026-07-16T11:00:00+00:00",
        scheduler_interval_minutes=60,
        companies_checked=17,
        companies_total=18,
        consecutive_failures=1,
        scrape_failures="Other: TimeoutError: page timed out (https://other.example.com/careers)",
        discord_notification_status="failed",
        updated_at="2026-07-16T10:02:00+00:00",
    )

    check = evaluate_health(snapshot, now=datetime(2026, 7, 16, 12, 30, tzinfo=timezone.utc))

    assert not check.healthy
    assert "Only checked 17/18 companies" in check.reasons
    assert "Scrape failures: Other" in check.reasons
    assert "Last Discord notification attempt failed" in check.reasons
    assert "Next scheduled run is overdue" in check.reasons


def test_format_health_status_includes_scrape_failure_details() -> None:
    snapshot = HealthSnapshot(
        process_started_at="2026-07-16T10:00:00+00:00",
        last_scan_completed_at="2026-07-16T10:02:00+00:00",
        next_scheduled_run_at="2026-07-16T11:00:00+00:00",
        scheduler_interval_minutes=60,
        companies_checked=26,
        companies_total=27,
        consecutive_failures=1,
        scrape_failures="Paramount: TimeoutError: page timed out (https://careers.paramount.com/search/)",
        updated_at="2026-07-16T10:02:00+00:00",
    )

    message = format_health_status(snapshot, now=datetime(2026, 7, 16, 10, 5, tzinfo=timezone.utc))

    assert "Scrape failures: Paramount" in message
    assert "- Paramount: TimeoutError: page timed out" in message


def test_health_store_migrates_existing_database(tmp_path) -> None:
    database_path = tmp_path / "seen.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE watcher_health (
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
                discord_notification_status TEXT NOT NULL DEFAULT 'not attempted',
                host TEXT NOT NULL DEFAULT '',
                version TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """
        )

    store = HealthStore(database_path)
    store.record_scan_completed(
        success=False,
        companies_checked=0,
        companies_total=1,
        jobs_discovered=0,
        matching_jobs=0,
        new_jobs=0,
        warning_jobs=0,
        discord_notification_status="not attempted",
        error="failed",
        scrape_failures="Example: RuntimeError: failed (https://example.com)",
    )

    snapshot = store.read()

    assert "Example: RuntimeError: failed" in snapshot.scrape_failures
