import asyncio
import types

import discord_bot.cogs.leveling as lv


def _cog(calls):
    cog = lv.LevelingCog.__new__(lv.LevelingCog)
    cog.bot = types.SimpleNamespace(clone_id=None)
    return cog


class _Db:
    def __init__(self):
        self.calls = []

    async def get_xp(self, *a, **k):
        self.calls.append("get_xp")
        return {"total_xp": 0, "level": 0}

    async def get_leveling_config(self, *a, **k):
        self.calls.append("cfg")
        return {"xp_rate": "default", "card_style": "off", "announce_channel_id": 7}

    async def get_active_xp_boost(self, *a, **k):
        self.calls.append("boost")

    async def get_active_guild_xp_boost(self, *a, **k):
        self.calls.append("gboost")

    async def add_xp(self, *a, **k):
        self.calls.append("add_xp")
        return {"level": 0, "total_xp": 20}

    async def recompute_clan_chiefs(self, *a, **k):
        return []


def _msg():
    return types.SimpleNamespace(author=types.SimpleNamespace(bot=False, id=5), guild=types.SimpleNamespace(id=9, get_channel=lambda _c: object()), channel=None)


def test_second_message_inside_cooldown_makes_no_database_calls(monkeypatch):
    fake = _Db()
    monkeypatch.setattr(lv, "db", fake)
    monkeypatch.setattr(lv, "_recent_xp", {})

    async def vote(_u):
        return 1.0

    async def noop(*a, **k):
        return None
    monkeypatch.setattr(lv, "_vote_boost_multiplier", vote)
    cog = _cog(fake)
    monkeypatch.setattr(lv.LevelingCog, "_track_godhood_activity", noop, raising=False)
    loop = asyncio.new_event_loop()
    loop.run_until_complete(cog.on_message(_msg()))
    first = list(fake.calls)
    assert "add_xp" in first and "get_xp" not in first      # add_xp returns the total, no separate read
    fake.calls.clear()
    loop.run_until_complete(cog.on_message(_msg()))
    assert fake.calls == []  # nothing hit the database


def test_cooldown_expiry_and_denied_grant(monkeypatch):
    monkeypatch.setattr(lv, "_recent_xp", {})
    key = (1, 2, None)
    assert not lv._xp_on_local_cooldown(key)
    lv._note_xp_granted(key)
    assert lv._xp_on_local_cooldown(key)
    lv._recent_xp[key] -= lv.XP_COOLDOWN_SECONDS + 1  # a minute later
    assert not lv._xp_on_local_cooldown(key)
