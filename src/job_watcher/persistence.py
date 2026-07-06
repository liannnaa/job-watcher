from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .models import Job

LOGGER = logging.getLogger(__name__)


class SeenJobsStore:
    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def get_unseen(self, jobs: list[Job]) -> list[Job]:
        if not jobs:
            return []
        with self._connect() as connection:
            existing = {
                row[0]
                for row in connection.execute(
                    f"SELECT job_key FROM seen_jobs WHERE job_key IN ({','.join('?' for _ in jobs)})",
                    [job.stable_key for job in jobs],
                )
            }
        return [job for job in jobs if job.stable_key not in existing]

    def mark_seen(self, jobs: list[Job]) -> None:
        if not jobs:
            return
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            (job.stable_key, job.company, job.title, job.location, job.url, job.source_url, now)
            for job in jobs
        ]
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT OR IGNORE INTO seen_jobs (
                    job_key, company, title, location, url, source_url, first_seen_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        LOGGER.info("Marked jobs as seen", extra={"count": len(rows)})

    def get_unseen_warnings(self, jobs: list[Job]) -> list[Job]:
        if not jobs:
            return []
        with self._connect() as connection:
            existing = {
                row[0]
                for row in connection.execute(
                    f"SELECT warning_key FROM seen_job_warnings WHERE warning_key IN ({','.join('?' for _ in jobs)})",
                    [job.warning_key for job in jobs],
                )
            }
        return [job for job in jobs if job.warning_key not in existing]

    def mark_warnings_seen(self, jobs: list[Job]) -> None:
        if not jobs:
            return
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            (job.warning_key, job.company, job.title, job.location, job.url, job.source_url, now)
            for job in jobs
        ]
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT OR IGNORE INTO seen_job_warnings (
                    warning_key, company, title, location, url, source_url, first_seen_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        LOGGER.info("Marked job warnings as seen", extra={"count": len(rows)})

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_jobs (
                    job_key TEXT PRIMARY KEY,
                    company TEXT NOT NULL,
                    title TEXT NOT NULL,
                    location TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_seen_jobs_company
                ON seen_jobs (company)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_job_warnings (
                    warning_key TEXT PRIMARY KEY,
                    company TEXT NOT NULL,
                    title TEXT NOT NULL,
                    location TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_seen_job_warnings_company
                ON seen_job_warnings (company)
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database_path)
