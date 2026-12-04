"""Counts every slash / context-menu command run for the owner panel's "Top commands" screen (modules/command_usage.py).

No commands of its own, so it costs no slash-command slot. Successful runs arrive through discord.py's
app_command_completion event; crashes are recorded by the tree's error handler in bot.py. Counts are flushed to the
database every minute and once more on shutdown. Loaded on clones too (each row is tagged with the bot's clone id).
"""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from modules import command_usage

logger = logging.getLogger(__name__)


class CommandUsageTracker(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_prune = None

    async def cog_load(self):
        self._flush_loop.start()

    async def cog_unload(self):
        self._flush_loop.cancel()
        try:
            await command_usage.flush()
        except Exception:
            logger.debug("[command-usage] final flush skipped", exc_info=True)

    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction: discord.Interaction,
                                        command: "app_commands.Command | app_commands.ContextMenu"):
        command_usage.record(command, interaction.guild_id, getattr(self.bot, "clone_id", None), ok=True)

    @tasks.loop(seconds=60)
    async def _flush_loop(self):
        try:
            await command_usage.flush()
            today = datetime.now(timezone.utc).date()
            if self._last_prune != today:
                await command_usage.prune()
                self._last_prune = today
        except Exception:
            logger.warning("[command-usage] background flush failed", exc_info=True)

    @_flush_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(CommandUsageTracker(bot))
