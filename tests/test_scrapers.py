import requests

from job_watcher.config import CompanyConfig
from job_watcher.config import RateLimitConfig
from job_watcher.config import ScrapingConfig
from job_watcher.scrapers import CareerScraper
from job_watcher.scrapers import extract_job_description, extract_job_detail, extract_jobs


CARD_SCRAPING_CONFIG = ScrapingConfig(
    browser_gated_status_codes=(403,),
    job_url_hints=("job",),
    job_container_hints=("job-card",),
    generic_link_text=("view job",),
)
LOCATION_SCRAPING_CONFIG = ScrapingConfig(
    known_location_terms=("alpha city", "beta city", "remote"),
    meta_location_keys=("job:location", "jobLocation"),
)


def test_extracts_json_ld_job_posting() -> None:
    company = CompanyConfig(
        name="Example",
        careers_url="https://example.com/careers",
    )
    html = """
    <html>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Software Engineer, Product",
        "url": "/jobs/software-engineer-product",
        "jobLocation": {
          "@type": "Place",
          "address": {
            "addressLocality": "Alpha City",
            "addressRegion": "AS",
            "addressCountry": "Exampleland"
          }
        },
        "description": "<p>Build useful things.</p>"
      }
      </script>
    </html>
    """

    jobs = extract_jobs(html, company, CARD_SCRAPING_CONFIG)

    assert len(jobs) == 1
    assert jobs[0].title == "Software Engineer, Product"
    assert jobs[0].location == "Alpha City, AS, Exampleland"
    assert jobs[0].url == "https://example.com/jobs/software-engineer-product"
    assert jobs[0].description == "Build useful things."


def test_extracts_anchor_card_job() -> None:
    company = CompanyConfig(
        name="Example",
        careers_url="https://example.com/careers",
    )
    html = """
    <ul>
      <li class="job-card">
        <h3>Backend Engineer</h3>
        <span class="location">Remote - United States</span>
        <a href="/careers/backend-engineer">View job</a>
      </li>
    </ul>
    """

    jobs = extract_jobs(html, company, CARD_SCRAPING_CONFIG)

    assert len(jobs) == 1
    assert jobs[0].title == "Backend Engineer"
    assert jobs[0].location == "Remote - United States"
    assert jobs[0].url == "https://example.com/careers/backend-engineer"


def test_auto_renderer_falls_back_to_playwright_when_static_is_blocked() -> None:
    company = CompanyConfig(
        name="Example",
        careers_url="https://example.com/careers",
        renderer="auto",
    )
    scraper = CareerScraper(CARD_SCRAPING_CONFIG, RateLimitConfig(delay_seconds=0))
    response = requests.Response()
    response.status_code = 403
    response.url = company.careers_url
    error = requests.HTTPError("403 Client Error: Forbidden", response=response)

    def blocked_static(url: str) -> str:
        raise error

    scraper._fetch_static = blocked_static
    scraper._fetch_playwright = lambda url: """
    <ul>
      <li class="job-card">
        <h3>Backend Engineer</h3>
        <span class="location">Remote - United States</span>
        <a href="/careers/backend-engineer">View job</a>
      </li>
    </ul>
    """

    result = scraper.scrape_company(company)

    assert result.renderer == "playwright"
    assert len(result.jobs) == 1
    assert result.jobs[0].title == "Backend Engineer"


def test_dynamic_renderer_hosts_are_configurable() -> None:
    scraper = CareerScraper(
        ScrapingConfig(dynamic_host_hints=("custom-jobs.example",)),
        RateLimitConfig(delay_seconds=0),
    )
    company = CompanyConfig(
        name="Custom",
        careers_url="https://custom-jobs.example/careers",
        renderer="auto",
    )

    assert scraper._select_renderer(company) == "playwright"


def test_ignores_same_page_category_links() -> None:
    company = CompanyConfig(
        name="Example Careers",
        careers_url="https://example.com/careers",
    )
    html = """
    <section class="department-card">
      <h2>Product Engineering</h2>
      <a href="/careers">Product Engineering</a>
    </section>
    """

    assert extract_jobs(html, company) == []


def test_extracts_job_detail_description_from_json_ld() -> None:
    html = """
    <html>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Software Engineer",
        "description": "<p>Required Qualifications:</p><ul><li>Minimum 3 years of experience.</li></ul>"
      }
      </script>
      <footer>Country selector Exampleland Sampleland Remote</footer>
    </html>
    """

    description = extract_job_description(html)

    assert "Minimum 3 years of experience." in description
    assert "Country selector" not in description


