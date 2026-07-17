from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag

from .config import CompanyConfig, RateLimitConfig, ScrapingConfig
from .models import Job
from .models import canonicalize_url
from .models import missing_job_fields

LOGGER = logging.getLogger(__name__)

DYNAMIC_HOST_HINTS = (
    "lifeatspotify.com",
    "explore.jobs.netflix.net",
    "google.com",
    "discord.com",
    "careersatdoordash.com",
    "pinterestcareers.com",
    "myworkdayjobs.com",
    "greenhouse.io",
    "careers.snap.com",
    "apply.careers.microsoft.com",
    "github.careers",
)

JOB_URL_HINTS = (
    "job",
    "jobs",
    "opening",
    "position",
    "requisition",
    "greenhouse",
    "workday",
)

GENERIC_LINK_TEXT = {
    "apply",
    "apply now",
    "view job",
    "view role",
    "learn more",
    "read more",
    "see details",
    "details",
    "open role",
}

KNOWN_LOCATION_PATTERN = re.compile(
    r"\b(remote|united states|usa|u\.s\.|san francisco|los angeles|new york|"
    r"glendale|santa monica|culver city|burbank|irvine|aliso viejo|"
    r"california|ca|seattle|chicago|palo alto|austin|boston|"
    r"london|england|united kingdom|uk|ireland|dublin|canada|toronto|"
    r"vancouver|europe|emea|germany|berlin|france|paris|netherlands|"
    r"amsterdam|spain|barcelona|portugal|lisbon|sweden|stockholm|"
    r"singapore|japan|brazil|australia)\b",
    re.I,
)

NON_LOCATION_HEADER_PATTERN = re.compile(
    r"\b(apply|application|job alert|create alert|department|team|engineering|"
    r"engineer|product|design|marketing|sales|regular|full[- ]time|"
    r"part[- ]time|contract|description|requirements|qualifications|"
    r"join|looking|building|experience|work|we|you|your)\b",
    re.I,
)

BROWSER_GATED_STATUS_CODES = {401, 403, 406, 429, 503}

META_LOCATION_KEYS = {
    "job:location",
    "job_location",
    "job-location",
    "joblocation",
    "location",
    "office",
    "primarylocation",
    "worklocation",
    "work-location",
}


@dataclass(frozen=True)
class ScrapeResult:
    company: CompanyConfig
    jobs: list[Job]
    renderer: str


@dataclass(frozen=True)
class ScrapeFailure:
    company: str
    url: str
    error: str


@dataclass(frozen=True)
class JobDetail:
    description: str = ""
    location: str = ""


