from pathlib import Path

import pytest

from job_watcher.config import load_config


def test_loads_example_config() -> None:
    config = load_config(Path(__file__).resolve().parents[1] / "config.example.yaml")

    assert config.alerts.discord.webhook_url_env == "DISCORD_WEBHOOK_URL"
    assert config.health.discord_bot.token_env == "DISCORD_BOT_TOKEN"
    assert config.companies[0].name == "Example Company"
    assert config.scraping.dynamic_host_hints == ()
    assert config.scraping.browser_gated_status_codes == (401, 403, 406, 429, 503)
    assert "job" in config.scraping.job_url_hints
    assert "apply now" in config.scraping.generic_link_text
    assert "remote" in config.scraping.known_location_terms
    assert "job:location" in config.scraping.meta_location_keys


def test_missing_config_mentions_template(tmp_path) -> None:
    missing_path = tmp_path / "config.yaml"

    with pytest.raises(FileNotFoundError, match="Copy config.example.yaml"):
        load_config(missing_path)
