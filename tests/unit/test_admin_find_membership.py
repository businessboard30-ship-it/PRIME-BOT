"""/admin find: a person result also lists servers they are IN (not just own)."""
import asyncio
import types

import discord

from discord_bot.cogs.lookup import LookupCog


class G:
    def __init__(self, gid, name, members=(), chunked=True, fetchable=()):
        self.id, self.name, self.member_count, self.chunked = gid, name, 10, chunked
        self._m, self._f = set(members), set(fetchable)

    def get_member(self, uid):
        return object() if uid in self._m else None

    async def fetch_member(self, uid):
        if uid in self._f:
            return object()
        raise discord.HTTPException(types.SimpleNamespace(status=404, reason="nf"), "Unknown Member")


def _cog(guilds):
    return LookupCog(types.SimpleNamespace(guilds=guilds))


def test_cached_member_found_and_sorted():
    c = _cog([G(2, "Zed", {7}), G(1, "alpha", {7}), G(3, "Other", {8})])
    r = asyncio.run(c._guilds_user_is_in(7))
    assert [g.id for g in r] == [1, 2]


def test_unchunked_guild_falls_back_to_rest_and_404_is_not_a_member():
    c = _cog([G(1, "A", chunked=False, fetchable={7}), G(2, "B", chunked=False)])
    r = asyncio.run(c._guilds_user_is_in(7))
    assert [g.id for g in r] == [1]


def test_rest_fallback_is_capped():
    guilds = [G(i, f"g{i}", chunked=False, fetchable={7}) for i in range(80)]
    r = asyncio.run(_cog(guilds)._guilds_user_is_in(7))
    assert len(r) == 50