class CareerScraper:
    def __init__(
        self,
        scraping_config: ScrapingConfig,
        rate_limit_config: RateLimitConfig,
    ) -> None:
        self.scraping_config = scraping_config
        self.rate_limit_config = rate_limit_config
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": scraping_config.user_agent})
        self.last_failures: list[ScrapeFailure] = []

    def scrape_all(self, companies: Iterable[CompanyConfig]) -> list[ScrapeResult]:
        results: list[ScrapeResult] = []
        self.last_failures = []
        company_list = list(companies)
        for index, company in enumerate(company_list):
            try:
                results.append(self.scrape_company(company))
            except Exception as exc:
                self.last_failures.append(
                    ScrapeFailure(
                        company=company.name,
                        url=company.careers_url,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )
                LOGGER.exception(
                    "Scrape failed",
                    extra={"company": company.name, "url": company.careers_url},
                )
            if index < len(company_list) - 1:
                self._delay()
        return results

    def scrape_company(self, company: CompanyConfig) -> ScrapeResult:
        renderer = self._select_renderer(company)
        LOGGER.info(
            "Scraping company",
            extra={"company": company.name, "url": company.careers_url, "renderer": renderer},
        )

        try:
            html = self._fetch(company.careers_url, renderer)
        except requests.HTTPError as exc:
            if company.renderer == "auto" and renderer == "static" and _browser_fallback_status(exc):
                LOGGER.info(
                    "Static scrape was blocked; falling back to Playwright",
                    extra={
                        "company": company.name,
                        "url": company.careers_url,
                        "status_code": exc.response.status_code if exc.response is not None else None,
                    },
                )
                renderer = "playwright"
                html = self._fetch(company.careers_url, renderer)
            else:
                raise
        jobs = extract_jobs(html, company)

        if company.renderer == "auto" and renderer == "static" and not jobs:
            LOGGER.info("Static scrape found no jobs; falling back to Playwright", extra={"company": company.name})
            renderer = "playwright"
            html = self._fetch(company.careers_url, renderer)
            jobs = extract_jobs(html, company)

        LOGGER.info(
            "Scrape completed",
            extra={"company": company.name, "count": len(jobs), "renderer": renderer},
        )
        return ScrapeResult(company=company, jobs=jobs, renderer=renderer)

    def enrich_jobs(
        self,
        jobs: list[Job],
        renderer_by_company: dict[str, str] | None = None,
    ) -> list[Job]:
        if not self.scraping_config.hydrate_descriptions or not jobs:
            return jobs

        enriched: list[Job] = []
        renderer_by_company = renderer_by_company or {}
        for index, job in enumerate(jobs):
            enriched.append(self.enrich_job(job, renderer_by_company.get(job.company, "static")))
            if index < len(jobs) - 1:
                self._delay()
        return enriched

    def enrich_descriptions(
        self,
        jobs: list[Job],
        renderer_by_company: dict[str, str] | None = None,
    ) -> list[Job]:
        return self.enrich_jobs(jobs, renderer_by_company)

    def enrich_job(self, job: Job, source_renderer: str = "static") -> Job:
        if not self._should_fetch_details(job):
            return job

        LOGGER.info(
            "Fetching job detail",
            extra={"company": job.company, "title": job.title, "url": job.url},
        )

        detail = JobDetail()
        try:
            detail = extract_job_detail(self._fetch_static(job.url), expected_title=job.title)
        except Exception:
            LOGGER.exception(
                "Static job detail fetch failed",
                extra={"company": job.company, "title": job.title, "url": job.url},
            )

        if not detail.description and not detail.location and source_renderer == "playwright":
            try:
                detail = extract_job_detail(self._fetch_playwright(job.url), expected_title=job.title)
            except Exception:
                LOGGER.exception(
                    "Playwright job detail fetch failed",
                    extra={"company": job.company, "title": job.title, "url": job.url},
                )

        changes: dict[str, str] = {}
        if len(detail.description) > len(job.description):
            changes["description"] = detail.description
        if "location" in missing_job_fields(job) and detail.location:
            changes["location"] = detail.location
        return replace(job, **changes) if changes else job

    def enrich_description(self, job: Job, source_renderer: str = "static") -> Job:
        return self.enrich_job(job, source_renderer)

    def _should_fetch_details(self, job: Job) -> bool:
        return (
            bool(job.url)
            and job.url != job.source_url
            and (
                len(job.description) < self.scraping_config.min_description_chars
                or "location" in missing_job_fields(job)
            )
        )

    def _select_renderer(self, company: CompanyConfig) -> str:
        if company.renderer != "auto":
            return company.renderer
        host = urlparse(company.careers_url).netloc.casefold()
        if any(hint in host for hint in DYNAMIC_HOST_HINTS):
            return "playwright"
        return "static"

    def _fetch(self, url: str, renderer: str) -> str:
        if renderer == "playwright":
            return self._fetch_playwright(url)
        return self._fetch_static(url)

    def _fetch_static(self, url: str) -> str:
        response = self.session.get(url, timeout=self.scraping_config.timeout_seconds)
        response.raise_for_status()
        return response.text

    def _fetch_playwright(self, url: str) -> str:
        try:
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is required for this page. Install dependencies and run "
                "`python -m playwright install chromium`."
            ) from exc

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(user_agent=self.scraping_config.user_agent)
                page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=self.scraping_config.timeout_seconds * 1000,
                )
                try:
                    page.wait_for_load_state("networkidle", timeout=self.scraping_config.playwright_wait_ms)
                except PlaywrightTimeoutError:
                    LOGGER.debug("Timed out waiting for network idle", extra={"url": url})
                _scroll_page(page)
                return page.content()
            finally:
                browser.close()

    def _delay(self) -> None:
        delay = max(0.0, self.rate_limit_config.delay_seconds)
        if delay:
            LOGGER.debug("Sleeping between requests", extra={"delay_seconds": delay})
            time.sleep(delay)


