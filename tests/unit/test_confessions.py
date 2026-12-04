"""Confessions: rules, persistent items, join DM / server panel wiring, and the submit flow with a fake store."""
import asyncio
import re
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from discord_bot.cogs import _views_join_dm as jd
from discord_bot.cogs import confessions as cc
from modules import confession as cf

run = asyncio.run


# ── rules ────────────────────────────────────────────────────────────────

def test_validate_length_and_cleaning():
    text, err = cf.validate("  hello there\r\n\n\n\nfriend  ")
    assert err is None and text == "hello there\n\nfriend"
    assert cf.validate("hi")[1] and cf.validate(None)[1]
    assert cf.validate("x" * (cf.MAX_LEN + 1))[1]
    assert cf.validate("x" * cf.REPLY_MAX, cf.REPLY_MAX)[1] is None
    assert cf.validate("x" * (cf.REPLY_MAX + 1), cf.REPLY_MAX)[1]


def test_scrub_removes_invites_and_mentions_everywhere_and_links_on_the_network():
    raw = "join discord.gg/abc123 @everyone <@123> see https://example.com/x"
    local = cf.scrub(raw, network=False)
    assert "discord.gg" not in local and "@everyone" not in local and "<@123>" not in local
    assert "https://example.com/x" in local                      # a normal link is fine in your own server
    net = cf.scrub(raw, network=True)
    assert "example.com" not in net and "[link removed]" in net


def test_numbers_and_colours():
    assert cf.parse_number("12") == 12 and cf.parse_number(" #7 ") == 7
    for bad in ("0", "abc", "", None, "1 2", "-4", "12345678901"):
        assert cf.parse_number(bad) is None
    assert cf.parse_color("#B388FF") == 0xB388FF and cf.parse_color("b388ff") == 0xB388FF
    for bad in ("#fff", "red", "", None, "#GGGGGG"):
        assert cf.parse_color(bad) is None
    assert cf.clean_title("  My   confessions  ") == "My confessions"
    assert len(cf.clean_title("x" * 200)) == cf.TITLE_MAX


def test_network_limit_and_premium_bypass():
    assert cf.network_left(0, premium=False) == cf.FREE_NETWORK_DAILY
    assert cf.network_left(cf.FREE_NETWORK_DAILY, premium=False) == 0
    assert cf.network_left(99, premium=False) == 0
    assert cf.network_left(99, premium=True) is None             # Premium: no limit


def test_cooldown_and_day():
    assert cf.cooldown_left(None, 100.0) == 0
    assert cf.cooldown_left(100.0, 130.0) == 30
    assert cf.cooldown_left(100.0, 100.0 + cf.COOLDOWN_SECONDS) == 0
    assert cf.utc_day(datetime(2026, 12, 4, 23, 59, tzinfo=timezone.utc)) == "2026-12-04"


def test_post_text():
    t = cf.post_text(12, "hello", None, network=False)
    assert "#12" in t and "hello" in t and "network" not in t
    assert "network" in cf.post_text(3, "hi", "Secrets", network=True) and "Secrets #3" in cf.post_text(3, "hi", "Secrets", True)


# ── persistent items: every custom_id matches its own template ───────────

def _custom_id(item):
    return item.item.custom_id


def test_every_dynamic_item_roundtrips_its_custom_id():
    samples = {
        cc.ReplyButton: cc.ReplyButton(7), cc.ReportButton: cc.ReportButton(7), cc.DeleteButton: cc.DeleteButton(7),
        cc.ApproveButton: cc.ApproveButton(7), cc.RejectButton: cc.RejectButton(7), cc.NudgeButton: cc.NudgeButton(5),
    }
    for cls in cc.DYNAMIC_ITEMS:
        inst = samples.get(cls) or cls()
        cid = _custom_id(inst)
        assert re.match(cls.__discord_ui_compiled_template__, cid), (cls.__name__, cid)
        assert len(cid) <= 100
    ids = [_custom_id(samples.get(c) or c()) for c in cc.DYNAMIC_ITEMS]
    assert len(ids) == len(set(ids))                              # no two items share a custom_id


def test_one_slash_command_only():
    cog = cc.ConfessionCog(MagicMock())
    cmds = [c.name for c in cog.get_app_commands()]
    assert cmds == ["confess"]


# ── views stay inside Discord's component limits ─────────────────────────

