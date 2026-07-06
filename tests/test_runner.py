from __future__ import annotations

from job_watcher.alerts import AlertResult
from job_watcher.config import AlertChannelConfig, AlertsConfig, AppConfig, CompanyConfig, FilterConfig
from job_watcher.health import HealthStore
from job_watcher.models import Job
from job_watcher.runner import JobWatcher
from job_watcher.scrapers import ScrapeFailure
from job_watcher.scrapers import ScrapeResult


class FakeAlerts:
    def __init__(self, result: AlertResult | None = None) -> None:
        self.matching_jobs: list[Job] = []
        self.warning_jobs: list[Job] = []
        self.result = result or AlertResult(attempted=True, succeeded=True)

    def send(self, jobs: list[Job], *, warning: bool = False) -> AlertResult:
        if warning:
            self.warning_jobs.extend(jobs)
        else:
            self.matching_jobs.extend(jobs)
        return self.result


def test_dry_run_does_not_create_database(tmp_path, capsys) -> None:
    database_path = tmp_path / "seen.sqlite3"
    company = CompanyConfig(name="Example", careers_url="https://example.com/careers")
    config = AppConfig(
        companies=(company,),
        filters=FilterConfig(
            title_include=("Software Engineer",),
            location_always_allow=("Remote",),
        ),
        database_path=str(database_path),
    )
    watcher = JobWatcher(config)
    job = Job(
        title="Software Engineer",
        company="Example",
        location="Remote",
        url="https://example.com/jobs/1",
    )
    watcher.scraper.scrape_all = lambda companies: [ScrapeResult(company=company, jobs=[job], renderer="static")]

    summary = watcher.run_once(dry_run=True)

    assert summary.matched == 1
    assert not database_path.exists()
    assert "Software Engineer" in capsys.readouterr().out


def test_runner_hydrates_descriptions_before_final_filter(tmp_path, capsys) -> None:
    company = CompanyConfig(name="Disney", careers_url="https://www.disneycareers.com/search")
    config = AppConfig(
        companies=(company,),
        filters=FilterConfig(
            title_include=("Software Engineer",),
            description_exclude=("minimum 3 years", "minimum of 3 years"),
            location_always_allow=("Glendale",),
        ),
        database_path=str(tmp_path / "seen.sqlite3"),
    )
    watcher = JobWatcher(config)
    listing_job = Job(
        title="Software Engineer",
        company="Disney",
        location="Glendale, California, United States",
        url="https://www.disneycareers.com/en/job/orlando/software-engineer/391/97150849776",
        description="Software Engineer Glendale",
        source_url=company.careers_url,
    )
    hydrated_job = Job(
        title=listing_job.title,
        company=listing_job.company,
        location=listing_job.location,
        url=listing_job.url,
        description="Required Qualifications: Minimum 3 years of related work experience.",
        source_url=listing_job.source_url,
    )
    watcher.scraper.scrape_all = lambda companies: [ScrapeResult(company=company, jobs=[listing_job], renderer="static")]
    watcher.scraper.enrich_jobs = lambda jobs, renderers: [hydrated_job]

    summary = watcher.run_once(dry_run=True)

    assert summary.matched == 0
    assert "Matching jobs: none" in capsys.readouterr().out