def extract_jobs(html: str, company: CompanyConfig) -> list[Job]:
    soup = BeautifulSoup(html, "html.parser")
    jobs: list[Job] = []
    jobs.extend(_extract_json_ld_jobs(soup, company))
    jobs.extend(_extract_embedded_json_jobs(soup, company))
    jobs.extend(_extract_anchor_jobs(soup, company))
    return _deduplicate_jobs(jobs)


def extract_job_description(html: str) -> str:
    return extract_job_detail(html).description


def extract_job_detail(html: str, expected_title: str = "") -> JobDetail:
    soup = BeautifulSoup(html, "html.parser")
    detail = next((item for item in _extract_json_ld_details(soup) if item.description or item.location), JobDetail())

    description = detail.description

    if not description:
        for selector in (
            ".ats-description",
            "[data-automation-id='jobPostingDescription']",
            "[data-testid*='description']",
            "[class*='job-description']",
            "article",
            "main",
        ):
            found = soup.select_one(selector)
            if found:
                text = _clean_text(found.get_text(" ", strip=True))
                if text:
                    description = text
                    break

    if not description:
        body = soup.body or soup
        description = _clean_text(body.get_text(" ", strip=True))

    return JobDetail(
        description=description,
        location=detail.location or _extract_detail_location(soup, expected_title),
    )


def _extract_json_ld_jobs(soup: BeautifulSoup, company: CompanyConfig) -> list[Job]:
    jobs: list[Job] = []
    for script in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        payload = _parse_json(script.string or script.get_text())
        if payload is None:
            continue
        for node in _walk_json(payload):
            if not isinstance(node, dict):
                continue
            if not _is_jobposting_node(node):
                continue
            job = _job_from_json_node(node, company)
            if job:
                jobs.append(job)
    return jobs


def _extract_json_ld_details(soup: BeautifulSoup) -> Iterable[JobDetail]:
    for script in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        payload = _parse_json(script.string or script.get_text())
        if payload is None:
            continue
        for node in _walk_json(payload):
            if not isinstance(node, dict) or not _is_jobposting_node(node):
                continue
            yield JobDetail(
                description=_clean_html(
                    _first_string(node, ("description", "jobDescription", "summary", "shortDescription"))
                ),
                location=_location_from_json(node),
            )


def _extract_embedded_json_jobs(soup: BeautifulSoup, company: CompanyConfig) -> list[Job]:
    jobs: list[Job] = []
    for script in soup.find_all("script"):
        text = (script.string or script.get_text() or "").strip()
        if not text or len(text) > 8_000_000:
            continue
        payload = _parse_json(text)
        if payload is None:
            continue
        for node in _walk_json(payload):
            if isinstance(node, dict):
                job = _job_from_json_node(node, company)
                if job:
                    jobs.append(job)
    return jobs


