"""Server Pages: makes sure every server this bot is in has a page (an UNPUBLISHED draft until an admin publishes it), keeps its
name / icon / size snapshot fresh, and hides the page the moment the bot leaves. See docs/SERVER_PAGES_PLAN.md.

Deleting the data after the bot is gone is modules/data_purge.py's job (it finds every table with a guild_id column, 14 day grace)."""
import asyncio
import logging

import discord
from discord.ext import commands

from modules import server_pages_store as store

logger = logging.getLogger(__name__)


class ServerPagesCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._backfilled = False

    @property
    def _clone_id(self):
        return getattr(self.bot, "clone_id", None)

    async def _sync(self, guild: discord.Guild) -> None:
        try:
            await store.ensure_page(guild.id, self._clone_id, guild.name, guild.icon.url if guild.icon else None, guild.member_count)
        except Exception:
            logger.warning("[server-pages] could not create/sync the page for guild %s", guild.id, exc_info=True)

    async def _backfill(self) -> None:
        for guild in list(self.bot.guilds):
            await self._sync(guild)
            await asyncio.sleep(0.05)                       # gentle on the database for big bots
        logger.info("[server-pages] checked %s server(s)", len(self.bot.guilds))

    @commands.Cog.listener()
    async def on_ready(self):
        if not self._backfilled:
            self._backfilled = True
            asyncio.create_task(self._backfill())

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        await self._sync(guild)

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild):
        if before.name != after.name or before.icon != after.icon:
            await self._sync(after)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        try:
            await store.mark_bot_absent(guild.id, self._clone_id)
        except Exception:
            logger.warning("[server-pages] could not hide the page for guild %s", guild.id, exc_info=True)


async def setup(bot):
    await bot.add_cog(ServerPagesCog(bot))
