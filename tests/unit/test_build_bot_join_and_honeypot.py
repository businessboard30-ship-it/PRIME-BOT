"""Build Bot on page 1 of the join DM, and on every honeypot panel (the trap-channel notice and the admin panel),
with a one-time sweep that edits notices that were already posted."""
import asyncio
import importlib
import sys
import types
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from discord_bot.cogs import _views_join_dm as jd

HP = "discord_bot.cogs.honeypot"


def run(c):
    return asyncio.run(c)


def ids(view):
    return [getattr(c, "custom_id", None) or "" for c in view.walk_children()]


# ---------- join DM ----------
def test_build_bot_is_on_the_first_page_of_the_join_dm():
    keys = list(jd.FEATURE_TOGGLES)
    assert "build_bot" in keys[:jd.FEATURES_PER_PAGE]
    page1 = jd.build_join_dm_view(5, clone_id=None, feature_keys=keys, page=0, intro="x")
    assert any(i.startswith("join_dm_feat:5:-:build_bot") or ":build_bot" in i for i in ids(page1))


def test_build_bot_is_on_page_one_only_and_pages_still_add_up():
    keys = list(jd.FEATURE_TOGGLES)
    pages = [jd.build_join_dm_view(5, clone_id=None, feature_keys=keys, page=p, intro="x") for p in range(jd._paginate(keys)[1])]
    holders = [n for n, v in enumerate(pages) if any(":build_bot" in i for i in ids(v))]
    assert holders == [0]
    assert keys[0] == "go_premium"          # Premium stays first, Build Bot right after it


# ---------- honeypot ----------
class FakeDB:
    def __init__(self):
        self.rows = []

    async def list_honeypot_notices(self, clone_id=None):
        return list(self.rows)


@pytest.fixture()
def hp(monkeypatch):
    fake = FakeDB()
    dbm = types.ModuleType("database")
    dbm.db = fake; dbm.get_pool = lambda *a, **k: None      # the Build Bot button's module imports get_pool
    monkeypatch.setitem(sys.modules, "database", dbm)
    sys.modules.pop(HP, None)
    mod = importlib.import_module(HP)
    mod.fake = fake
    mod.NOTICE_SWEEP_PAUSE = 0
    yield mod
    sys.modules.pop(HP, None)


def test_the_trap_channel_notice_carries_the_build_bot_button(hp):
    view = hp._warning_view("ban", None)
    assert any(i.startswith("bb:open:") for i in ids(view))
    assert "DO NOT POST HERE" in "\n".join(c.content for c in view.walk_children() if isinstance(c, discord.ui.TextDisplay))


def test_the_notice_button_keeps_the_clone_in_its_id(hp):
    assert any(i == "bb:open:7" for i in ids(hp._warning_view("ban", 7)))


def test_the_admin_panel_carries_the_build_bot_button(hp):
    g = MagicMock(); g.id = 5000
    g.get_channel = MagicMock(return_value=MagicMock())
    g.me.guild_permissions = discord.Permissions.all()
    cfg = {"guild_id": 5000, "clone_id": None, "channel_id": 6000, "enabled": True, "action": "ban", "delete_seconds": 86400}
    assert any(i.startswith("bb:open:") for i in ids(hp.build_panel(g, None, cfg, premium=False)))


def test_has_build_bot_button_sees_it_nested(hp):
    inner = types.SimpleNamespace(custom_id="bb:open:-", children=[])
    msg = types.SimpleNamespace(components=[types.SimpleNamespace(custom_id=None, children=[types.SimpleNamespace(custom_id=None, children=[inner])])])
    assert hp._has_build_bot_button(msg) is True
    assert hp._has_build_bot_button(types.SimpleNamespace(components=[types.SimpleNamespace(custom_id="x", children=[])])) is False


def _world(hp, states):
    """states: {guild_id: 'old' | 'has' | 'gone' | 'foreign' | 'noguild'} -> (bot, messages)."""
    bot = MagicMock(); bot.user.id = 99
    messages, guilds = {}, {}
    for gid, state in states.items():
        hp.fake.rows.append({"guild_id": gid, "clone_id": None, "channel_id": gid + 1, "action": "ban", "warning_message_id": gid + 2})
        if state == "noguild":
            continue
        msg = MagicMock()
        msg.author.id = 1 if state == "foreign" else 99
        msg.edit = AsyncMock()
        msg.components = [types.SimpleNamespace(custom_id="bb:open:-", children=[])] if state == "has" else []
        messages[gid] = msg
        channel = MagicMock()
        if state == "gone":
            channel.fetch_message = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "gone"))
        else:
            channel.fetch_message = AsyncMock(return_value=msg)
        channel.send = AsyncMock()
        guild = MagicMock(); guild.get_channel = MagicMock(return_value=channel)
        guilds[gid] = (guild, channel)
    bot.get_guild = MagicMock(side_effect=lambda gid: guilds.get(gid, (None, None))[0])
    return bot, messages, guilds


def test_the_sweep_edits_old_notices_only(hp):
    bot, msgs, guilds = _world(hp, {10: "old", 20: "has", 30: "gone", 40: "foreign", 50: "noguild"})
    assert run(hp.carry_build_bot_on_notices(bot, None)) == 1
    msgs[10].edit.assert_awaited_once()
    assert any(i.startswith("bb:open:") for i in ids(msgs[10].edit.await_args.kwargs["view"]))
    for g in (20, 40):
        msgs[g].edit.assert_not_awaited()                       # already has it / not our message
    guilds[30][1].send.assert_not_awaited()                      # a missing notice is never re-posted by the sweep


def test_a_second_sweep_edits_nothing_once_notices_carry_the_button(hp):
    bot, msgs, _ = _world(hp, {10: "old"})
    assert run(hp.carry_build_bot_on_notices(bot, None)) == 1
    msgs[10].components = [types.SimpleNamespace(custom_id="bb:open:-", children=[])]
    assert run(hp.carry_build_bot_on_notices(bot, None)) == 0
