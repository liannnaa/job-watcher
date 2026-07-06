from __future__ import annotations

import logging
import re

from .config import FilterConfig
from .models import FilterDecision, Job

LOGGER = logging.getLogger(__name__)


def filter_jobs(
    jobs: list[Job],
    config: FilterConfig,
    *,
    include_description: bool = True,
    include_location: bool = True,
) -> list[Job]:
    accepted: list[Job] = []
    for job in jobs:
        decision = evaluate_job(
            job,
            config,
            include_description=include_description,
            include_location=include_location,
        )
        if decision.accepted:
            accepted.append(job)
        else:
            LOGGER.debug(
                "Filtered job",
                extra={
                    "company": job.company,
                    "title": job.title,
                    "location": job.location,
                    "reasons": decision.reasons,
                },
            )
    return accepted


def evaluate_job(
    job: Job,
    config: FilterConfig,
    *,
    include_description: bool = True,
    include_location: bool = True,
) -> FilterDecision:
    reasons: list[str] = []

    if config.title_include and not _contains_title_phrase(job.title, config.title_include):
        reasons.append("title did not match include keywords")

    if _contains_title_phrase(job.title, config.title_exclude):
        reasons.append("title matched negative keyword")

    if include_description and job.description and _contains_any(job.description, config.description_exclude):
        reasons.append("description matched negative keyword")

    if include_location and not _location_allowed(job.location, config):
        reasons.append("location did not pass allow/block rules")

    return FilterDecision(accepted=not reasons, reasons=tuple(reasons))


def _location_allowed(location: str, config: FilterConfig) -> bool:
    if not location.strip():
        return False
    if _contains_any(location, config.location_always_allow):
        return True
    if _contains_any(location, config.location_block):
        return False
    if not config.location_allow:
        return True
    return _contains_any(location, config.location_allow)


def _contains_any(value: str, needles: tuple[str, ...]) -> bool:
    normalized = _normalize(value)
    return any(_normalize(needle) in normalized for needle in needles if needle.strip())


def _contains_title_phrase(value: str, needles: tuple[str, ...]) -> bool:
    normalized = _normalize(value)
    for needle in needles:
        normalized_needle = _normalize(needle)
        if not normalized_needle:
            continue
        pattern = rf"(?<!\w){re.escape(normalized_needle)}(?!\w)"
        if re.search(pattern, normalized):
            return True
    return False


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()
