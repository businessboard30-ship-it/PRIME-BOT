"""No level-up channel, no activity XP."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from discord_bot.cogs import leveling as lv
from discord_bot.cogs import voice_xp as vx
from modules.leveling import has_xp_channel

GUILD = SimpleNamespace(id=1, get_channel=lambda cid: object() if cid == 10 else None)


@pytest.mark.parametrize("config, expected", [
    ({"announce_channel_id": 10}, True),
    ({"announce_channel_id": None}, False),
    ({"announce_channel_id": 99}, False),      # deleted channel
    ({}, False),
])
def test_has_xp_channel(config, expected):
    assert has_xp_channel(GUILD, config) is expected


@pytest.mark.asyncio
async def test_message_xp_skipped_without_channel(monkeypatch):
    add_xp = AsyncMock()
    monkeypatch.setattr(lv.db, "get_leveling_config", AsyncMock(return_value={"announce_channel_id": None}), raising=False)
    monkeypatch.setattr(lv.db, "add_xp", add_xp, raising=False)
    message = SimpleNamespace(author=SimpleNamespace(id=2, bot=False), guild=GUILD)
    await lv.LevelingCog.on_message(SimpleNamespace(bot=SimpleNamespace(clone_id=None)), message)
    add_xp.assert_not_awaited()


@pytest.mark.asyncio
async def test_voice_xp_skipped_and_not_back_paid_without_channel(monkeypatch):
    add_xp = AsyncMock()
    monkeypatch.setattr(vx.db, "get_leveling_config", AsyncMock(return_value={"announce_channel_id": None}), raising=False)
    monkeypatch.setattr(vx.db, "add_xp", add_xp, raising=False)
    key = (1, None, 2)
    cog = SimpleNamespace(bot=SimpleNamespace(get_guild=lambda gid: GUILD),
                          _joined_at={key: vx.discord.utils.utcnow() - timedelta(minutes=5)}, _minutes_paid={key: 0})
    await vx.VoiceXPCog._settle(cog, 1, None, 2, {"xp_per_minute": 10})
    add_xp.assert_not_awaited()
    assert cog._minutes_paid[key] > 0
