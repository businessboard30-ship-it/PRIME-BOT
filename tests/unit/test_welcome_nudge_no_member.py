"""The nudge must not crash when the bot's own member isn't available (guild.me is None)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from discord_bot.cogs import welcome as w


def test_discord_py_raises_that_error_for_a_missing_member():
    state = SimpleNamespace()
    channel = discord.TextChannel.__new__(discord.TextChannel)
    channel._state, channel._overwrites = state, []
    channel.guild = SimpleNamespace(owner_id=1)
    try:
        channel.permissions_for(None)
    except AttributeError as e:
        assert "'NoneType' object has no attribute 'id'" in str(e)
    else:
        raise AssertionError("expected AttributeError")


def test_nudge_is_skipped_and_not_marked_sent(monkeypatch):
    get_config, mark = AsyncMock(return_value={"log_channel_id": 9}), AsyncMock()
    monkeypatch.setattr(w.db, "get_automod_config", get_config, raising=False)
    monkeypatch.setattr(w.db, "mark_welcome_nudge_sent", mark, raising=False)
    errors = []
    monkeypatch.setattr(w.logger, "error", errors.append)
    guild = SimpleNamespace(id=5, me=None, get_channel=lambda _c: object())
    asyncio.run(w.WelcomeCog._send_nudge(SimpleNamespace(), guild, None))
    assert not errors
    get_config.assert_not_awaited()
    mark.assert_not_awaited()          # tried again on the next daily pass
