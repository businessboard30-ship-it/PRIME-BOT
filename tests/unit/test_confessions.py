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
    async def forget_images(self, cid): return []
    async def images_of(self, cid): return []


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
    guild.name = "Test Server"                 # a fixed name: a MagicMock repr has a random number that can contain '77'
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


def test_approval_is_gone_confessions_post_straight_away(monkeypatch):
    review = MagicMock(spec=discord.TextChannel)
    review.id = 6
    review.send = AsyncMock(return_value=SimpleNamespace(id=1))
    cfg = {**CFG, "approval_on": True, "review_channel_id": 6}        # an old server that had approval on
    store = FakeStore(cfg)
    cog, inter, channel = _setup(monkeypatch, store)
    inter.guild.get_channel.side_effect = lambda cid: review if cid == 6 else channel
    run(cog.submit(inter, "this is my confession", False))
    channel.send.assert_awaited_once()
    review.send.assert_not_awaited()
    assert store.rows[1]["status"] == "posted" and "#1" in _said(inter)


# ═════════════════ pictures + spawns ═════════════════

import io as _io

from modules import confession_images as ci


def _png(size=(40, 30), color="red", exif=False):
    from PIL import Image
    buf = _io.BytesIO()
    im = Image.new("RGB", size, color)
    if exif:
        e = Image.Exif()
        e[0x010F] = "SecretPhone"                       # camera make
        im.save(buf, "JPEG", exif=e)
    else:
        im.save(buf, "PNG")
    return buf.getvalue()


def test_picture_limits_and_upload_checks():
    assert ci.image_limit(False) == 1 and ci.image_limit(True) == 5
    assert ci.check_upload("a.png", "image/png", 10) is None
    assert ci.check_upload("a.gif", "image/gif", 10)
    assert ci.check_upload("a.png", "application/pdf", 10)
    assert ci.check_upload("a.png", "image/png", ci.MAX_BYTES + 1)
    assert ci.file_name(7, 0, "jpg") == "confession_7_1.jpg"        # never the uploader's own file name


def test_clean_image_drops_camera_data_and_rejects_junk():
    from PIL import Image
    data, ext = ci.clean_image(_png(exif=True))
    assert ext == "jpg"
    assert not Image.open(_io.BytesIO(data)).getexif()               # the camera make is gone
    png, ext = ci.clean_image(_png())
    assert ext == "jpg" and Image.open(_io.BytesIO(png)).size == (40, 30)
    try:
        ci.clean_image(b"not a picture")
        assert False
    except ValueError:
        pass


def test_spawn_intervals():
    assert cf.clean_interval("60") == 60 and cf.clean_interval(999) == cf.DEFAULT_SPAWN_INTERVAL
    assert cf.clean_interval(None) == cf.DEFAULT_SPAWN_INTERVAL
    assert cf.interval_label(30) == "every 30 minutes" and cf.interval_label(60) == "every hour"
    assert cf.interval_label(360) == "every 6 hours"
    assert "throwback" in cf.spawn_text(4, "hi", None) and "#4" in cf.spawn_text(4, "hi", None)


def test_picture_and_spawn_views_fit():
    cfg = {"guild_id": 1, "enabled": True, "channel_id": 5, "spawn_on": True, "spawn_interval_minutes": 120,
           "images_on": True}
    names = [f"confession_1_{i}.jpg" for i in range(1, 6)]
    for view in (cc.post_view(cfg, True, 1, 2, "hello", False, image_names=names),
                 cc.post_view(cfg, True, 1, 2, "hello", False, image_names=names[:1], spawn=True),
                 cc.review_view({"id": 1, "number": 2, "content": "x", "network": False}, image_names=names),
                 cc.spawn_view(cfg), cc.setup_view(_guild(), cfg, True)):
        assert _count(view) <= 40
    # the picture gallery is inside the post
    assert any(isinstance(c, discord.ui.MediaGallery) for c in cc.post_view(cfg, True, 1, 2, "x", False, image_names=names).children[0].children)


