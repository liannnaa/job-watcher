from job_watcher.models import Job
from job_watcher.persistence import SeenJobsStore


def test_seen_jobs_store_returns_only_unseen_jobs(tmp_path) -> None:
    store = SeenJobsStore(tmp_path / "seen.sqlite3")
    original = Job(
        title="Software Engineer",
        company="Example",
        location="Remote",
        url="https://example.com/jobs/1?utm_source=newsletter",
    )
    same_without_tracking = Job(
        title="Software Engineer",
        company="Example",
        location="Remote",
        url="https://example.com/jobs/1",
    )
    new_job = Job(
        title="Backend Engineer",
        company="Example",
        location="Remote",
        url="https://example.com/jobs/2",
    )

    store.mark_seen([original])

    assert store.get_unseen([same_without_tracking, new_job]) == [new_job]
