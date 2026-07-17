from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


VALID_RENDERERS = {"auto", "static", "playwright"}


@dataclass(frozen=True)
class CompanyConfig:
    name: str
    careers_url: str
    renderer: str = "auto"


@dataclass(frozen=True)
class AlertChannelConfig:
    enabled: bool = False
    webhook_url_env: str = ""


@dataclass(frozen=True)
class AlertsConfig:
    discord: AlertChannelConfig = field(default_factory=AlertChannelConfig)


@dataclass(frozen=True)
class DiscordBotConfig:
    token_env: str = "DISCORD_BOT_TOKEN"
    guild_id_env: str = "DISCORD_GUILD_ID"


@dataclass(frozen=True)
class HealthConfig:
    discord_bot: DiscordBotConfig = field(default_factory=DiscordBotConfig)


@dataclass(frozen=True)
class RateLimitConfig:
    delay_seconds: float = 3.0


@dataclass(frozen=True)
class SchedulerConfig:
    interval_minutes: int = 60


@dataclass(frozen=True)
class ScrapingConfig:
    timeout_seconds: int = 30
    user_agent: str = (
        "Mozilla/5.0 (compatible; JobWatcher/0.1; "
        "+https://github.com/local/job-watcher)"
    )
    playwright_wait_ms: int = 4000
    hydrate_descriptions: bool = True
    min_description_chars: int = 500
    dynamic_host_hints: tuple[str, ...] = ()
    browser_gated_status_codes: tuple[int, ...] = ()
    job_url_hints: tuple[str, ...] = ()
    job_container_hints: tuple[str, ...] = ()
    generic_link_text: tuple[str, ...] = ()
    known_location_terms: tuple[str, ...] = ()
    non_location_terms: tuple[str, ...] = ()
    location_stop_lines: tuple[str, ...] = ()
    location_ignore_lines: tuple[str, ...] = ()
    meta_location_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class FilterConfig:
    title_include: tuple[str, ...] = ()
    title_exclude: tuple[str, ...] = ()
    description_exclude: tuple[str, ...] = ()
    location_always_allow: tuple[str, ...] = ()
    location_allow: tuple[str, ...] = ()
    location_block: tuple[str, ...] = ()


@dataclass(frozen=True)
class AppConfig:
    companies: tuple[CompanyConfig, ...]
    filters: FilterConfig
    alerts: AlertsConfig = field(default_factory=AlertsConfig)
    rate_limit: RateLimitConfig = field(default_factory=RateLimitConfig)
    scheduler: SchedulerConfig = field(default_factory=SchedulerConfig)
    scraping: ScrapingConfig = field(default_factory=ScrapingConfig)
    health: HealthConfig = field(default_factory=HealthConfig)
    database_path: str = "job_watcher.sqlite3"
    log_level: str = "INFO"


def load_config(path: str | Path = "config.yaml") -> AppConfig:
    load_dotenv()
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(
            f"{config_path} does not exist. Copy config.example.yaml to {config_path} "
            "and personalize it for your search."
        )
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}

    companies = tuple(_parse_company(item) for item in raw.get("companies", []))
    if not companies:
        raise ValueError("Your local config.yaml must define at least one company")

    return AppConfig(
        companies=companies,
        filters=_parse_filters(raw.get("filters", {})),
        alerts=_parse_alerts(raw.get("alerts", {})),
        rate_limit=RateLimitConfig(**(raw.get("rate_limit") or {})),
        scheduler=SchedulerConfig(**(raw.get("scheduler") or {})),
        scraping=_parse_scraping(raw.get("scraping", {})),
        health=_parse_health(raw.get("health", {})),
        database_path=str(raw.get("database_path", "job_watcher.sqlite3")),
        log_level=str(raw.get("log_level", "INFO")),
    )


