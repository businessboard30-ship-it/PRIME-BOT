import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from discord_bot.cogs import counting


def _run(monkeypatch, cfg, admin=False):
    monkeypatch.setattr(counting.store, "get_config", AsyncMock(return_value=cfg))
    it = SimpleNamespace(guild_id=1, response=AsyncMock(), followup=AsyncMock(),
                         user=SimpleNamespace(guild_permissions=SimpleNamespace(manage_guild=admin)))
    cog = counting.CountingCog(SimpleNamespace(clone_id=1))
    asyncio.run(counting.CountingCog.counting_command.callback(cog, it))
    return it.followup.send.call_args


def test_member_sees_the_next_number(monkeypatch):
    call = _run(monkeypatch, {"enabled": True, "channel_id": 5, "current": 7, "high_score": 9})
    assert "<#5>" in call.args[0] and "**8**" in call.args[0]
    assert call.kwargs["ephemeral"]


def test_member_is_told_when_not_set_up(monkeypatch):
    assert "isn't set up" in _run(monkeypatch, {"enabled": False, "channel_id": None}).args[0]
