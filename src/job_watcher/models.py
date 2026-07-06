from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


TRACKING_QUERY_PREFIXES = ("utm_",)
TRACKING_QUERY_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid"}


@dataclass(frozen=True)
class Job:
    title: str
    company: str
    location: str
    url: str
    description: str = ""
    source_url: str = ""

    @property
    def stable_key(self) -> str:
        key_parts = [
            self.company.strip().casefold(),
            canonicalize_url(self.url) if self.url else "",
            self.title.strip().casefold(),
            self.location.strip().casefold(),
        ]
        return sha256("|".join(key_parts).encode("utf-8")).hexdigest()

    @property
    def warning_key(self) -> str:
        key_parts = [
            self.company.strip().casefold(),
            canonicalize_url(self.url) if self.url else "",
            self.title.strip().casefold(),
        ]
        return sha256("|".join(key_parts).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class FilterDecision:
    accepted: bool
    reasons: tuple[str, ...] = ()


def missing_job_fields(job: Job) -> tuple[str, ...]:
    missing: list[str] = []
    if _is_missing_text(job.title):
        missing.append("title")
    if _is_missing_text(job.company):
        missing.append("company")
    if _is_missing_text(job.location):
        missing.append("location")
    if _is_missing_text(job.url):
        missing.append("url")
    return tuple(missing)


def _is_missing_text(value: str) -> bool:
    normalized = value.strip().casefold()
    return normalized in {"", "unknown", "n/a", "na", "none", "not specified", "not available"}


def canonicalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    query_pairs = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered in TRACKING_QUERY_KEYS or any(lowered.startswith(prefix) for prefix in TRACKING_QUERY_PREFIXES):
            continue
        query_pairs.append((key, value))

    normalized = parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=parsed.netloc.lower(),
        query=urlencode(query_pairs, doseq=True),
        fragment="",
    )
    return urlunparse(normalized).rstrip("/")