class _Att:
    def __init__(self, name="a.png", ctype="image/png", data=None):
        self.filename, self.content_type = name, ctype
        self._data = data if data is not None else _png()
        self.size = len(self._data)

    async def read(self):
        return self._data


class PicStore(FakeStore):
    def __init__(self, cfg, **kw):
        super().__init__(cfg, **kw)
        self.images, self.purged = [], []
        self.spawn_pick = None
        self.marked, self.saved = [], {}

    async def add_image(self, cid, g, clone, idx, ext, ch, msg): self.images.append((cid, idx, ext, ch, msg))
    async def images_of(self, cid):
        return [{"idx": i, "ext": e, "channel_id": c, "message_id": m} for (x, i, e, c, m) in self.images if x == cid]
    async def forget_images(self, cid):
        rows = await self.images_of(cid)
        self.images = [r for r in self.images if r[0] != cid]
        self.purged.append(cid)
        return rows
    async def pick_spawn(self, g, c=None, min_age_minutes=60): return self.spawn_pick
    async def mark_spawned(self, cid): self.marked.append(cid)
    async def release_spawn(self, cid, prev): self.released = getattr(self, 'released', []) + [cid]
    async def set_config(self, g, c=None, **f):
        self.cfg.update(f)
        self.saved.update(f)
        return dict(self.cfg)


def _with_storage(cog):
    storage = MagicMock()
    sent = SimpleNamespace(id=555)
    storage.id = 900
    storage.send = AsyncMock(return_value=sent)
    cog._storage = AsyncMock(return_value=storage)
    return storage


def test_a_free_server_takes_one_picture_and_stores_it_in_the_storage_channel(monkeypatch):
    store = PicStore({**CFG, "images_on": True})
    cog, inter, channel = _setup(monkeypatch, store)
    storage = _with_storage(cog)
    run(cog.submit(inter, "this is my confession", False, [_Att()]))
    storage.send.assert_awaited_once()
    caption = storage.send.await_args.kwargs["content"]
    assert "confession #1" in caption and "77" not in caption        # names the confession, never the writer
    assert store.images and store.images[0][3:] == (900, 555)
    sent_files = channel.send.await_args.kwargs["files"]
    assert len(sent_files) == 1 and sent_files[0].filename == "confession_1_1.jpg"


def test_free_refuses_two_pictures_premium_allows_five(monkeypatch):
    store = PicStore({**CFG, "images_on": True})
    cog, inter, channel = _setup(monkeypatch, store)
    _with_storage(cog)
    run(cog.submit(inter, "this is my confession", False, [_Att(), _Att()]))
    channel.send.assert_not_awaited()
    assert "1 picture" in _said(inter) and "Premium" in _said(inter)

    cog, inter, channel = _setup(monkeypatch, PicStore({**CFG, "images_on": True}), premium=True)
    _with_storage(cog)
    run(cog.submit(inter, "this is my confession", False, [_Att() for _ in range(5)]))
    assert len(channel.send.await_args.kwargs["files"]) == 5
    cog, inter, channel = _setup(monkeypatch, PicStore({**CFG, "images_on": True}), premium=True)
    _with_storage(cog)
    run(cog.submit(inter, "this is my confession", False, [_Att() for _ in range(6)]))
    channel.send.assert_not_awaited()


def test_pictures_off_bad_files_and_no_storage_are_refused(monkeypatch):
    cog, inter, channel = _setup(monkeypatch, PicStore({**CFG, "images_on": False}))
    _with_storage(cog)
    run(cog.submit(inter, "this is my confession", False, [_Att()]))
    channel.send.assert_not_awaited() and "off" in _said(inter)

    cog, inter, channel = _setup(monkeypatch, PicStore({**CFG, "images_on": True}))
    _with_storage(cog)
    run(cog.submit(inter, "this is my confession", False, [_Att("virus.exe", "application/octet-stream")]))
    channel.send.assert_not_awaited()
    run(cog.submit(inter, "this is my confession", False, [_Att(data=b"junk")]))
    channel.send.assert_not_awaited()

    cog, inter, channel = _setup(monkeypatch, PicStore({**CFG, "images_on": True}))
    cog._storage = AsyncMock(return_value=None)
    run(cog.submit(inter, "this is my confession", False, [_Att()]))
    channel.send.assert_not_awaited()
    assert "storage" in _said(inter)