def _parse_company(raw: dict[str, Any]) -> CompanyConfig:
    renderer = str(raw.get("renderer", "auto")).lower()
    if renderer not in VALID_RENDERERS:
        raise ValueError(
            f"Invalid renderer {renderer!r} for {raw.get('name', 'unknown')}. "
            f"Expected one of {sorted(VALID_RENDERERS)}."
        )
    return CompanyConfig(
        name=str(raw["name"]),
        careers_url=str(raw["careers_url"]),
        renderer=renderer,
    )


def _parse_filters(raw: dict[str, Any]) -> FilterConfig:
    location = raw.get("location", {}) or {}
    return FilterConfig(
        title_include=_as_tuple(raw.get("title_include")),
        title_exclude=_as_tuple(raw.get("title_exclude")),
        description_exclude=_as_tuple(raw.get("description_exclude")),
        location_always_allow=_as_tuple(location.get("always_allow")),
        location_allow=_as_tuple(location.get("allow")),
        location_block=_as_tuple(location.get("block")),
    )


def _parse_alerts(raw: dict[str, Any]) -> AlertsConfig:
    raw = raw or {}
    return AlertsConfig(
        discord=_parse_channel(raw.get("discord")),
    )


def _parse_channel(raw: dict[str, Any] | None) -> AlertChannelConfig:
    raw = raw or {}
    return AlertChannelConfig(
        enabled=bool(raw.get("enabled", False)),
        webhook_url_env=str(raw.get("webhook_url_env", "")),
    )


def _parse_scraping(raw: dict[str, Any]) -> ScrapingConfig:
    raw = raw or {}
    defaults = ScrapingConfig()
    return ScrapingConfig(
        timeout_seconds=int(raw.get("timeout_seconds", defaults.timeout_seconds)),
        user_agent=str(raw.get("user_agent", defaults.user_agent)),
        playwright_wait_ms=int(raw.get("playwright_wait_ms", defaults.playwright_wait_ms)),
        hydrate_descriptions=bool(raw.get("hydrate_descriptions", defaults.hydrate_descriptions)),
        min_description_chars=int(raw.get("min_description_chars", defaults.min_description_chars)),
        dynamic_host_hints=_as_tuple(raw.get("dynamic_host_hints"), defaults.dynamic_host_hints),
        browser_gated_status_codes=_as_int_tuple(
            raw.get("browser_gated_status_codes"),
            defaults.browser_gated_status_codes,
        ),
        job_url_hints=_as_tuple(raw.get("job_url_hints"), defaults.job_url_hints),
        job_container_hints=_as_tuple(raw.get("job_container_hints"), defaults.job_container_hints),
        generic_link_text=_as_tuple(raw.get("generic_link_text"), defaults.generic_link_text),
        known_location_terms=_as_tuple(raw.get("known_location_terms"), defaults.known_location_terms),
        non_location_terms=_as_tuple(raw.get("non_location_terms"), defaults.non_location_terms),
        location_stop_lines=_as_tuple(raw.get("location_stop_lines"), defaults.location_stop_lines),
        location_ignore_lines=_as_tuple(raw.get("location_ignore_lines"), defaults.location_ignore_lines),
        meta_location_keys=_as_tuple(raw.get("meta_location_keys"), defaults.meta_location_keys),
    )


def _parse_health(raw: dict[str, Any]) -> HealthConfig:
    raw = raw or {}
    return HealthConfig(discord_bot=_parse_discord_bot(raw.get("discord_bot")))


def _parse_discord_bot(raw: dict[str, Any] | None) -> DiscordBotConfig:
    raw = raw or {}
    return DiscordBotConfig(
        token_env=str(raw.get("token_env", "DISCORD_BOT_TOKEN")),
        guild_id_env=str(raw.get("guild_id_env", "DISCORD_GUILD_ID")),
    )


def _as_tuple(value: Any, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    if value is None:
        return default
    if isinstance(value, str):
        return (value,)
    return tuple(str(item) for item in value)


def _as_int_tuple(value: Any, default: tuple[int, ...] = ()) -> tuple[int, ...]:
    if value is None:
        return default
    if isinstance(value, (int, str)):
        return (int(value),)
    return tuple(int(item) for item in value)