def _extract_anchor_jobs(soup: BeautifulSoup, company: CompanyConfig) -> list[Job]:
    jobs: list[Job] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href", "")).strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:")):
            continue

        url = urljoin(company.careers_url, href)
        if canonicalize_url(url) == canonicalize_url(company.careers_url):
            continue

        context = _nearest_job_container(anchor)
        raw_text = _clean_text(context.get_text(" ", strip=True) if context else anchor.get_text(" ", strip=True))
        if not _looks_like_job_link(url, anchor, context, raw_text):
            continue

        title = _extract_title_from_context(anchor, context)
        if not _valid_title(title):
            continue

        location = _extract_location_from_context(context) or "Unknown"
        description = raw_text if context else ""
        jobs.append(
            Job(
                title=title,
                company=company.name,
                location=location,
                url=url,
                description=description,
                source_url=company.careers_url,
            )
        )
    return jobs


def _job_from_json_node(node: dict[str, Any], company: CompanyConfig) -> Job | None:
    title = _first_string(
        node,
        ("title", "name", "jobTitle", "displayTitle", "externalTitle", "postingTitle"),
    )
    if not _valid_title(title):
        return None

    url = _first_string(
        node,
        (
            "url",
            "applyUrl",
            "jobUrl",
            "externalUrl",
            "canonicalUrl",
            "absoluteUrl",
            "href",
            "link",
            "externalPath",
        ),
    )
    if url:
        url = urljoin(company.careers_url, url)
    else:
        url = company.careers_url

    location = _location_from_json(node)
    description = _clean_html(_first_string(node, ("description", "jobDescription", "summary", "shortDescription")))

    return Job(
        title=title,
        company=company.name,
        location=location or "Unknown",
        url=url,
        description=description,
        source_url=company.careers_url,
    )


def _location_from_json(node: dict[str, Any]) -> str:
    for key in ("location", "locations", "jobLocation", "primaryLocation", "workLocation", "office"):
        if key not in node:
            continue
        location = _stringify_location(node[key])
        if location:
            return location
    if str(node.get("jobLocationType", "")).casefold() == "telecommute":
        return "Remote"
    return ""


def _is_jobposting_node(node: dict[str, Any]) -> bool:
    job_type = node.get("@type")
    if isinstance(job_type, list):
        return any(str(item).casefold() == "jobposting" for item in job_type)
    return str(job_type).casefold() == "jobposting"


def _stringify_location(value: Any) -> str:
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, list):
        pieces = [_stringify_location(item) for item in value]
        return ", ".join(piece for piece in pieces if piece)
    if isinstance(value, dict):
        if "name" in value and isinstance(value["name"], str):
            return _clean_text(value["name"])
        address = value.get("address")
        if address:
            address_text = _stringify_location(address)
            if address_text:
                return address_text
        pieces = []
        for key in ("addressLocality", "addressRegion", "addressCountry", "city", "region", "country"):
            piece = value.get(key)
            if isinstance(piece, dict):
                piece = piece.get("name")
            if isinstance(piece, str) and piece.strip():
                pieces.append(piece.strip())
        return ", ".join(pieces)
    return ""


def _nearest_job_container(anchor: Tag) -> Tag | None:
    for parent in anchor.parents:
        if not isinstance(parent, Tag):
            continue
        if parent.name in {"li", "article"}:
            return parent
        descriptor = " ".join(
            str(value)
            for value in (
                parent.get("class", []),
                parent.get("id", ""),
                parent.get("data-testid", ""),
                parent.get("data-automation-id", ""),
            )
        ).casefold()
        if any(hint in descriptor for hint in ("job", "role", "opening", "position", "posting", "result", "card")):
            return parent
    return None


def _extract_title_from_context(anchor: Tag, context: Tag | None) -> str:
    if context:
        for selector in ("h1", "h2", "h3", "h4", "[data-automation-id*=title]", "[class*=title]"):
            found = context.select_one(selector)
            if found:
                title = _clean_text(found.get_text(" ", strip=True))
                if _valid_title(title):
                    return title

    anchor_text = _clean_text(anchor.get_text(" ", strip=True))
    if anchor_text.casefold() not in GENERIC_LINK_TEXT:
        return anchor_text

    if context:
        lines = [_clean_text(line) for line in context.get_text("\n", strip=True).splitlines()]
        for line in lines:
            if _valid_title(line) and line.casefold() not in GENERIC_LINK_TEXT:
                return line
    return anchor_text