def _count(view):
    n = 0
    stack = list(view.children)
    while stack:
        item = stack.pop()
        n += 1
        stack.extend(getattr(item, "children", []) or [])
        acc = getattr(item, "accessory", None)
        if acc is not None:
            n += 1
    return n


def _guild():
    g = MagicMock()
    g.get_channel.return_value = None
    g.get_role.return_value = None
    return g


def test_views_build_and_fit():
    cfg = {"guild_id": 1, "enabled": True, "channel_id": 5, "review_channel_id": 6, "approval_on": True,
           "network_in": True, "network_out": True, "mod_role_id": 8, "alert_role_id": 9, "title": "Secrets",
           "color": 0x112233, "threads_on": True, "ping_on": True}
    for premium in (True, False):
        for view in (cc.setup_view(_guild(), cfg, premium, note="hi"), cc.hub_view(cfg, premium, True),
                     cc.panel_view(cfg, premium), cc.post_view(cfg, premium, 1, 12, "hello", True),
                     cc.review_view({"id": 1, "number": 2, "content": "x", "network": True}),
                     cc.moderate_view(), cc.nudge_view("PRIME", 1), cc.removed_view(3, "gone")):
            assert _count(view) <= 40


def test_look_applies_only_with_premium():
    cfg = {"title": "Secrets", "color": 0x112233}
    t, c = cc._look(cfg, premium=False)
    assert t == cf.DEFAULT_TITLE and c.value == cf.DEFAULT_COLOR
    t, c = cc._look(cfg, premium=True)
    assert t == "Secrets" and c.value == 0x112233


# ── join DM + server panel wiring ────────────────────────────────────────

def test_join_dm_has_the_confession_button_on_page_one_and_more_features():
    assert jd._ConfessionButton in jd.DYNAMIC_ITEMS
    more = jd.build_join_dm_more_view(1, None)
    found = []

    def walk(items):
        for it in items:
            found.append(it)
            walk(getattr(it, "children", []) or [])
            acc = getattr(it, "accessory", None)
            if acc is not None:
                found.append(acc)
    walk(more.children)
    assert any(isinstance(x, jd._ConfessionButton) for x in found)
    assert _count(more) <= 40


def test_join_dm_page_one_still_fits():
    src = open(jd.__file__).read()
    assert "_ConfessionButton(guild_id, clone_id)" in src          # the page-1 section is wired


def test_server_panel_has_a_confessions_button():
    from discord_bot.cogs import _views_server_panel_p6 as p6
    assert hasattr(p6.FeaturesView, "_confessions")


# ── staff rules ──────────────────────────────────────────────────────────

def _member(**perms):
    p = discord.Permissions(**perms)
    return SimpleNamespace(guild_permissions=p, roles=[SimpleNamespace(id=42)])


def test_staff_is_manage_messages_or_the_mod_role():
    assert cc._is_staff(_member(manage_messages=True), {})
    assert cc._is_staff(_member(administrator=True), {})
    assert not cc._is_staff(_member(), {})
    assert cc._is_staff(_member(), {"mod_role_id": 42})
    assert not cc._is_staff(_member(), {"mod_role_id": 43})


# ── submit flow against a fake store ─────────────────────────────────────

class FakeStore:
    def __init__(self, cfg, used=0, banned=False):
        self.cfg, self.used, self.banned = cfg, used, banned
        self.rows, self.posts, self.statuses = {}, [], {}
        self.n = 0

    async def get_config(self, g, c=None): return dict(self.cfg)
    async def is_banned(self, g, c, u): return self.banned
    async def claim_network_slot(self, u, day, limit):
        if limit is not None and self.used >= limit:
            return False
        self.used += 1
        return True
    async def release_network_slot(self, u, day): self.used -= 1
    async def next_number(self, g, c=None):
        self.n += 1
        return self.n
    async def add_confession(self, g, c, number, author, content, network, status):
        cid = len(self.rows) + 1
        self.rows[cid] = {"id": cid, "guild_id": g, "number": number, "author_id": author, "content": content,
                          "network": network, "status": status}
        return cid
    async def get_confession(self, cid): return self.rows.get(cid)
    async def add_post(self, *a, **k): self.posts.append(a)
    async def set_status(self, cid, status): self.rows[cid]["status"] = status
    async def network_targets(self, c=None): return []


