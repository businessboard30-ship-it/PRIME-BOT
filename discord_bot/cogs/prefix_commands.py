# path: discord_bot/cogs/prefix_commands.py
"""A Premium server's prefix: its own commands, plus built-in commands once it has saved a prefix."""

import logging
import time

import discord
from discord.ext import commands

from discord_bot.cogs import _prefix_builtins
from modules import prefix_commands as pc

logger = logging.getLogger(__name__)

CACHE_SECONDS = 60
CHANNEL_COOLDOWN_SECONDS = 2


class PrefixCommandsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._cache = {}       # guild id -> (expires, prefix, {name: response}, built-ins on)
        self._last = {}        # channel id -> time of last reply
        self._used = {}        # (guild id, user id) -> time of last built-in command

    async def _config(self, guild_id):
        now = time.monotonic()
        hit = self._cache.get(guild_id)
        if hit and hit[0] > now:
            return hit[1], hit[2], hit[3]
        clone_id = getattr(self.bot, "clone_id", None)
        prefix, cmds, builtins = pc.DEFAULT_PREFIX, {}, False
        try:
            if await pc.is_premium(guild_id, clone_id):
                prefix = await pc.get_prefix(guild_id, clone_id)
                cmds = await pc.list_commands(guild_id, clone_id)
                builtins = await pc.has_saved_prefix(guild_id, clone_id)
        except Exception:
            logger.exception("[prefix] could not load guild %s", guild_id)
        self._cache[guild_id] = (now + CACHE_SECONDS, prefix, cmds, builtins)
        return prefix, cmds, builtins

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None or not message.content:
            return
        prefix, cmds, builtins = await self._config(message.guild.id)
        name = pc.parse(message.content, prefix)
        if name is None:
            return
        response = cmds.get(name)
        now = time.monotonic()
        # An existing custom command with a built-in's name keeps working.
        if response is None:
            if builtins and name in pc.BUILTINS:
                key = (message.guild.id, message.author.id)
                if now - self._used.get(key, 0) >= CHANNEL_COOLDOWN_SECONDS:
                    self._used[key] = now
                    args = message.content[len(prefix):].split()[1:]
                    await _prefix_builtins.run(self.bot, message, name, args)
            return
        if now - self._last.get(message.channel.id, 0) < CHANNEL_COOLDOWN_SECONDS:
            return
        self._last[message.channel.id] = now
        try:
            await message.channel.send(response, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logger.debug("[prefix] reply failed", exc_info=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(PrefixCommandsCog(bot))