def test_a_failed_post_deletes_the_stored_picture_row(monkeypatch):
    store = PicStore({**CFG, "images_on": True})
    cog, inter, channel = _setup(monkeypatch, store)
    _with_storage(cog)
    channel.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no"))
    run(cog.submit(inter, "this is my confession", False, [_Att()]))
    assert store.rows[1]["status"] == "failed" and store.purged == [1] and not store.images


def test_a_picture_confession_posts_at_once_with_its_picture_even_if_approval_was_on(monkeypatch):
    store = PicStore({**CFG, "images_on": True, "approval_on": True, "review_channel_id": 6})
    cog, inter, channel = _setup(monkeypatch, store)
    _with_storage(cog)
    run(cog.submit(inter, "this is my confession", False, [_Att()]))
    assert store.images and channel.send.await_args.kwargs["files"]
    assert store.rows[1]["status"] == "posted"


def test_taking_a_confession_down_deletes_its_stored_pictures(monkeypatch):
    store = PicStore(dict(CFG))
    store.images = [(1, 0, "jpg", 900, 555)]
    cog, inter, channel = _setup(monkeypatch, store)

    async def posts(cid, kind=None): return []
    store.posts_of = posts
    run(cog.take_down({"id": 1, "number": 1}, "gone"))
    assert store.purged == [1] and not store.images


def test_spawn_reposts_the_longest_waiting_confession_with_its_pictures(monkeypatch):
    store = PicStore({**CFG})
    store.spawn_pick = {"id": 4, "number": 9, "content": "an old secret", "guild_id": 1}
    cog, inter, channel = _setup(monkeypatch, store)
    cog.load_images = AsyncMock(return_value=[("confession_4_1.jpg", b"x")])
    guild = channel.guild
    assert run(cog._spawn_one(guild, dict(store.cfg))) == 9
    kw = channel.send.await_args.kwargs
    assert kw["files"][0].filename == "confession_4_1.jpg"
    assert not getattr(store, 'released', []) and store.posts and store.posts[-1][3] == 99   # pick_spawn claims it, nothing to give back
    store.spawn_pick = None
    assert run(cog._spawn_one(guild, dict(store.cfg))) is None        # empty archive: nothing posted


def test_a_failed_spawn_gives_the_claimed_confession_back(monkeypatch):
    import discord
    store = PicStore({**CFG})
    store.spawn_pick = {"id": 4, "number": 9, "content": "an old secret", "guild_id": 1, "prev_spawned_at": None}
    cog, inter, channel = _setup(monkeypatch, store)
    cog.load_images = AsyncMock(return_value=[])
    channel.send = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500, reason="x"), "boom"))
    assert run(cog._spawn_one(channel.guild, dict(store.cfg))) is None
    assert store.released == [4] and not store.posts


def test_spawn_now_has_a_cooldown_and_restarts_the_clock(monkeypatch):
    store = PicStore({**CFG})
    store.spawn_pick = {"id": 4, "number": 9, "content": "an old secret", "guild_id": 1}
    cog, inter, channel = _setup(monkeypatch, store)
    cog.load_images = AsyncMock(return_value=[])
    guild = channel.guild
    assert "#9" in run(cog.spawn_now(guild)) and "last_spawn_at" in store.saved
    assert "minute" in run(cog.spawn_now(guild))
    channel.send.assert_awaited_once()


