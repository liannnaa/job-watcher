from __future__ import annotations

import logging
import os
from typing import Any

from .config import AppConfig
from .health import HealthStore
from .health import format_health_status

LOGGER = logging.getLogger(__name__)


def run_discord_health_bot(config: AppConfig) -> None:
    try:
        import discord
        from discord import app_commands
    except ImportError as exc:
        raise RuntimeError(
            "Discord health commands require discord.py. Install it with "
            "`pip install -e '.[discord]'` or `pip install discord.py`."
        ) from exc

    token_env = config.health.discord_bot.token_env
    token = os.getenv(token_env, "").strip()
    if not token:
        raise RuntimeError(f"{token_env} is not set; add your Discord bot token to .env")

    intents = discord.Intents.default()
    client = discord.Client(intents=intents)
    tree = app_commands.CommandTree(client)

    async def send_health(interaction: Any) -> None:
        snapshot = HealthStore(config.database_path).read()
        await interaction.response.send_message(
            format_health_status(snapshot),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @tree.command(name="health", description="Show Job Watcher health")
    async def health_command(interaction: Any) -> None:
        await send_health(interaction)

    synced = False

    @client.event
    async def on_ready() -> None:
        nonlocal synced
        if synced:
            return
        guild = _guild_object(discord, config)
        if guild:
            tree.copy_global_to(guild=guild)
            commands = await tree.sync(guild=guild)
            LOGGER.info("Discord health commands synced to guild", extra={"count": len(commands)})
        else:
            commands = await tree.sync()
            LOGGER.info("Discord health commands synced globally", extra={"count": len(commands)})
        synced = True
        LOGGER.info("Discord health bot ready", extra={"user": str(client.user)})

    client.run(token)


def _guild_object(discord, config: AppConfig):
    guild_id_env = config.health.discord_bot.guild_id_env
    guild_id = os.getenv(guild_id_env, "").strip()
    if not guild_id:
        return None
    try:
        return discord.Object(id=int(guild_id))
    except ValueError as exc:
        raise RuntimeError(f"{guild_id_env} must be a numeric Discord server ID") from exc