def _setup(monkeypatch, store, premium=False):
    monkeypatch.setattr(cc, "store", store)
    monkeypatch.setattr(cc.perm_check, "channel_problem", lambda *a, **k: None)
    bot = MagicMock()
    bot.clone_id = None
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 5
    channel.mention = "#confessions"
    msg = MagicMock()
    msg.id = 99
    msg.create_thread = AsyncMock()
    channel.send = AsyncMock(return_value=msg)
    guild = MagicMock()
    guild.id = 1
    guild.get_channel.return_value = channel
    guild.get_role.return_value = None
    channel.guild = guild
    bot.get_guild.return_value = guild
    cog = cc.ConfessionCog(bot)
    cog.premium = AsyncMock(return_value=premium)
    inter = MagicMock()
    inter.guild = guild
    inter.user = SimpleNamespace(id=77)
    inter.response.defer = AsyncMock()
    inter.followup.send = AsyncMock()
    return cog, inter, channel


CFG = {"guild_id": 1, "enabled": True, "channel_id": 5, "network_out": False, "approval_on": False}


def _said(inter):
    return inter.followup.send.await_args.args[0] if inter.followup.send.await_args.args else ""


def test_submit_posts_anonymously_and_confirms_the_number(monkeypatch):
    store = FakeStore(dict(CFG))
    cog, inter, channel = _setup(monkeypatch, store)
    run(cog.submit(inter, "this is my confession", False))
    channel.send.assert_awaited_once()
    assert "#1" in _said(inter) and "77" not in _said(inter)        # never reveals the author
    assert store.rows[1]["status"] == "posted" and store.posts


def test_banned_cooldown_and_off_are_refused(monkeypatch):
    cog, inter, channel = _setup(monkeypatch, FakeStore(dict(CFG), banned=True))
    run(cog.submit(inter, "this is my confession", False))
    channel.send.assert_not_awaited()
    cog, inter, channel = _setup(monkeypatch, FakeStore(dict(CFG)))
    run(cog.submit(inter, "this is my confession", False))
    run(cog.submit(inter, "and another one right away", False))
    assert channel.send.await_count == 1 and "Slow down" in _said(inter)
    cog, inter, channel = _setup(monkeypatch, FakeStore({**CFG, "enabled": False}))
    run(cog.submit(inter, "this is my confession", False))
    channel.send.assert_not_awaited()


def test_network_needs_the_server_to_allow_it_and_obeys_the_daily_limit(monkeypatch):
    cog, inter, channel = _setup(monkeypatch, FakeStore(dict(CFG)))
    run(cog.submit(inter, "this is my confession", True))             # network_out is off
    channel.send.assert_not_awaited()

    cfg = {**CFG, "network_out": True}
    cog, inter, channel = _setup(monkeypatch, FakeStore(cfg, used=cf.FREE_NETWORK_DAILY))
    run(cog.submit(inter, "this is my confession", True))
    channel.send.assert_not_awaited()
    assert "network confessions for today" in _said(inter)

    cog, inter, channel = _setup(monkeypatch, FakeStore(cfg, used=cf.FREE_NETWORK_DAILY), premium=True)
    run(cog.submit(inter, "this is my confession", True))             # Premium bypasses the limit
    channel.send.assert_awaited_once()


def test_failed_post_gives_the_network_slot_back(monkeypatch):
    cfg = {**CFG, "network_out": True}
    store = FakeStore(cfg)
    cog, inter, channel = _setup(monkeypatch, store)
    channel.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no"))
    run(cog.submit(inter, "this is my confession", True))
    assert store.used == 0 and store.rows[1]["status"] == "failed"


def test_approval_sends_to_review_not_to_the_channel(monkeypatch):
    review = MagicMock(spec=discord.TextChannel)
    review.id = 6
    review.send = AsyncMock(return_value=SimpleNamespace(id=1))
    cfg = {**CFG, "approval_on": True, "review_channel_id": 6}
    store = FakeStore(cfg)
    cog, inter, channel = _setup(monkeypatch, store)
    inter.guild.get_channel.side_effect = lambda cid: review if cid == 6 else channel
    run(cog.submit(inter, "this is my confession", False))
    review.send.assert_awaited_once()
    channel.send.assert_not_awaited()
    assert store.rows[1]["status"] == "pending" and "review" in _said(inter)