def test_spawn_pass_restarts_the_clock_even_when_nothing_spawned(monkeypatch):
    store = PicStore({**CFG, "spawn_on": True})
    store.cfg["guild_id"] = 1

    async def due(c=None): return [dict(store.cfg)]
    store.due_spawns = due
    cog, inter, channel = _setup(monkeypatch, store)
    monkeypatch.setattr(cc.asyncio, "sleep", AsyncMock())
    from modules import guild_activity
    monkeypatch.setattr(guild_activity, "is_sleeping", lambda *a, **k: False)
    store.spawn_pick = None
    assert run(cog.spawn_pass()) == 0
    assert "last_spawn_at" in store.saved                              # retried one interval later, not every 5 minutes


def test_confess_modal_has_an_upload_box_only_when_allowed():
    m = cc.ConfessModal(False, 5)
    comps = m.to_components()
    assert [c["type"] for c in comps] == [18, 18]                         # both are labelled boxes
    assert comps[1]["component"]["type"] == 19 and comps[1]["component"]["max_values"] == 5
    assert comps[1]["component"]["required"] is False
    assert len(cc.ConfessModal(False, 1).to_components()) == 2
    assert len(cc.ConfessModal(False, 0).to_components()) == 1            # pictures off
    assert len(cc.ConfessModal(True, 5).to_components()) == 1             # never on the network


# ═════════════════ pull buttons + panel refresh ═════════════════

def _items(view):
    """Every button/select inside a Components V2 view, in order."""
    out, stack = [], list(view.children)
    while stack:
        node = stack.pop(0)
        if isinstance(node, discord.ui.ActionRow):
            out.extend(node.children)
        elif hasattr(node, "children"):
            stack = list(node.children) + stack
    return out


class PullStore(PicStore):
    def __init__(self, cfg, **kw):
        super().__init__(cfg, **kw)
        self.pulls, self.due_panels = [], []

    async def pick_pull(self, g, c=None, scope="server", exclude_ids=()):
        self.pulls.append((scope, list(exclude_ids)))
        pool = getattr(self, "pool", {}).get(scope)
        return pool

    async def panels_to_refresh(self, c, version, limit=30): return list(self.due_panels)


NET = {"guild_id": 1, "enabled": True, "channel_id": 5, "network_in": True, "network_out": True}


def _pull_inter(inter):
    inter.user = SimpleNamespace(id=77)
    inter.delete_original_response = AsyncMock()
    return inter


def test_panel_has_the_pull_buttons():
    def ids(cfg):
        return [_custom_id(i) for i in _items(cc.panel_view(cfg, False))]
    assert "conf:pull" in ids({"guild_id": 1, "enabled": True, "channel_id": 5})
    assert "conf:pullnet" not in ids({"guild_id": 1, "enabled": True, "channel_id": 5})
    full = ids({**NET, "alert_role_id": 9})
    assert "conf:pull" in full and "conf:pullnet" in full and len(full) <= 5     # one action row holds 5


def test_setup_no_longer_offers_approval_or_a_review_picker():
    ids = [_custom_id(i) for i in _items(cc.setup_view(_guild(), {**CFG, "approval_on": True}, False))]
    assert "conf:s:approval" not in ids and "conf:s:review" not in ids


def test_pull_posts_a_random_archive_confession_with_buttons(monkeypatch):
    store = PullStore({**CFG})
    store.pool = {"server": {"id": 4, "number": 9, "content": "an old secret", "guild_id": 1}}
    cog, inter, channel = _setup(monkeypatch, store)
    cog.load_images = AsyncMock(return_value=[("confession_4_1.jpg", b"x")])
    run(cog.pull(_pull_inter(inter), "server"))
    kw = channel.send.await_args.kwargs
    assert kw["files"][0].filename == "confession_4_1.jpg"
    assert store.posts and store.posts[-1][3] == 99
    inter.delete_original_response.assert_awaited_once()               # only the public post is left, nothing private
    # the same server doesn't get the same confession again right away
    inter.user = SimpleNamespace(id=78)
    cog._pull_at.clear()
    run(cog.pull(inter, "server"))
    assert store.pulls[-1][1] == [4]


