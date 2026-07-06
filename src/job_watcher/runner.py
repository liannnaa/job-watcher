from __future__ import annotations

import logging
from dataclasses import dataclass

from .alerts import AlertManager
from .config import AppConfig
from .filters import filter_jobs
from .health import HealthStore
from .models import Job
from .models import missing_job_fields
from .persistence import SeenJobsStore
from .scrapers import CareerScraper
from .scrapers import ScrapeFailure

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunSummary:
    scraped: int
    matched: int
    new: int
    warnings: int = 0
    companies_checked: int = 0
    companies_total: int = 0
    scrape_failures: str = ""


class JobWatcher:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.scraper = CareerScraper(config.scraping, config.rate_limit)
        self._store: SeenJobsStore | None = None
        self._health_store: HealthStore | None = None
        self._health_started = False
        self.alerts = AlertManager(config.alerts, timeout_seconds=config.scraping.timeout_seconds)

    def run_once(self, dry_run: bool = False) -> RunSummary:
        company_total = len(self.config.companies)
        scan_state = {
            "companies_checked": 0,
            "jobs_discovered": 0,
            "matching_jobs": 0,
            "new_jobs": 0,
            "warning_jobs": 0,
            "scrape_failures": "",
            "discord_status": _initial_discord_status(self.config),
        }
        LOGGER.info("Starting scan", extra={"dry_run": dry_run, "company_count": company_total})

        if not dry_run:
            self._ensure_health_started()
            self.health.record_scan_started(companies_total=company_total)

        try:
            return self._run_once_impl(dry_run=dry_run, company_total=company_total, scan_state=scan_state)
        except Exception as exc:
            if not dry_run:
                self.health.record_scan_completed(
                    success=False,
                    companies_checked=scan_state["companies_checked"],
                    companies_total=company_total,
                    jobs_discovered=scan_state["jobs_discovered"],
                    matching_jobs=scan_state["matching_jobs"],
                    new_jobs=scan_state["new_jobs"],
                    warning_jobs=scan_state["warning_jobs"],
                    discord_notification_status=scan_state["discord_status"],
                    scrape_failures=scan_state["scrape_failures"],
                    error=str(exc),
                )
            raise

    def _run_once_impl(self, *, dry_run: bool, company_total: int, scan_state: dict) -> RunSummary:
        results = self.scraper.scrape_all(self.config.companies)
        companies_checked = len(results)
        scan_state["companies_checked"] = companies_checked
        scan_state["scrape_failures"] = _format_scrape_failures(
            getattr(self.scraper, "last_failures", [])
        )
        scraped_jobs = [job for result in results for job in result.jobs]
        scan_state["jobs_discovered"] = len(scraped_jobs)
        candidate_jobs = filter_jobs(
            scraped_jobs,
            self.config.filters,
            include_description=False,
            include_location=False,
        )
        renderer_by_company = {result.company.name: result.renderer for result in results}
        hydrated_jobs = self.scraper.enrich_jobs(candidate_jobs, renderer_by_company)
        incomplete_jobs = [job for job in hydrated_jobs if missing_job_fields(job)]
        matching_jobs = filter_jobs(hydrated_jobs, self.config.filters)
        scan_state["matching_jobs"] = len(matching_jobs)
        scan_state["warning_jobs"] = len(incomplete_jobs)

        if dry_run:
            print(format_jobs(matching_jobs, heading="Matching jobs"))
            print(format_jobs(incomplete_jobs, heading="Jobs missing information"))
            LOGGER.info(
                "Dry run complete",
                extra={"matches": len(matching_jobs), "warnings": len(incomplete_jobs)},
            )
            return RunSummary(
                scraped=len(scraped_jobs),
                matched=len(matching_jobs),
                new=len(matching_jobs),
                warnings=len(incomplete_jobs),
                companies_checked=companies_checked,
                companies_total=company_total,
                scrape_failures=scan_state["scrape_failures"],
            )

        new_warning_jobs = self.store.get_unseen_warnings(incomplete_jobs)
        scan_state["warning_jobs"] = len(new_warning_jobs)
        if new_warning_jobs:
            warning_result = self.alerts.send(new_warning_jobs, warning=True)
            scan_state["discord_status"] = _combine_discord_status(
                scan_state["discord_status"],
                warning_result.channel_status("discord", enabled=self.config.alerts.discord.enabled),
            )
            if warning_result.succeeded:
                self.store.mark_warnings_seen(new_warning_jobs)
            else:
                LOGGER.error(
                    "No alert channel succeeded for missing-info warnings; leaving warnings unseen for retry",
                    extra={"count": len(new_warning_jobs)},
                )

        new_jobs = self.store.get_unseen(matching_jobs)
        if not new_jobs:
            LOGGER.info(
                "No new matching jobs found",
                extra={"matches": len(matching_jobs), "warnings": len(new_warning_jobs)},
            )
            summary = RunSummary(
                scraped=len(scraped_jobs),
                matched=len(matching_jobs),
                new=0,
                warnings=len(new_warning_jobs),
                companies_checked=companies_checked,
                companies_total=company_total,
                scrape_failures=scan_state["scrape_failures"],
            )
            self._record_health_completion(summary, scan_state["discord_status"])
            return summary

        scan_state["new_jobs"] = len(new_jobs)
        alert_result = self.alerts.send(new_jobs)
        scan_state["discord_status"] = _combine_discord_status(
            scan_state["discord_status"],
            alert_result.channel_status("discord", enabled=self.config.alerts.discord.enabled),
        )
        if alert_result.succeeded:
            self.store.mark_seen(new_jobs)
        else:
            LOGGER.error("No alert channel succeeded; leaving jobs unseen for retry", extra={"count": len(new_jobs)})

        LOGGER.info(
            "Scan complete",
            extra={
                "scraped": len(scraped_jobs),
                "matched": len(matching_jobs),
                "new": len(new_jobs),
                "warnings": len(new_warning_jobs),
            },
        )
        summary = RunSummary(
            scraped=len(scraped_jobs),
            matched=len(matching_jobs),
            new=len(new_jobs),
            warnings=len(new_warning_jobs),
            companies_checked=companies_checked,
            companies_total=company_total,
            scrape_failures=scan_state["scrape_failures"],
        )
        self._record_health_completion(summary, scan_state["discord_status"])
        return summary

    @property
    def store(self) -> SeenJobsStore:
        if self._store is None:
            self._store = SeenJobsStore(self.config.database_path)
        return self._store

    @property
    def health(self) -> HealthStore:
        if self._health_store is None:
            self._health_store = HealthStore(self.config.database_path)
        return self._health_store

    def record_next_scheduled_run(self, next_run_at, interval_minutes: int) -> None:
        self._ensure_health_started()
        self.health.record_next_scheduled_run(
            next_run_at=next_run_at,
            interval_minutes=interval_minutes,
        )

    def _ensure_health_started(self) -> None:
        if self._health_started:
            return
        self.health.mark_process_started(companies_total=len(self.config.companies))
        self._health_started = True

    def _record_health_completion(self, summary: RunSummary, discord_status: str) -> None:
        error = _health_error(summary, discord_status)
        self.health.record_scan_completed(
            success=not error,
            companies_checked=summary.companies_checked,
            companies_total=summary.companies_total,
            jobs_discovered=summary.scraped,
            matching_jobs=summary.matched,
            new_jobs=summary.new,
            warning_jobs=summary.warnings,
            discord_notification_status=discord_status,
            scrape_failures=summary.scrape_failures,
            error=error,
        )


