from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from itertools import islice
from typing import Iterable

import requests

from .config import AlertsConfig
from .models import Job
from .models import missing_job_fields

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class AlertResult:
    attempted: bool
    succeeded: bool
    channels: dict[str, bool] = field(default_factory=dict)

    def channel_status(self, channel: str, *, enabled: bool) -> str:
        if channel in self.channels:
            return "succeeded" if self.channels[channel] else "failed"
        return "not attempted" if enabled else "disabled"


class AlertManager:
    def __init__(self, config: AlertsConfig, timeout_seconds: int = 15) -> None:
        self.config = config
        self.timeout_seconds = timeout_seconds

    def send(self, jobs: list[Job], *, warning: bool = False) -> AlertResult:
        if not jobs:
            return AlertResult(attempted=False, succeeded=True)

        attempted = False
        channel_results: dict[str, bool] = {}

        if self.config.discord.enabled:
            attempted = True
            channel_results["discord"] = self._send_discord(jobs, warning=warning)

        if not attempted:
            LOGGER.info("Discord alerts disabled; skipping webhook delivery")
            return AlertResult(attempted=False, succeeded=True)

        return AlertResult(
            attempted=True,
            succeeded=any(channel_results.values()),
            channels=channel_results,
        )

    def _send_discord(self, jobs: list[Job], *, warning: bool = False) -> bool:
        webhook_url = self._webhook_url(self.config.discord.webhook_url_env, "Discord")
        if not webhook_url:
            return False

        successes = []
        for batch in _batched(jobs, 10):
            embeds = [_discord_embed(job, warning=warning) for job in batch]
            successes.append(
                self._post_json(
                    webhook_url,
                    {
                        "content": (
                            f"Warning: {len(batch)} new job(s) missing information"
                            if warning
                            else f"{len(batch)} new matching job(s)"
                        ),
                        "embeds": embeds,
                    },
                    "Discord",
                )
            )
        return all(successes)

    def _webhook_url(self, env_var: str, channel_name: str) -> str:
        if not env_var:
            LOGGER.warning("%s alerts enabled but no webhook_url_env configured", channel_name)
            return ""
        webhook_url = os.getenv(env_var, "")
        if not webhook_url:
            LOGGER.warning("%s alerts enabled but %s is not set", channel_name, env_var)
        return webhook_url

    def _post_json(self, webhook_url: str, payload: dict, channel_name: str) -> bool:
        try:
            response = requests.post(webhook_url, json=payload, timeout=self.timeout_seconds)
            response.raise_for_status()
        except requests.RequestException:
            LOGGER.exception("%s webhook delivery failed", channel_name)
            return False
        LOGGER.info("%s webhook delivery succeeded", channel_name)
        return True


def _batched(items: list[Job], size: int) -> Iterable[list[Job]]:
    iterator = iter(items)
    while batch := list(islice(iterator, size)):
        yield batch


def _discord_embed(job: Job, *, warning: bool = False) -> dict:
    fields = [{"name": "Location", "value": job.location or "Unknown", "inline": True}]
    if warning:
        missing = ", ".join(missing_job_fields(job)) or "unknown"
        fields.append({"name": "Missing", "value": missing, "inline": True})

    embed = {
        "title": (job.title or "Untitled job")[:256],
        "description": job.company or "Unknown company",
        "fields": fields,
    }
    if job.url:
        embed["url"] = job.url
    if warning:
        embed["color"] = 16_744_960
    return embed