def test_extracts_detail_location_near_title() -> None:
    html = """
    <html>
      <body>
        <nav>Locations Alpha City Beta City Remote</nav>
        <main>
          <h1>Software Engineer II, Data Platform</h1>
          <ul>
            <li><a href="/locations/alpha-city">Alpha City</a> / <a href="/locations/remote">Remote</a></li>
            <li>Engineering / Data Platform</li>
            <li>Regular</li>
          </ul>
          <section class="job-description">Build reliable data infrastructure.</section>
        </main>
      </body>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer II, Data Platform",
        scraping_config=LOCATION_SCRAPING_CONFIG,
    )

    assert detail.location == "Alpha City / Remote"
    assert detail.description == "Build reliable data infrastructure."


def test_extracts_visible_location_when_json_ld_has_only_description() -> None:
    html = """
    <html>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Software Engineer II, Data Platform",
        "description": "<p>Build reliable data infrastructure.</p>"
      }
      </script>
      <main>
        <h1>Software Engineer II, Data Platform</h1>
        <p>Alpha City / Remote</p>
      </main>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer II, Data Platform",
        scraping_config=LOCATION_SCRAPING_CONFIG,
    )

    assert detail.location == "Alpha City / Remote"
    assert detail.description == "Build reliable data infrastructure."


def test_extracts_detail_location_from_job_meta_tag() -> None:
    html = """
    <html>
      <head>
        <title>Software Engineer, Trust &amp; Risk at Whatnot</title>
        <meta name="job:location" content="Alpha City, AS · Remote" />
      </head>
      <body><div id="root"></div></body>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer, Trust & Risk",
        scraping_config=LOCATION_SCRAPING_CONFIG,
    )

    assert detail.location == "Alpha City, AS / Remote"


def test_extracts_detail_location_from_job_location_itemprop() -> None:
    html = """
    <html>
      <head>
        <meta itemprop="jobLocation" content="Beta City, BR · Remote" />
      </head>
      <body><main>Software Engineer, Logistics Platform</main></body>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer, Logistics Platform",
        scraping_config=LOCATION_SCRAPING_CONFIG,
    )

    assert detail.location == "Beta City, BR / Remote"


def test_meta_location_keys_are_configurable() -> None:
    html = """
    <html>
      <head>
        <meta name="custom-location" content="Gamma City, Exampleland" />
      </head>
      <body><main>Backend Engineer</main></body>
    </html>
    """
    scraping_config = ScrapingConfig(meta_location_keys=("custom-location",))

    detail = extract_job_detail(
        html,
        expected_title="Backend Engineer",
        scraping_config=scraping_config,
    )

    assert detail.location == "Gamma City, Exampleland"


def test_extracts_job_board_location_near_title() -> None:
    html = """
    <html>
      <main>
        <h1>Software Engineer, Production Engineering (Example City, Example Country)</h1>
        <div>Example City, Example Region</div>
        <button>Apply</button>
        <section class="job-description">
          Have 5+ years of experience operating infrastructure components.
        </section>
      </main>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer, Production Engineering (Example City, Example Country)",
    )

    assert detail.location == "Example City, Example Region"


def test_extracts_job_board_international_location_near_title() -> None:
    html = """
    <html>
      <main>
        <h1>Software Engineer - Collaboration Tools (Harbor City, Example Country)</h1>
        <div>Harbor City, Example Country</div>
        <button>Apply</button>
        <section class="job-description">
          Build collaborative design tools.
        </section>
      </main>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer - Collaboration Tools (Harbor City, Example Country)",
    )

    assert detail.location == "Harbor City, Example Country"


def test_extracts_job_board_location_from_title_parenthetical() -> None:
    html = """
    <html>
      <main>
        <h1>Software Engineer - Collaboration Tools (Harbor City, Example Country)</h1>
        <button>Apply</button>
        <section class="job-description">
          Build collaborative design tools.
        </section>
      </main>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer - Collaboration Tools (Harbor City, Example Country)",
    )

    assert detail.location == "Harbor City, Example Country"


def test_does_not_extract_non_location_title_parenthetical() -> None:
    html = """
    <html>
      <main>
        <h1>Software Engineer (Product Engineering)</h1>
        <button>Apply</button>
        <section class="job-description">
          Build collaborative design tools.
        </section>
      </main>
    </html>
    """

    detail = extract_job_detail(html, expected_title="Software Engineer (Product Engineering)")

    assert detail.location == ""
