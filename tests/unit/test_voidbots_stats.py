import asyncio
from types import SimpleNamespace

import config
from discord_bot.cogs import voidbots_stats as vb
from modules import owner_env as oe

LISTED = 1539561247299604610


def _cog(app_id=LISTED, guilds=3, status=200, retry=0.0):
    cog = vb.VoidBotsStatsCog.__new__(vb.VoidBotsStatsCog)      # skip __init__: no task loop in tests
    cog.bot = SimpleNamespace(application_id=app_id, guilds=[0] * guilds, shard_count=None)
    cog._token, cog._payload, cog._last_try, cog._not_before = "", None, 0.0, 0.0
    cog.sent = []

    async def post(token, payload):
        cog.sent.append((token, payload))
        return status, retry
    cog._post = post
    return cog


def _env(monkeypatch, token="t1"):
    monkeypatch.setattr(config, "VOIDBOTS_TOKEN", token, raising=False)
    monkeypatch.setattr(config, "VOIDBOTS_BOT_ID", str(LISTED))


def test_posts_counts_once_then_waits(monkeypatch):
    _env(monkeypatch)
    cog = _cog()
    asyncio.run(cog.tick())
    asyncio.run(cog.tick())
    assert cog.sent == [("t1", {"server_count": 3, "shard_count": 1})]


def test_a_new_token_posts_at_once(monkeypatch):
    _env(monkeypatch)
    cog = _cog(status=401, retry=999)
    asyncio.run(cog.tick())
    _env(monkeypatch, "t2")
    asyncio.run(cog.tick())
    assert [t for t, _ in cog.sent] == ["t1", "t2"]


def test_silent_without_token_or_on_another_bot(monkeypatch):
    _env(monkeypatch, "")
    cog = _cog()
    asyncio.run(cog.tick())
    _env(monkeypatch)
    other = _cog(app_id=1)
    asyncio.run(other.tick())
    assert not cog.sent and not other.sent


def test_token_is_a_secret_live_setting():
    assert oe.BY_NAME["VOIDBOTS_TOKEN"].secret and "VOIDBOTS_TOKEN" in oe.LIVE
