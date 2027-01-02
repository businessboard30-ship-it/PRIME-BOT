import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from discord_bot.cogs import dbl_commands as d


def _cog(monkeypatch, token="t", status=200, app_id=d.primary_bot.WELCOME_BOT_APP_ID, names=("ping", "admin")):
    monkeypatch.setenv("DBL_TOKEN", token)
    monkeypatch.setattr(d.owner_env, "refresh_live", AsyncMock())
    monkeypatch.setattr(d, "post", AsyncMock(return_value=status))
    cmds = [SimpleNamespace(name=n, to_dict=lambda tree, n=n: {"name": n}) for n in names]
    bot = SimpleNamespace(user=SimpleNamespace(id=app_id), tree=SimpleNamespace(get_commands=lambda: cmds))
    return d.DblCommands(bot)


def test_sends_once_and_leaves_out_admin(monkeypatch):
    cog = _cog(monkeypatch)
    assert asyncio.run(cog.sync_once()) == "sent"
    assert asyncio.run(cog.sync_once()) == "unchanged"
    d.post.assert_awaited_once_with("t", [{"name": "ping"}])


def test_never_sends_without_token_commands_or_the_right_bot(monkeypatch):
    for kwargs in ({"token": ""}, {"app_id": 1}, {"names": ("admin",)}):
        cog = _cog(monkeypatch, **kwargs)
        asyncio.run(cog.sync_once())
        d.post.assert_not_awaited()


def test_a_failure_does_not_raise(monkeypatch):
    cog = _cog(monkeypatch)
    d.post.side_effect = OSError("down")
    assert asyncio.run(cog.sync_once()) == "failed"