def _extract_location_from_context(context: Tag | None) -> str:
    if not context:
        return ""
    for selector in (
        "[data-automation-id*=location]",
        "[data-testid*=location]",
        "[class*=location]",
        "[class*=office]",
    ):
        found = context.select_one(selector)
        if found:
            value = _clean_text(found.get_text(" ", strip=True))
            if value:
                return value

    lines = [_clean_text(line) for line in context.get_text("\n", strip=True).splitlines()]
    location_pattern = re.compile(
        r"\b(remote|united states|los angeles|glendale|santa monica|culver city|"
        r"burbank|irvine|aliso viejo|california|ca)\b",
        re.I,
    )
    for line in lines:
        if 2 <= len(line) <= 140 and location_pattern.search(line):
            return line
    return ""


def _extract_detail_location(soup: BeautifulSoup, expected_title: str = "") -> str:
    location = _extract_location_near_title(soup, expected_title)
    if location:
        return location

    location = _extract_meta_location(soup)
    if location:
        return location

    for selector in (
        "[data-automation-id*=location]",
        "[data-testid*=location]",
        "[class*=job-location]",
        "[class*=location]",
    ):
        found = soup.select_one(selector)
        if not found:
            continue
        value = _clean_location_text(found.get_text(" ", strip=True))
        if _looks_like_location_text(value):
            return value

    lines = _text_lines(soup)
    if any(line.upper() == "#LI-REMOTE" for line in lines):
        return "Remote"
    return ""


def _extract_meta_location(soup: BeautifulSoup) -> str:
    for meta in soup.find_all("meta"):
        if not isinstance(meta, Tag):
            continue
        keys = (
            str(meta.get("name", "")).strip(),
            str(meta.get("property", "")).strip(),
            str(meta.get("itemprop", "")).strip(),
        )
        if not any(_is_meta_location_key(key) for key in keys):
            continue
        value = _clean_location_text(str(meta.get("content", "")))
        if _looks_like_location_text(value):
            return value
    return ""


def _is_meta_location_key(value: str) -> bool:
    normalized = re.sub(r"[^a-z0-9:_-]+", "", value.casefold())
    compact = re.sub(r"[^a-z0-9]+", "", normalized)
    return normalized in META_LOCATION_KEYS or compact in META_LOCATION_KEYS


def _extract_location_near_title(soup: BeautifulSoup, expected_title: str) -> str:
    if not expected_title:
        return ""

    lines = _text_lines(soup)
    expected = _normalize_text(expected_title)
    title_indexes = [index for index, line in enumerate(lines) if _normalize_text(line) == expected]
    if not title_indexes:
        title_indexes = [index for index, line in enumerate(lines) if expected in _normalize_text(line)]

    for index in title_indexes:
        pieces: list[str] = []
        for line in lines[index + 1 : index + 10]:
            normalized = _normalize_text(line)
            if normalized in {"", "/", "|", "-"}:
                continue
            if normalized in {"save", "saved", "save saved", "share", "apply", "apply now", "description"}:
                break
            if normalized in {"engineering", "regular", "full time", "part time", "contract"}:
                continue
            parenthetical_location = _location_from_parenthetical(line)
            if parenthetical_location:
                pieces.append(parenthetical_location)
                continue
            if _looks_like_location_text(line):
                pieces.append(_clean_location_text(line))
                continue
            if pieces:
                break
        if pieces:
            return " / ".join(dict.fromkeys(pieces))
    return _location_from_parenthetical(expected_title)


def _looks_like_location_text(value: str) -> bool:
    value = _clean_location_text(value)
    if not value or len(value) > 180:
        return False
    return bool(KNOWN_LOCATION_PATTERN.search(value)) or _looks_like_comma_location(value)