def test_runner_hydrates_missing_location_before_final_filter(tmp_path, capsys) -> None:
    company = CompanyConfig(name="Pinterest", careers_url="https://www.pinterestcareers.com/jobs")
    config = AppConfig(
        companies=(company,),
        filters=FilterConfig(
            title_include=("Software Engineer",),
            location_allow=("Remote",),
        ),
        database_path=str(tmp_path / "seen.sqlite3"),
    )
    watcher = JobWatcher(config)
    listing_job = Job(
        title="Software Engineer II, Big Data, tvScientific",
        company="Pinterest",
        location="Unknown",
        url="https://www.pinterestcareers.com/jobs/7782546/software-engineer-ii-big-data-tvscientific/",
        description="Software Engineer II, Big Data, tvScientific",
        source_url=company.careers_url,
    )
    hydrated_job = Job(
        title=listing_job.title,
        company=listing_job.company,
        location="San Francisco / Remote",
        url=listing_job.url,
        description="Build reliable data infrastructure.",
        source_url=listing_job.source_url,
    )
    watcher.scraper.scrape_all = lambda companies: [ScrapeResult(company=company, jobs=[listing_job], renderer="static")]
    watcher.scraper.enrich_jobs = lambda jobs, renderers: [hydrated_job]

    summary = watcher.run_once(dry_run=True)

    assert summary.matched == 1
    assert summary.warnings == 0
    assert "Software Engineer II, Big Data" in capsys.readouterr().out


def test_runner_rejects_blocked_location_after_hydration_without_warning(tmp_path, capsys) -> None:
    company = CompanyConfig(name="Figma", careers_url="https://www.figma.com/careers")
    config = AppConfig(
        companies=(company,),
        filters=FilterConfig(
            title_include=("Software Engineer",),
            location_allow=("Remote", "Los Angeles"),
            location_block=("London", "United Kingdom", "England"),
        ),
        database_path=str(tmp_path / "seen.sqlite3"),
    )
    watcher = JobWatcher(config)
    listing_job = Job(
        title="Software Engineer, Production Engineering (London, United Kingdom)",
        company="Figma",
        location="Unknown",
        url="https://boards.greenhouse.io/figma/jobs/5781928004?gh_jid=5781928004",
        description="Software Engineer, Production Engineering",
        source_url=company.careers_url,
    )
    hydrated_job = Job(
        title=listing_job.title,
        company=listing_job.company,
        location="London, England",
        url=listing_job.url,
        description="Have 5+ years of experience operating infrastructure components.",
        source_url=listing_job.source_url,
    )
    watcher.scraper.scrape_all = lambda companies: [ScrapeResult(company=company, jobs=[listing_job], renderer="static")]
    watcher.scraper.enrich_jobs = lambda jobs, renderers: [hydrated_job]

    summary = watcher.run_once(dry_run=True)

    assert summary.matched == 0
    assert summary.warnings == 0
    output = capsys.readouterr().out
    assert "Matching jobs: none" in output
    assert "Jobs missing information: none" in output


def test_runner_sends_warning_for_new_incomplete_job_once(tmp_path) -> None:
    company = CompanyConfig(name="Pinterest", careers_url="https://www.pinterestcareers.com/jobs")
    config = AppConfig(
        companies=(company,),
        filters=FilterConfig(
            title_include=("Software Engineer",),
            location_allow=("Remote",),
        ),
        database_path=str(tmp_path / "seen.sqlite3"),
    )
    watcher = JobWatcher(config)
    fake_alerts = FakeAlerts()
    watcher.alerts = fake_alerts
    incomplete_job = Job(
        title="Software Engineer II, Big Data, tvScientific",
        company="Pinterest",
        location="Unknown",
        url="https://www.pinterestcareers.com/jobs/7782546/software-engineer-ii-big-data-tvscientific/",
        description="Software Engineer II, Big Data, tvScientific",
        source_url=company.careers_url,
    )
    watcher.scraper.scrape_all = lambda companies: [
        ScrapeResult(company=company, jobs=[incomplete_job], renderer="static")
    ]
    watcher.scraper.enrich_jobs = lambda jobs, renderers: jobs

    first_summary = watcher.run_once()
    second_summary = watcher.run_once()

    assert first_summary.matched == 0
    assert first_summary.warnings == 1
    assert second_summary.warnings == 0
    assert fake_alerts.warning_jobs == [incomplete_job]
    assert fake_alerts.matching_jobs == []


