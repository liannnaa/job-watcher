# Job Watcher

Job Watcher monitors configured company career pages, filters jobs against editable rules in your local `config.yaml`, stores seen jobs in SQLite, and sends Discord webhook alerts for newly discovered matches.

## Features

- `src/` layout Python package with a `job-watcher` CLI
- Static scraping with `requests` and `beautifulsoup4`
- JavaScript-rendered scraping with Playwright
- Automatic renderer selection with per-company `renderer` overrides
- Case-insensitive title, description, and location filters
- Hourly scheduling with APScheduler
- SQLite persistence so alerts only fire for new matching jobs
- Discord embed webhook alerts
- Optional Discord `/health` command backed by persisted scheduler health
- `--dry-run` mode that prints matches without sending alerts or updating SQLite

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
python -m playwright install chromium
cp .env.example .env
cp config.example.yaml config.yaml
```

Edit `.env` and set your Discord values:

```bash
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
DISCORD_BOT_TOKEN=
DISCORD_GUILD_ID=
```

Then edit your local `config.yaml` and enable Discord alerts if you want notifications:

```yaml
alerts:
  discord:
    enabled: true
    webhook_url_env: DISCORD_WEBHOOK_URL
```

Secrets stay in `.env`; `config.yaml` only stores environment variable names. Both `.env` and `config.yaml` are ignored by Git so your personal search targets and filters stay local. Use `config.example.yaml` as the tracked template.

The Discord webhook URL is only for outgoing job alerts. To ask the watcher for `/health`, create a Discord application and bot, invite it to your server with the `bot` and `applications.commands` scopes, then set:

```bash
DISCORD_BOT_TOKEN=...
DISCORD_GUILD_ID=...
```

`DISCORD_GUILD_ID` is your Discord server ID. Keeping it set makes slash-command sync nearly immediate for that server.

## Usage

Run one scan:

```bash
job-watcher --once
```

Run one dry run:

```bash
job-watcher --dry-run
```

Run continuously on the configured hourly schedule:

```bash
job-watcher --schedule
```

Run the scheduler and Discord health bot in the same process:

```bash
job-watcher --schedule --discord-bot
```

Then use `/health` in Discord. The response is based on the same SQLite database the scheduler updates after scans.

Override the interval for testing:

```bash
job-watcher --schedule --interval-minutes 15
```

Print the latest persisted health snapshot locally:

```bash
job-watcher --health
```

Use Python module execution before installing the package entry point:

```bash
PYTHONPATH=src python -m job_watcher --dry-run
```

## Configuration

The tracked `config.example.yaml` is a starter template. Copy it to local `config.yaml`, then replace the sample company URLs and filters with your own search. Each company supports a renderer override:

```yaml
companies:
  - name: Example
    careers_url: https://example.com/careers
    renderer: auto
```

Renderer values:

- `auto`: choose Playwright for known JavaScript-heavy or ATS domains, otherwise use static scraping with a Playwright fallback if no jobs are found or static access is blocked
- `static`: force `requests` plus `beautifulsoup4`
- `playwright`: force browser rendering

Add a new company by appending another item to `companies`. If a site starts returning empty results, set `renderer: playwright` first. If the site exposes plain HTML or JSON-LD, `renderer: static` is faster.

The scraper also hydrates detail-page descriptions for jobs that pass the title and location checks but only have a short listing-card description:

```yaml
scraping:
  hydrate_descriptions: true
  min_description_chars: 500
```

This lets `description_exclude` rules catch requirements that only appear on the full job page, such as years-of-experience minimums.

Scraper heuristics are configurable in local `config.yaml` under `scraping`. The committed template leaves these lists empty so site-specific and search-specific tuning stays local. Add values only to your ignored `config.yaml` when a career site needs special handling without changing Python code:

- `dynamic_host_hints`: hosts that should use Playwright immediately
- `browser_gated_status_codes`: HTTP statuses that should retry with Playwright when `renderer: auto`
- `job_url_hints` and `job_container_hints`: words that identify job links and cards
- `generic_link_text`: link labels such as `Apply` or `View job` that should not become job titles
- `known_location_terms`, `non_location_terms`, `location_stop_lines`, and `location_ignore_lines`: location extraction tuning
- `meta_location_keys`: meta tag names/properties/itemprops that can contain job locations

If a title-plausible new job still has missing alert fields after hydration, such as an unknown location, Job Watcher sends a warning webhook message once. These warnings are tracked separately from normal matching-job alerts, so a warning does not prevent a later normal alert if the scraper starts finding complete data for that same posting.

## Health Checks

Job Watcher records application health in SQLite after every scheduled scan. The health snapshot includes:

- process start time
- last scan started and completed
- last successful scan
- next scheduled run
- companies checked versus configured
- jobs discovered, matching jobs, new jobs, and missing-info warnings
- consecutive failures and last error
- failed company names and scrape error details
- Discord notification status
- host and git/version identifier

`/health` reports healthy only when scans are completing, the scheduler is not overdue, all configured companies were checked, and the last Discord notification attempt did not fail.

Example:

```text
✅ Job Watcher is healthy

Process uptime: 3 days, 7 hours
Last scan completed: Jul 16, 10:02 AM
Last successful scan: Jul 16, 10:02 AM
Next scan: Jul 16, 11:00 AM
Companies checked: 18/18
New jobs found: 3
Consecutive failures: 0
```

## Filtering

Filters are case-insensitive and live under `filters` in your local `config.yaml`.

- `title_include`: a job title must contain at least one phrase
- `title_exclude`: a job title is rejected if it contains any phrase
- `description_exclude`: a job description is rejected if it contains any phrase
- `location.always_allow`: passes immediately
- `location.block`: rejects unless `always_allow` already matched
- `location.allow`: accepts when no block signal is present

Jobs with missing locations are rejected by default because the location rule cannot be evaluated safely.

## Persistence

Seen jobs are stored in the local SQLite database configured by `database_path`. The default is:

```yaml
database_path: job_watcher.sqlite3
```

Override it at runtime:

```bash
job-watcher --database /path/to/job_watcher.sqlite3
```

The stable job key uses company, canonicalized URL, title, and location. Common tracking query parameters such as `utm_*` are ignored.

## Logging

Logging uses Python's standard `logging` module with structured context in each module. Set the default in your local `config.yaml`:

```yaml
log_level: INFO
```

Override it at runtime:

```bash
job-watcher --log-level DEBUG --dry-run
```

## Development

Run tests:

```bash
pytest
```

Run a syntax check:

```bash
python -m compileall src tests
```
