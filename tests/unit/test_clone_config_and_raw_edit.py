import asyncio
from types import SimpleNamespace

from gateway import hooks
from discord_bot.cogs import automod


def test_gateway_only_used_for_own_identity(monkeypatch):
    monkeypatch.setattr(hooks, "get_client", lambda: SimpleNamespace(clone_id="main"))
    assert hooks.is_own_identity(None)
    assert not hooks.is_own_identity(3)


def test_uncached_edit_is_logged_but_link_preview_is_not(monkeypatch):
    sent = []

    async def cfg(*a, **k):
        return {"log_channel_id": 1}

    async def send(guild, config, embed):
        sent.append(embed)

    monkeypatch.setattr(automod.db, "get_automod_config", cfg)
    me = SimpleNamespace(bot=SimpleNamespace(clone_id=None, get_guild=lambda g: SimpleNamespace(id=g)), _send_log=send)
    data = {"author": {"username": "a"}, "content": "new", "edited_timestamp": "2026-12-24T00:00:00"}
    for d in (data, {**data, "edited_timestamp": None}):
        payload = SimpleNamespace(cached_message=None, guild_id=5, channel_id=6, message_id=7, data=d)
        asyncio.run(automod.AutomodCog.on_raw_message_edit(me, payload))
    assert len(sent) == 1