def format_jobs(jobs: list[Job], heading: str = "Jobs") -> str:
    if not jobs:
        return f"{heading}: none"

    lines = [f"{heading}: {len(jobs)}"]
    for job in jobs:
        lines.append(f"- {job.title} | {job.company} | {job.location} | {job.url}")
    return "\n".join(lines)


def _initial_discord_status(config) -> str:
    return "not attempted" if config.alerts.discord.enabled else "disabled"


def _combine_discord_status(current: str, new: str) -> str:
    priority = {"disabled": 0, "not attempted": 1, "succeeded": 2, "failed": 3}
    return new if priority.get(new, 0) > priority.get(current, 0) else current


def _health_error(summary: RunSummary, discord_status: str) -> str:
    errors: list[str] = []
    if summary.companies_checked < summary.companies_total:
        if summary.scrape_failures:
            errors.append(
                f"Checked {summary.companies_checked}/{summary.companies_total} companies; "
                f"failures: {_summarize_scrape_failures(summary.scrape_failures)}"
            )
        else:
            errors.append(
                f"Checked {summary.companies_checked}/{summary.companies_total} companies; "
                "scrape failure details were unavailable"
            )
    if discord_status == "failed":
        errors.append("Discord notification failed")
    return "; ".join(errors)


def _format_scrape_failures(failures: list[ScrapeFailure]) -> str:
    lines = []
    for failure in failures:
        lines.append(f"{failure.company}: {failure.error} ({failure.url})")
    return "\n".join(lines)


def _summarize_scrape_failures(value: str) -> str:
    companies = []
    for line in value.splitlines():
        company = line.split(":", 1)[0].strip()
        if company:
            companies.append(company)
    return ", ".join(companies) or "unknown"
