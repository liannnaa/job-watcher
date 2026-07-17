from job_watcher.config import FilterConfig
from job_watcher.filters import evaluate_job
from job_watcher.models import Job


FILTERS = FilterConfig(
    title_include=("Software Engineer", "Backend Engineer"),
    title_exclude=("Senior", "Intern"),
    description_exclude=("5+ years", "minimum 3 years", "minimum of 3 years", "minimum of 4 years"),
    location_always_allow=("Remote - Example Country", "Allowed City"),
    location_allow=("Remote", "Allowed City", "Nearby City"),
    location_block=("Blocked Country", "Blocked City"),
)


def test_accepts_matching_job() -> None:
    job = Job(
        title="Software Engineer, Backend",
        company="Example",
        location="Allowed City, Example Region",
        url="https://example.com/jobs/1",
        description="Build APIs for customer products.",
    )

    assert evaluate_job(job, FILTERS).accepted


def test_title_include_uses_phrase_boundary() -> None:
    filters = FilterConfig(
        title_include=("Product Engineer",),
        location_always_allow=("Remote",),
    )
    category = Job(
        title="Product Engineering",
        company="Example Careers",
        location="Unknown",
        url="https://example.com/careers",
    )
    job = Job(
        title="Product Engineer",
        company="Example",
        location="Remote",
        url="https://example.com/jobs/1",
    )

    assert not evaluate_job(category, filters, include_location=False).accepted
    assert evaluate_job(job, filters).accepted


def test_rejects_negative_title() -> None:
    job = Job(
        title="Senior Software Engineer",
        company="Example",
        location="Allowed City, Example Region",
        url="https://example.com/jobs/1",
    )

    decision = evaluate_job(job, FILTERS)

    assert not decision.accepted
    assert "title matched negative keyword" in decision.reasons


def test_rejects_description_experience_requirement() -> None:
    job = Job(
        title="Backend Engineer",
        company="Example",
        location="Remote",
        url="https://example.com/jobs/1",
        description="Requires 5+ years building distributed systems.",
    )

    decision = evaluate_job(job, FILTERS)

    assert not decision.accepted
    assert "description matched negative keyword" in decision.reasons


def test_rejects_minimum_three_years_description_variants() -> None:
    jobs = [
        Job(
            title="Software Engineer",
            company="Example",
            location="Remote",
            url="https://example.com/jobs/1",
            description="Minimum 3 years of related work experience.",
        ),
        Job(
            title="Software Engineer",
            company="Example",
            location="Remote",
            url="https://example.com/jobs/2",
            description="Minimum of 3 years of related work experience.",
        ),
    ]

    assert all(not evaluate_job(job, FILTERS).accepted for job in jobs)


def test_rejects_blocked_location_when_not_always_allowed() -> None:
    job = Job(
        title="Software Engineer",
        company="Example",
        location="Blocked City, Blocked Country",
        url="https://example.com/jobs/1",
    )

    decision = evaluate_job(job, FILTERS)

    assert not decision.accepted
    assert "location did not pass allow/block rules" in decision.reasons


def test_always_allow_location_wins() -> None:
    job = Job(
        title="Software Engineer",
        company="Example",
        location="Remote - Example Country",
        url="https://example.com/jobs/1",
    )

    assert evaluate_job(job, FILTERS).accepted
