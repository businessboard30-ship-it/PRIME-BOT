import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from discord_bot.cogs import admin


def test_owner_tools_refuse_everyone_else(monkeypatch):
    monkeypatch.setattr(admin, "DISCORD_CLONE_ADMIN_IDS", [1])
    music = SimpleNamespace(activate_pro=AsyncMock())
    cog = admin.AdminCog(SimpleNamespace(get_cog=lambda name: music))
    for user_id, calls in ((2, 0), (1, 1)):
        it = SimpleNamespace(user=SimpleNamespace(id=user_id), response=AsyncMock())
        asyncio.run(cog._run_owner_tool(it, "MusicCog", "activate_pro", None))
        assert music.activate_pro.await_count == calls
