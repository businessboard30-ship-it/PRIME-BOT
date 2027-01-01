"""Posts an alert to a shared #rate-limit-alerts channel in the support server whenever the bot (or any clone in this
process) is rate limited by Discord. The channel is created automatically, private to staff, and re-created if deleted.

How it works: discord.py already logs every rate limit it hits (REST 429s on discord.http, IDENTIFY/gateway limits on
discord.gateway). A logging handler feeds those lines into a batcher; a loop posts at most one digest a minute and
re-announces the same kind of limit at most every 10 minutes, so an alert storm can't itself cause more rate limiting.
Main bot only: clones share this process and log through the same loggers."""

from __future__ import annotations

from modules import primary_bot
import logging
from typing import Optional

import discord
from discord.ext import commands, tasks

import config
from modules import rate_limit_alerts as rl

logger = logging.getLogger(__name__)
_WATCHED = ("discord.http", "discord.gateway", "discord.client")


class _Handler(logging.Handler):
    def __init__(self, cog: "RateLimitAlertsCog"):
        super().__init__(level=logging.WARNING)
        self.cog = cog

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if self.cog.sending:           # never react to limits caused by our own alert
                return
            self.cog.batcher.add(record.name, record.getMessage())
        except Exception:
            pass


class RateLimitAlertsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.batcher = rl.Batcher()
        self.sending = False
        self._channel_id: Optional[int] = None
        self._handler = _Handler(self)
        for name in _WATCHED:
            lg = logging.getLogger(name)
            lg.addHandler(self._handler)     # discord.py logs its rate limits at WARNING, so no level change needed
        self._loop.start()

    async def cog_unload(self):
        self._loop.cancel()
        for name in _WATCHED:
            logging.getLogger(name).removeHandler(self._handler)

    async def _ensure_channel(self) -> Optional[discord.TextChannel]:
        guild = self.bot.get_guild(config.DISCORD_SUPPORT_SERVER_ID) if config.DISCORD_SUPPORT_SERVER_ID else None
        if guild is None:
            return None
        ch = guild.get_channel(self._channel_id) if self._channel_id else None
        if ch is None:
            ch = discord.utils.get(guild.text_channels, name=rl.CHANNEL_NAME)
        if ch is None:
            me = guild.me
            if me is None or not me.guild_permissions.manage_channels:
                logger.warning("[rate-limit-alerts] need Manage Channels in the support server to create #%s", rl.CHANNEL_NAME)
                return None
            overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
                          me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)}
            try:
                ch = await guild.create_text_channel(rl.CHANNEL_NAME, topic=rl.CHANNEL_TOPIC, overwrites=overwrites,
                                                     reason="Auto-created for rate limit alerts")
            except (discord.Forbidden, discord.HTTPException):
                logger.warning("[rate-limit-alerts] could not create #%s", rl.CHANNEL_NAME, exc_info=True)
                return None
        self._channel_id = ch.id
        return ch

    @tasks.loop(seconds=rl.FLUSH_EVERY)
    async def _loop(self):
        rows = self.batcher.take()
        if not rows:
            return
        self.sending = True
        try:
            ch = await self._ensure_channel()
            if ch is not None:
                await ch.send(rl.render(rows), allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            logger.warning("[rate-limit-alerts] couldn't post the digest", exc_info=True)
        finally:
            self.sending = False

    @_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    if not primary_bot.is_primary(getattr(bot, "clone_id", None)):     # main bot only
        return
    await bot.add_cog(RateLimitAlertsCog(bot))