def test_pull_from_network_needs_receive_on_and_never_loads_pictures(monkeypatch):
    store = PullStore({**CFG, "network_in": False})
    cog, inter, channel = _setup(monkeypatch, store)
    run(cog.pull(_pull_inter(inter), "network"))
    channel.send.assert_not_awaited()
    assert "Receive" in _said(inter)

    store = PullStore({**CFG, "network_in": True})
    store.pool = {"network": {"id": 8, "number": 3, "content": "from far away", "guild_id": 2}}
    cog, inter, channel = _setup(monkeypatch, store)
    cog.load_images = AsyncMock(side_effect=AssertionError("network confessions carry no pictures"))
    run(cog.pull(_pull_inter(inter), "network"))
    channel.send.assert_awaited_once()
    assert store.pulls[0][0] == "network"


def test_pull_has_a_cooldown_and_says_so_when_there_is_nothing_to_pull(monkeypatch):
    store = PullStore({**CFG})
    store.pool = {"server": {"id": 4, "number": 9, "content": "an old secret", "guild_id": 1}}
    cog, inter, channel = _setup(monkeypatch, store)
    cog.load_images = AsyncMock(return_value=[])
    run(cog.pull(_pull_inter(inter), "server"))
    run(cog.pull(inter, "server"))
    assert channel.send.await_count == 1 and "⏳" in _said(inter)

    cog, inter, channel = _setup(monkeypatch, PullStore({**CFG}))
    run(cog.pull(_pull_inter(inter), "server"))
    channel.send.assert_not_awaited()
    assert "no confessions" in _said(inter)


def test_refresh_panel_edits_the_posted_panel_in_place(monkeypatch):
    store = PullStore({**NET, "panel_message_id": 321})
    cog, inter, channel = _setup(monkeypatch, store)
    old = MagicMock()
    old.edit = AsyncMock()
    old.delete = AsyncMock()
    channel.fetch_message = AsyncMock(return_value=old)
    assert run(cog.refresh_panel(channel.guild)) is True
    old.edit.assert_awaited_once()
    old.delete.assert_not_awaited()
    channel.send.assert_not_awaited()                                  # edited, not reposted
    assert store.saved["panel_ver"] == cf.PANEL_VERSION


def test_refresh_panel_posts_a_new_one_only_when_the_old_is_gone(monkeypatch):
    store = PullStore({**NET, "panel_message_id": 321})
    cog, inter, channel = _setup(monkeypatch, store)
    channel.fetch_message = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "gone"))
    assert run(cog.refresh_panel(channel.guild)) is True
    channel.send.assert_awaited_once()
    assert store.saved["panel_message_id"] == 99


def test_panel_pass_updates_old_panels_and_does_not_retry_forever(monkeypatch):
    store = PullStore({**NET, "panel_message_id": 321})
    store.due_panels = [dict(store.cfg)]
    cog, inter, channel = _setup(monkeypatch, store)
    monkeypatch.setattr(cc.asyncio, "sleep", AsyncMock())
    old = MagicMock()
    old.edit = AsyncMock()
    channel.fetch_message = AsyncMock(return_value=old)
    assert run(cog.panel_pass()) == 1
    # unreachable channel: counted as handled so it is not retried every pass
    store.saved.clear()
    channel.fetch_message = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no"))
    assert run(cog.panel_pass()) == 0
    assert store.saved["panel_ver"] == cf.PANEL_VERSION


def test_empty_network_pull_explains_what_counts_as_a_network_confession(monkeypatch):
    cog, inter, channel = _setup(monkeypatch, PullStore({**CFG, "network_in": True, "network_out": True}))
    run(cog.pull(_pull_inter(inter), "network"))
    assert "Send to network" in _said(inter) and "Be the first" in _said(inter)
    cog, inter, channel = _setup(monkeypatch, PullStore({**CFG, "network_in": True, "network_out": False}))
    run(cog.pull(_pull_inter(inter), "network"))
    assert "admin" in _said(inter)
