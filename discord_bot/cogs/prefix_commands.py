# path: discord_bot/cogs/prefix_commands.py
"""Replies to a Premium server's own prefix commands (set up on the web dashboard)."""

import logging
import time

import discord
from discord.ext import commands

from modules import prefix_commands as pc

logger = logging.getLogger(__name__)

CACHE_SECONDS = 60
CHANNEL_COOLDOWN_SECONDS = 2


class PrefixCommandsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._cache = {}       # guild id -> (expires, prefix, {name: response})
        self._last = {}        # channel id -> time of last reply

    async def _config(self, guild_id):
        now = time.monotonic()
        hit = self._cache.get(guild_id)
        if hit and hit[0] > now:
            return hit[1], hit[2]
        clone_id = getattr(self.bot, "clone_id", None)
        prefix, cmds = pc.DEFAULT_PREFIX, {}
        try:
            if await pc.is_premium(guild_id, clone_id):
                prefix = await pc.get_prefix(guild_id, clone_id)
                cmds = await pc.list_commands(guild_id, clone_id)
        except Exception:
            logger.exception("[prefix] could not load guild %s", guild_id)
        self._cache[guild_id] = (now + CACHE_SECONDS, prefix, cmds)
        return prefix, cmds

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None or not message.content:
            return
        prefix, cmds = await self._config(message.guild.id)
        if not cmds:
            return
        response = cmds.get(pc.parse(message.content, prefix))
        now = time.monotonic()
        if response is None or now - self._last.get(message.channel.id, 0) < CHANNEL_COOLDOWN_SECONDS:
            return
        self._last[message.channel.id] = now
        try:
            await message.channel.send(response, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logger.debug("[prefix] reply failed", exc_info=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(PrefixCommandsCog(bot))
