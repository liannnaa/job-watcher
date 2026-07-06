from job_watcher.config import CompanyConfig
from job_watcher.scrapers import extract_job_description, extract_job_detail, extract_jobs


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
            "addressLocality": "Los Angeles",
            "addressRegion": "CA",
            "addressCountry": "US"
          }
        },
        "description": "<p>Build useful things.</p>"
      }
      </script>
    </html>
    """

    jobs = extract_jobs(html, company)

    assert len(jobs) == 1
    assert jobs[0].title == "Software Engineer, Product"
    assert jobs[0].location == "Los Angeles, CA, US"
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

    jobs = extract_jobs(html, company)

    assert len(jobs) == 1
    assert jobs[0].title == "Backend Engineer"
    assert jobs[0].location == "Remote - United States"
    assert jobs[0].url == "https://example.com/careers/backend-engineer"


def test_ignores_same_page_category_links() -> None:
    company = CompanyConfig(
        name="Discord",
        careers_url="https://discord.com/careers",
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
      <footer>Country selector India Canada London</footer>
    </html>
    """

    description = extract_job_description(html)

    assert "Minimum 3 years of experience." in description
    assert "Country selector" not in description


def test_extracts_detail_location_near_title() -> None:
    html = """
    <html>
      <body>
        <nav>Locations Amsterdam Berlin London Los Angeles Remote San Francisco</nav>
        <main>
          <h1>Software Engineer II, Big Data, tvScientific</h1>
          <ul>
            <li><a href="/locations/san-francisco">San Francisco</a> / <a href="/locations/remote">Remote</a></li>
            <li>Engineering / tvScientific</li>
            <li>Regular</li>
          </ul>
          <section class="job-description">Build reliable data infrastructure.</section>
        </main>
      </body>
    </html>
    """

    detail = extract_job_detail(html, expected_title="Software Engineer II, Big Data, tvScientific")

    assert detail.location == "San Francisco / Remote"
    assert detail.description == "Build reliable data infrastructure."


def test_extracts_visible_location_when_json_ld_has_only_description() -> None:
    html = """
    <html>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Software Engineer II, Big Data, tvScientific",
        "description": "<p>Build reliable data infrastructure.</p>"
      }
      </script>
      <main>
        <h1>Software Engineer II, Big Data, tvScientific</h1>
        <p>San Francisco / Remote</p>
      </main>
    </html>
    """

    detail = extract_job_detail(html, expected_title="Software Engineer II, Big Data, tvScientific")

    assert detail.location == "San Francisco / Remote"
    assert detail.description == "Build reliable data infrastructure."


def test_extracts_greenhouse_london_location_near_title() -> None:
    html = """
    <html>
      <main>
        <h1>Software Engineer, Production Engineering (London, United Kingdom)</h1>
        <div>London, England</div>
        <button>Apply</button>
        <section class="job-description">
          Have 5+ years of experience operating infrastructure components.
        </section>
      </main>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer, Production Engineering (London, United Kingdom)",
    )

    assert detail.location == "London, England"


def test_extracts_greenhouse_international_location_near_title() -> None:
    html = """
    <html>
      <main>
        <h1>Software Engineer - Figma Weave (Tel Aviv, Israel)</h1>
        <div>Tel Aviv, Israel</div>
        <button>Apply</button>
        <section class="job-description">
          Build collaborative design tools.
        </section>
      </main>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer - Figma Weave (Tel Aviv, Israel)",
    )

    assert detail.location == "Tel Aviv, Israel"


def test_extracts_greenhouse_location_from_title_parenthetical() -> None:
    html = """
    <html>
      <main>
        <h1>Software Engineer - Figma Weave (Tel Aviv, Israel)</h1>
        <button>Apply</button>
        <section class="job-description">
          Build collaborative design tools.
        </section>
      </main>
    </html>
    """

    detail = extract_job_detail(
        html,
        expected_title="Software Engineer - Figma Weave (Tel Aviv, Israel)",
    )

    assert detail.location == "Tel Aviv, Israel"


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