def _looks_like_comma_location(value: str) -> bool:
    if len(value) > 100 or NON_LOCATION_HEADER_PATTERN.search(value):
        return False

    pieces = [piece.strip() for piece in re.split(r"\s*/\s*", value) if piece.strip()]
    if not pieces:
        return False

    return all(_looks_like_comma_location_piece(piece) for piece in pieces)


def _looks_like_comma_location_piece(value: str) -> bool:
    segments = [segment.strip() for segment in value.split(",")]
    if len(segments) < 2:
        return False
    if len(value.split()) > 10:
        return False

    for segment in segments:
        if not segment or len(segment) > 40:
            return False
        if len(segment.split()) > 4:
            return False
        if not segment[0].isalpha() or not segment[0].isupper():
            return False
        if re.search(r"[@#*_?!]|\d", segment):
            return False
    return True


def _location_from_parenthetical(value: str) -> str:
    for match in re.finditer(r"\(([^()]+)\)", value):
        candidate = _clean_location_text(match.group(1))
        if _looks_like_location_text(candidate):
            return candidate
    return ""


def _clean_location_text(value: str) -> str:
    value = _clean_text(value)
    value = re.sub(r"\s*[·•]\s*", " / ", value)
    return value.replace(" / / ", " / ")


def _text_lines(soup: BeautifulSoup) -> list[str]:
    return [_clean_text(line) for line in soup.get_text("\n", strip=True).splitlines() if _clean_text(line)]


def _looks_like_job_link(url: str, anchor: Tag, context: Tag | None, text: str) -> bool:
    combined = " ".join(
        [
            url,
            text,
            " ".join(str(value) for value in anchor.get("class", [])),
            str(anchor.get("data-automation-id", "")),
            str(anchor.get("data-testid", "")),
        ]
    ).casefold()
    if context:
        combined += " " + " ".join(str(value) for value in context.get("class", [])).casefold()
    return any(hint in combined for hint in JOB_URL_HINTS)


def _valid_title(title: str | None) -> bool:
    if not title:
        return False
    cleaned = _clean_text(title)
    if not (4 <= len(cleaned) <= 180):
        return False
    if cleaned.casefold() in GENERIC_LINK_TEXT:
        return False
    if len(cleaned.split()) > 18:
        return False
    return True


def _first_string(node: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        if key not in node:
            continue
        value = node[key]
        if isinstance(value, str) and value.strip():
            return _clean_text(value)
        if isinstance(value, dict):
            text = _first_string(value, ("text", "name", "title", "value"))
            if text:
                return text
    return ""


def _parse_json(text: str) -> Any | None:
    text = text.strip()
    if not text or text[0] not in "[{":
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _walk_json(value: Any) -> Iterable[Any]:
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _clean_html(value: str) -> str:
    if not value:
        return ""
    return _clean_text(BeautifulSoup(value, "html.parser").get_text(" ", strip=True))


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _normalize_text(value: str) -> str:
    return _clean_text(value).casefold()


def _deduplicate_jobs(jobs: list[Job]) -> list[Job]:
    seen: set[str] = set()
    deduped: list[Job] = []
    for job in jobs:
        if job.stable_key in seen:
            continue
        seen.add(job.stable_key)
        deduped.append(job)
    return deduped


def _browser_fallback_status(exc: requests.HTTPError) -> bool:
    response = exc.response
    return response is not None and response.status_code in BROWSER_GATED_STATUS_CODES


def _scroll_page(page: Any) -> None:
    page.evaluate(
        """
        async () => {
          await new Promise((resolve) => {
            let totalHeight = 0;
            const distance = 500;
            const timer = setInterval(() => {
              window.scrollBy(0, distance);
              totalHeight += distance;
              if (totalHeight >= document.body.scrollHeight) {
                clearInterval(timer);
                resolve();
              }
            }, 150);
          });
        }
        """
    )
