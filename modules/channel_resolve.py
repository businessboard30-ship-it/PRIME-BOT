"""Channel options that miss the cache. discord.py raises TransformerError when a picked channel is not in the bot's
cache; here the channel is fetched from Discord first. Covers every `discord.TextChannel` (etc.) command option.
If the bot really has no access, the fetch fails and the normal error message is shown."""
import logging

import discord
from discord.app_commands import transformers

logger = logging.getLogger(__name__)


def install() -> None:
    cls = transformers.BaseChannelTransformer
    if getattr(cls, "_fetch_fallback", False):
        return
    original = cls.transform

    async def transform(self, interaction, value, /):
        try:
            return await original(self, interaction, value)
        except discord.app_commands.TransformerError:
            try:
                channel = await interaction.client.fetch_channel(value.id)
            except (discord.HTTPException, discord.InvalidData, AttributeError) as e:
                logger.warning("[channel-option] fetch of %s failed: %r", getattr(value, "id", value), e)
                channel = None
            guild = getattr(channel, "guild", None)
            # A server missing from the cache gives a bare Object as .guild: permission checks would crash, so don't use it
            if isinstance(channel, self._types) and isinstance(guild, discord.Guild) and guild.id == interaction.guild_id:
                return channel
            raise

    cls.transform = transform
    cls._fetch_fallback = True
