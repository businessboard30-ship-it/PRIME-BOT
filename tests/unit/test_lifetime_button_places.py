"""The lifetime button on the join DM, including from a DM and after the DM is rebuilt."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from discord_bot.cogs import _views_join_dm as jd
from discord_bot.cogs import _views_premium as vp
from discord_bot.cogs._views_terms import TermsLifetimeButton


def _ids(view):
    return [getattr(c, "custom_id", None) for c in view.walk_children()]


def test_join_dm_has_it_from_page_two_because_page_one_is_full():
    async def go():
        first, second = (jd.build_join_dm_view(5, None, list(jd.FEATURE_TOGGLES), page=p) for p in (0, 1))
        assert "terms_lifetime:5" not in _ids(first) and "terms_lifetime:5" in _ids(second)
        assert len(list(second.walk_children())) <= 40
    asyncio.run(go())


def test_works_from_a_dm(monkeypatch):
    checkout = AsyncMock()
    monkeypatch.setattr(vp, "_start_plan_checkout", checkout)
    guild = object()
    interaction = SimpleNamespace(guild_id=None, guild=None, client=SimpleNamespace(clone_id=None, get_guild=lambda _g: guild),
                                  response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                                  followup=SimpleNamespace(send=AsyncMock()))
    asyncio.run(TermsLifetimeButton(5).callback(interaction))
    checkout.assert_awaited_once_with(interaction, guild, None, "premium_lifetime")