def test_runner_records_successful_health_snapshot(tmp_path) -> None:
    database_path = tmp_path / "seen.sqlite3"
    company = CompanyConfig(name="Example", careers_url="https://example.com/careers")
    config = AppConfig(
        companies=(company,),
        filters=FilterConfig(
            title_include=("Software Engineer",),
            location_always_allow=("Remote",),
        ),
        database_path=str(database_path),
    )
    watcher = JobWatcher(config)
    watcher.alerts = FakeAlerts()
    job = Job(
        title="Software Engineer",
        company="Example",
        location="Remote",
        url="https://example.com/jobs/1",
        source_url=company.careers_url,
    )
    watcher.scraper.scrape_all = lambda companies: [ScrapeResult(company=company, jobs=[job], renderer="static")]
    watcher.scraper.enrich_jobs = lambda jobs, renderers: jobs

    summary = watcher.run_once()
    snapshot = HealthStore(database_path).read()

    assert summary.new == 1
    assert snapshot.last_successful_scan_at
    assert snapshot.companies_checked == 1
    assert snapshot.companies_total == 1
    assert snapshot.jobs_discovered == 1
    assert snapshot.new_jobs == 1
    assert snapshot.consecutive_failures == 0
    assert snapshot.discord_notification_status == "disabled"


def test_runner_records_partial_company_scrape_as_health_failure(tmp_path) -> None:
    database_path = tmp_path / "seen.sqlite3"
    first = CompanyConfig(name="Example", careers_url="https://example.com/careers")
    second = CompanyConfig(name="Other", careers_url="https://other.example.com/careers")
    config = AppConfig(
        companies=(first, second),
        filters=FilterConfig(title_include=("Software Engineer",)),
        database_path=str(database_path),
    )
    watcher = JobWatcher(config)
    watcher.scraper.last_failures = [
        ScrapeFailure(
            company="Other",
            url=second.careers_url,
            error="TimeoutError: page timed out",
        )
    ]
    watcher.scraper.scrape_all = lambda companies: [ScrapeResult(company=first, jobs=[], renderer="static")]
    watcher.scraper.enrich_jobs = lambda jobs, renderers: jobs

    summary = watcher.run_once()
    snapshot = HealthStore(database_path).read()

    assert summary.companies_checked == 1
    assert summary.companies_total == 2
    assert snapshot.last_successful_scan_at == ""
    assert snapshot.consecutive_failures == 1
    assert "Checked 1/2 companies" in snapshot.last_error
    assert "Other: TimeoutError: page timed out" in snapshot.scrape_failures
    assert "failures: Other" in snapshot.last_error


def test_runner_records_discord_delivery_failure_in_health(tmp_path) -> None:
    database_path = tmp_path / "seen.sqlite3"
    company = CompanyConfig(name="Example", careers_url="https://example.com/careers")
    config = AppConfig(
        companies=(company,),
        filters=FilterConfig(
            title_include=("Software Engineer",),
            location_always_allow=("Remote",),
        ),
        alerts=AlertsConfig(discord=AlertChannelConfig(enabled=True, webhook_url_env="DISCORD_WEBHOOK_URL")),
        database_path=str(database_path),
    )
    watcher = JobWatcher(config)
    watcher.alerts = FakeAlerts(AlertResult(attempted=True, succeeded=False, channels={"discord": False}))
    job = Job(
        title="Software Engineer",
        company="Example",
        location="Remote",
        url="https://example.com/jobs/1",
        source_url=company.careers_url,
    )
    watcher.scraper.scrape_all = lambda companies: [ScrapeResult(company=company, jobs=[job], renderer="static")]
    watcher.scraper.enrich_jobs = lambda jobs, renderers: jobs

    watcher.run_once()
    snapshot = HealthStore(database_path).read()

    assert snapshot.last_successful_scan_at == ""
    assert snapshot.discord_notification_status == "failed"
    assert "Discord notification failed" in snapshot.last_error
