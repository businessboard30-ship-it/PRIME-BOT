from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.app_commands import transformers

from modules import channel_resolve

channel_resolve.install()


def _run(fetched):
    t = transformers.BaseChannelTransformer(discord.TextChannel)
    client = SimpleNamespace(fetch_channel=AsyncMock(return_value=fetched))
    interaction = SimpleNamespace(client=client, guild_id=1)
    value = SimpleNamespace(id=5, resolve=lambda: None)
    return t.transform(interaction, value)


def _channel(guild_id):
    guild = MagicMock(spec=discord.Guild)
    guild.id = guild_id
    channel = MagicMock(spec=discord.TextChannel)
    channel.guild = guild
    return channel


@pytest.mark.asyncio
async def test_uncached_channel_is_fetched():
    channel = _channel(1)
    assert await _run(channel) is channel


@pytest.mark.asyncio
@pytest.mark.parametrize("fetched", [None, _channel(2)])
async def test_inaccessible_or_foreign_channel_still_errors(fetched):
    with pytest.raises(discord.app_commands.TransformerError):
        await _run(fetched)
