"""Scam Shield: matching, the message listener, the panel screen and the migration."""
import asyncio
import io
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from modules import scam_shield as ss

ROOT = Path(__file__).resolve().parents[2]


def run(c):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c)


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    ss._c.words = [(1, "fatowin")]
    ss._c.domains = [(2, "fatowin.com")]
    ss._c.images = []
    ss._c.enabled = True
    ss._c.loaded_at = 10 ** 12          # never "stale" during a test
    ss._last_hit.clear()
    monkeypatch.setattr(ss.time, "monotonic", lambda: 10 ** 12)
    yield


# ── text matching ────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "go to FatoWin and use code GIFT",
    "fato win . com  free $3500",
    "F.A.T.O.W.I.N",
    "claim at https://www.fatowin.com/bonus",
    "http://promo.fatowin.com",
    "f\u200ba\u200bt\u200bo\u200bwin",
])
def test_scam_text_is_caught(text):
    assert ss.match_text(text) is not None


def test_mrbeast_casino_bait_is_caught_without_any_stored_rule():
    ss._c.words, ss._c.domains = [], []
    hit = ss.match_text("MrBeast launched his own crypto casino, promo code GIFT")
    assert hit and hit[0] == "heuristic"


@pytest.mark.parametrize("text", [
    "my brother loves mrbeast videos",
    "did you see the new casino royale film",
    "the withdrawal from the bank went through",
    "check https://example.com/fato",
    "",
])
def test_normal_chat_is_not_caught(text):
    ss._c.words, ss._c.domains = [(1, "fatowin")], [(2, "fatowin.com")]
    assert ss.match_text(text) is None


def test_lookalike_domain_is_not_a_subdomain_match():
    ss._c.words = []
    assert ss.match_text("https://notfatowin.com") is None
    assert ss.match_text("https://a.b.fatowin.com") is not None


def test_classify_and_parse_domain():
    assert ss.classify("https://www.FatoWin.com/x?y=1") == ("domain", "fatowin.com")
    assert ss.classify("free nitro gift") == ("word", "free nitro gift")
    assert ss.classify("hello.") [0] == "word"


# ── images ───────────────────────────────────────────────────────────────

def _img(size=(300, 200), seed=0, fmt="PNG", quality=None):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", size, (20 + seed, 40, 90))
    d = ImageDraw.Draw(im)
    for n in range(0, size[0], 25):
        d.rectangle([n, (n * 7 + seed * 13) % size[1], n + 18, size[1]], fill=(200 - n % 120, 60 + seed, 10 + n % 200))
    d.ellipse([size[0] // 4, size[1] // 4, size[0] // 2, size[1] // 2], fill=(250, 250, 250))
    buf = io.BytesIO()
    im.save(buf, fmt, **({"quality": quality} if quality else {}))
    return buf.getvalue()


def test_known_image_matches_even_when_resized_and_recompressed_but_other_images_do_not():
    original = _img()
    ss._c.images = [(9, ss.dhash(original))]
    assert ss.match_image(original)[0] == "image"
    from PIL import Image
    small = io.BytesIO()
    Image.open(io.BytesIO(original)).resize((150, 100)).convert("RGB").save(small, "JPEG", quality=40)
    assert ss.match_image(small.getvalue()) is not None
    other = _img(size=(300, 200), seed=50)          # a genuinely different layout (seed 200 is just a recolour)
    assert ss.hamming(ss.dhash(original), ss.dhash(other)) > ss.IMAGE_MAX_DISTANCE
    assert ss.match_image(other) is None


def test_unreadable_bytes_never_match_or_crash():
    ss._c.images = [(9, 123)]
    assert ss.match_image(b"not an image") is None


def test_seeded_hashes_in_migration_are_valid_64bit_hex():
    sql = (ROOT / "database/migrations/029_scam_shield.sql").read_text()
    hashes = re.findall(r"'image',\s*'([0-9a-f]+)'", sql)
    assert len(hashes) == 4 and all(len(h) == 16 and int(h, 16) >= 0 for h in hashes)


# ── the listener ─────────────────────────────────────────────────────────

def _msg(content="", staff=False, attachments=(), webhook=False):
    from discord_bot.cogs import scam_shield as cog_mod
    guild = SimpleNamespace(id=555, owner_id=1, get_channel=lambda cid: None)
    if webhook:
        author = SimpleNamespace(id=42, __str__=lambda s: "hook")
    else:
        perms = SimpleNamespace(administrator=False, manage_guild=False, manage_messages=staff)
        author = MagicMock(spec=discord.Member)
        author.id, author.guild_permissions = 42, perms
    m = MagicMock()
    m.guild, m.author, m.content, m.embeds, m.attachments = guild, author, content, [], list(attachments)
    m.type = discord.MessageType.default
    m.channel = SimpleNamespace(id=7, mention="#c")
    m.delete = AsyncMock()
    return m


@pytest.fixture()
def cog(monkeypatch):
    from discord_bot.cogs import scam_shield as cog_mod
    bot = MagicMock()
    bot.user = SimpleNamespace(id=999)
    c = cog_mod.ScamShieldCog.__new__(cog_mod.ScamShieldCog)
    c.bot = bot
    c._sweep_lock = asyncio.Lock()
    log = AsyncMock()
    monkeypatch.setattr(cog_mod.ss, "log_hit", log)
    monkeypatch.setattr(cog_mod.ss, "load", AsyncMock())
    monkeypatch.setattr(cog_mod.ss, "claim", AsyncMock(return_value=True))   # the cross-bot claim has its own tests
    monkeypatch.setattr(c, "_flag", AsyncMock(), raising=False)
    c.log = log
    return c


def test_scam_message_is_deleted_and_flagged(cog):
    m = _msg("free $3500 at fatowin.com use GIFT")
    run(cog._inspect(m))
    m.delete.assert_awaited_once()
    cog.log.assert_awaited_once()
    args = cog.log.await_args.args
    assert args[:3] == (555, 7, 42) and args[7] is True          # guild, channel, user ... deleted=True
    cog._flag.assert_awaited_once()


def test_normal_message_untouched(cog):
    m = _msg("anyone up for a game tonight?")
    run(cog._inspect(m))
    m.delete.assert_not_awaited()
    cog.log.assert_not_awaited()


def test_staff_are_never_checked(cog):
    m = _msg("fatowin.com", staff=True)
    run(cog._inspect(m))
    m.delete.assert_not_awaited()


def test_webhook_posts_get_no_free_pass(cog):
    m = _msg("fatowin.com", webhook=True)
    run(cog._inspect(m))
    m.delete.assert_awaited_once()


def test_other_bots_messages_are_never_inspected(cog):
    m = _msg("fatowin.com")
    m.author.bot = True                       # another PRIME bot's Scam Shield notice quoting the scam
    m.webhook_id = None
    run(cog._inspect(m))
    m.delete.assert_not_awaited()


def test_storage_channel_is_never_inspected(cog, monkeypatch):
    from discord_bot.cogs import scam_shield as cs
    m = _msg("fatowin.com")
    m.webhook_id = 123                        # even a webhook post there is left alone
    m.channel.id = 555
    monkeypatch.setattr(cs, "_storage_cache", (cs.time.monotonic(), frozenset({555})))
    run(cog._inspect(m))
    m.delete.assert_not_awaited()


def test_switched_off_does_nothing(cog):
    ss._c.enabled = False
    m = _msg("fatowin.com")
    run(cog._inspect(m))
    m.delete.assert_not_awaited()


def test_dms_and_own_messages_are_ignored(cog):
    m = _msg("fatowin.com")
    m.guild = None
    run(cog._inspect(m))
    m.delete.assert_not_awaited()
    m2 = _msg("fatowin.com")
    m2.author.id = 999
    run(cog._inspect(m2))
    m2.delete.assert_not_awaited()


def test_raid_flood_deletes_every_message_but_logs_once(cog):
    msgs = [_msg("fatowin.com") for _ in range(5)]
    for m in msgs:
        run(cog._inspect(m))
    assert all(m.delete.await_count == 1 for m in msgs)
    assert cog.log.await_count == 1


def test_failed_delete_is_still_flagged_as_not_deleted(cog):
    m = _msg("fatowin.com")
    m.delete.side_effect = discord.HTTPException(MagicMock(status=403, reason="x"), "no perms")
    run(cog._inspect(m))
    assert cog.log.await_args.args[7] is False                    # recorded as NOT deleted


def test_images_are_not_downloaded_when_there_are_no_image_rules(cog):
    att = MagicMock(content_type="image/png", filename="a.png", size=1000)
    att.read = AsyncMock(return_value=_img())
    m = _msg("hello", attachments=[att])
    run(cog._inspect(m))
    att.read.assert_not_awaited()


def test_known_scam_image_is_caught_and_big_files_are_skipped(cog):
    data = _img()
    ss._c.images = [(9, ss.dhash(data))]
    att = MagicMock(content_type="image/png", filename="x.png", size=1000)
    att.read = AsyncMock(return_value=data)
    m = _msg("look", attachments=[att])
    run(cog._inspect(m))
    m.delete.assert_awaited_once()
    big = MagicMock(content_type="image/png", filename="x.png", size=ss.IMAGE_MAX_BYTES + 1)
    big.read = AsyncMock(return_value=data)
    m2 = _msg("look", attachments=[big])
    m2.author.id = 43
    run(cog._inspect(m2))
    big.read.assert_not_awaited()
    m2.delete.assert_not_awaited()


# ── migration / wiring ───────────────────────────────────────────────────

def test_migration_is_additive_idempotent_and_schema_is_bumped():
    sql = (ROOT / "database/migrations/029_scam_shield.sql").read_text()
    code = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--")).upper()
    assert "DROP " not in code and "DELETE " not in code and "TRUNCATE" not in code
    assert code.count("CREATE TABLE") == code.count("CREATE TABLE IF NOT EXISTS") == 3
    assert "ON CONFLICT (KIND, PATTERN) DO NOTHING" in code
    src = (ROOT / "database.py").read_text()
    assert int(re.search(r'^SCHEMA_VERSION = "(\d+)"', src, re.M).group(1)) >= 51
    assert "029_scam_shield.sql" in src
    assert 'discord_bot.cogs.scam_shield' in (ROOT / "discord_bot/bot.py").read_text()


# ── the /admin screen ────────────────────────────────────────────────────

def _panel(monkeypatch, rules=None, hits=None, enabled=True):
    from discord_bot.cogs import _views_admin_panel_scamshield as pv
    from datetime import datetime, timezone
    monkeypatch.setattr(pv.ss, "load", AsyncMock())
    monkeypatch.setattr(pv.ss, "is_enabled", lambda: enabled)
    monkeypatch.setattr(pv.ss, "list_rules", AsyncMock(return_value=rules if rules is not None else [
        dict(id=1, kind="word", pattern="fatowin", note="scam", created_at=None),
        dict(id=4, kind="image", pattern="3734283e39391d31", note="shot #1", created_at=None)]))
    monkeypatch.setattr(pv.ss, "recent_hits", AsyncMock(return_value=hits if hits is not None else [
        dict(guild_id=5, user_id=6, kind="word", matched="fatowin", deleted=True,
             created_at=datetime.now(timezone.utc))]))
    monkeypatch.setattr(pv.ss, "hit_total", AsyncMock(return_value=3))
    v = pv.ScamShieldView(MagicMock(), 1)
    run(v.load())
    return pv, v


def _text(v):
    return "\n".join(c.content for c in v.walk_children() if isinstance(c, discord.ui.TextDisplay))


def test_panel_shows_status_rules_and_catches_in_one_code_block_each(monkeypatch):
    pv, v = _panel(monkeypatch)
    t = _text(v)
    assert "ON" in t and "every server" in t and "#1 word" in t and "image 3734283e" in t and "Caught so far: **3**" in t
    assert t.count("```") == 4 and "<t:" not in t
    assert "NOT DELETED" not in t


def test_panel_flags_catches_that_could_not_be_deleted_and_handles_empty(monkeypatch):
    from datetime import datetime, timezone
    pv, v = _panel(monkeypatch, hits=[dict(guild_id=5, user_id=6, kind="image", matched="x", deleted=False,
                                           created_at=datetime.now(timezone.utc))])
    assert "NOT DELETED" in _text(v)
    pv, v = _panel(monkeypatch, rules=[], hits=[])
    assert "none yet" in _text(v)
    assert next(c for c in v.walk_children() if getattr(c, "label", None) == "Remove rule").disabled


def test_panel_toggle_flips_the_global_switch_and_is_audited(monkeypatch):
    pv, v = _panel(monkeypatch, enabled=True)
    set_enabled = AsyncMock()
    monkeypatch.setattr(pv.ss, "set_enabled", set_enabled)
    monkeypatch.setattr(pv, "audit", MagicMock())
    i = MagicMock()
    i.response.edit_message = AsyncMock()
    run(v._toggle(i))
    set_enabled.assert_awaited_once_with(False)
    pv.audit.assert_called_once()


def test_add_modal_refuses_tiny_words_and_unauthorised_users(monkeypatch):
    pv, v = _panel(monkeypatch)
    add = AsyncMock(return_value=7)
    monkeypatch.setattr(pv.ss, "add_rule", add)
    monkeypatch.setattr(pv, "audit", MagicMock())
    monkeypatch.setattr(pv, "allowed_sections", lambda uid: {pv.SECTION})
    m = pv.AddRuleModal(v)
    i = MagicMock()
    i.user.id = 1
    i.response.edit_message = AsyncMock()
    m.text._value = "hi"
    run(m.on_submit(i))
    add.assert_not_awaited()
    m.text._value = "https://Free-Nitro.example/claim"
    run(m.on_submit(i))
    add.assert_awaited_once_with("domain", "free-nitro.example", 1)
    monkeypatch.setattr(pv, "allowed_sections", lambda uid: set())
    pv._denied = AsyncMock()
    add.reset_mock()
    run(m.on_submit(i))
    add.assert_not_awaited()


def test_servers_hub_has_the_scam_shield_button_and_rows_still_fit(monkeypatch):
    from discord_bot.cogs import _views_admin_panel_servers as sv
    monkeypatch.setattr(sv, "allowed_sections", lambda uid: {"servers", "scamshield"})
    hub = sv.ServersHubView(MagicMock(), 1)
    labels = [getattr(c, "label", None) for c in hub.walk_children()]
    assert "Scam Shield" in labels
    for row in (c for c in hub.walk_children() if isinstance(c, discord.ui.ActionRow)):
        assert len(row.children) <= 5
    hub.to_components()


# ── fatawin variant (2026-10) ────────────────────────────────────────────

FAKE_POST = ("I am pleased to announce the launch of my own cryptocurrency casino! I am giving away $5,600 "
             "to everyone who registers. Enter the special promo code: BET. This post will be deleted an hour "
             "after publication so that only the fastest people will find out about the bonus!")


def test_fatawin_rules_cover_the_new_spelling():
    ss._c.words = [(1, "fatawin")]
    ss._c.domains = [(2, "fatawin.com")]
    for t in ("go to fatawin.com and enter BET", "Fata Win", "https://www.fatawin.com/profile/bonuses"):
        assert ss.match_text(t) is not None, t


def test_fake_giveaway_post_caught_by_heuristic_even_with_no_rules():
    ss._c.words, ss._c.domains = [], []
    assert ss.match_text(FAKE_POST)[0] == "heuristic"
    assert ss.match_text("giving away $5,600 to everyone who registers, promo code BET")[0] == "heuristic"
    assert ss.match_text("promo code BET - this post will be deleted an hour after publication")[0] == "heuristic"


@pytest.mark.parametrize("text", [
    "our giveaway ends friday, enter in #giveaways",
    "use promo code SAVE10 at checkout",
    "we are giving away a nitro, react to enter",
    "i will withdraw my application, thanks",
    "the casino scene in that movie was great",
])
def test_ordinary_chat_is_not_flagged_by_the_new_heuristics(text):
    ss._c.words, ss._c.domains = [], []
    assert ss.match_text(text) is None


def test_seed_inserts_once_and_leaves_removed_rules_removed():
    calls = []

    class Conn:
        def __init__(self, marked):
            self.marked = marked

        async def fetchval(self, q, *a):
            return 1 if self.marked else None

        async def execute(self, q, *a):
            calls.append(a)
    run(ss._seed_defaults(Conn(True)))
    assert calls == []
    run(ss._seed_defaults(Conn(False)))
    kinds = [c[0] for c in calls if len(c) == 3]
    assert kinds.count("image") == 8                         # four per batch, both batches on a fresh database
    assert ("domain", "fatawin.com", ss.SEED_NOTE) in [c for c in calls if len(c) == 3]
    assert ("domain", "dwinble.com", ss.SEED_DWINBLE_NOTE) in [c for c in calls if len(c) == 3]
    assert any(c == (ss.SEED_KEY,) for c in calls) and any(c == (ss.SEED_DWINBLE_KEY,) for c in calls)


def test_a_database_that_already_ran_the_first_batch_still_gets_the_dwinble_batch_once():
    calls = []

    class Conn:
        async def fetchval(self, q, *a):
            return 1 if a == (ss.SEED_KEY,) else None        # only the first marker exists

        async def execute(self, q, *a):
            calls.append(a)
    run(ss._seed_defaults(Conn()))
    inserted = [c for c in calls if len(c) == 3]
    assert {c[2] for c in inserted} == {ss.SEED_DWINBLE_NOTE}          # nothing from the first batch is re-added
    assert len(inserted) == len(ss.SEED_DWINBLE_RULES)
    assert any(c == (ss.SEED_DWINBLE_KEY,) for c in calls) and not any(c == (ss.SEED_KEY,) for c in calls)


def test_dwinble_image_hashes_are_valid_distinct_and_not_near_flat_images():
    existing = [0x3734283e39391d31, 0x5ebe31a7a925a525, 0x1f2024a826232323, 0x2cb08ea3e363b070]
    existing += [int(p, 16) for k, p in ss.SEED_RULES if k == "image"]
    new = [int(p, 16) for k, p in ss.SEED_DWINBLE_RULES if k == "image"]
    assert len(new) == 4 and all(len(p) == 16 for k, p in ss.SEED_DWINBLE_RULES if k == "image")
    for i, h in enumerate(new):
        assert all(ss.hamming(h, o) > ss.IMAGE_MAX_DISTANCE for o in existing)
        assert all(ss.hamming(h, o) > ss.IMAGE_MAX_DISTANCE for o in new[:i])
        assert ss.hamming(h, 0) > 2 * ss.IMAGE_MAX_DISTANCE         # a blank / dark screenshot stays far from a match


@pytest.mark.parametrize("text", [
    "register at dwinble.com and use promo code DRAKE",
    "https://www.dwinble.com/vi/promo",
    "http://bonus.dwinble.com",
    "d w i n b l e . c o m gives $3200",
    "D.W.I.N.B.L.E",
])
def test_dwinble_text_is_caught_by_the_seeded_rules(text):
    ss._c.words = [(1, "dwinble")]
    ss._c.domains = [(2, "dwinble.com")]
    assert ss.match_text(text) is not None


def test_dwinble_rules_do_not_touch_ordinary_chat():
    ss._c.words = [(1, "dwinble")]
    ss._c.domains = [(2, "dwinble.com")]
    for text in ["drake dropped a new album", "check https://example.com/dwin", "winnable game, bleh"]:
        assert ss.match_text(text) is None


def test_the_sweep_marker_is_per_bot():
    assert ss.backfill_marker(None) == ss.BACKFILL_KEY + ":main"
    assert ss.backfill_marker(12) == ss.BACKFILL_KEY + ":12"
    assert ss.backfill_marker(12) != ss.backfill_marker(None)


def test_seed_image_hashes_are_valid_and_new():
    old = [0x3734283e39391d31, 0x5ebe31a7a925a525, 0x1f2024a826232323, 0x2cb08ea3e363b070]
    for kind, pat in ss.SEED_RULES:
        if kind == "image":
            h = int(pat, 16)
            assert len(pat) == 16 and all(ss.hamming(h, o) > ss.IMAGE_MAX_DISTANCE for o in old)


# ── caught scams are copied to the image-hosting channel ─────────────────

def _att(name="pic.png", data=b"IMG", size=3):
    a = MagicMock()
    a.filename, a.size, a.content_type = name, size, "image/png"
    a.read = AsyncMock(return_value=data)
    return a


def test_caught_scam_is_archived_to_the_hosting_channel_before_the_delete(cog, monkeypatch):
    from discord_bot.cogs import scam_shield as cog_mod
    host = MagicMock(); host.send = AsyncMock()
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=host))
    order = []
    att = _att()
    att.read = AsyncMock(side_effect=lambda: order.append("read") or b"IMG")
    m = _msg("free $3500 at fatowin.com use GIFT", attachments=[att])
    m.delete = AsyncMock(side_effect=lambda: order.append("delete"))
    run(cog._inspect(m))
    assert order == ["read", "delete"]                      # evidence is read before Discord drops the file
    host.send.assert_awaited_once()
    kw = host.send.await_args.kwargs
    assert "fatowin" in kw["content"] and "555" in kw["content"] and "42" in kw["content"] and "deleted" in kw["content"]
    assert len(kw["files"]) == 1


def test_no_hosting_channel_means_no_download_and_the_delete_still_happens(cog, monkeypatch):
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=None))
    att = _att()
    m = _msg("free $3500 at fatowin.com use GIFT", attachments=[att])
    run(cog._inspect(m))
    att.read.assert_not_awaited()
    m.delete.assert_awaited_once()


def test_a_failing_archive_never_blocks_the_delete_or_the_log(cog, monkeypatch):
    host = MagicMock(); host.send = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500), "boom"))
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=host))
    m = _msg("free $3500 at fatowin.com use GIFT")
    run(cog._inspect(m))
    m.delete.assert_awaited_once()
    cog.log.assert_awaited_once()


def test_oversized_attachments_are_skipped(cog, monkeypatch):
    from discord_bot.cogs import scam_shield as cog_mod
    host = MagicMock(); host.send = AsyncMock()
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=host))
    big = _att(size=cog_mod.EVIDENCE_MAX_BYTES + 1)
    run(cog._inspect(_msg("free $3500 at fatowin.com use GIFT", attachments=[big])))
    big.read.assert_not_awaited()
    assert host.send.await_args.kwargs["files"] == []


# ── one-time history sweep ───────────────────────────────────────────────

def _channel(messages, can_read=True):
    async def gen():
        for m in messages:
            yield m
    seen = {}

    def history(limit=None, after=None):
        seen["limit"], seen["after"] = limit, after
        return gen()
    perms = SimpleNamespace(view_channel=can_read, read_message_history=can_read)
    ch = SimpleNamespace(id=7, permissions_for=lambda me: perms, history=history, seen=seen)
    return ch


def _sweep_cog(cog, monkeypatch, channels, enabled=True, done=False, seeded=True, clone_id=None, swept=(), premium=True):
    from discord_bot.cogs import scam_shield as cog_mod
    guild = SimpleNamespace(id=555, me=object(), text_channels=channels)
    cog.bot.guilds = [guild]
    cog.bot.is_closed = lambda: False
    cog.bot.clone_id = clone_id
    monkeypatch.setattr(ss, "BACKFILL_CHANNEL_PAUSE", 0)
    monkeypatch.setattr(ss, "backfill_done", AsyncMock(return_value=done))
    monkeypatch.setattr(ss, "seed_done", AsyncMock(return_value=seeded))
    monkeypatch.setattr(ss, "mark_backfill_done", AsyncMock())
    monkeypatch.setattr(cog_mod.db, "is_guild_premium_active", AsyncMock(return_value=premium), raising=False)
    monkeypatch.setattr(ss, "swept_guilds", AsyncMock(return_value=set(swept)))
    monkeypatch.setattr(ss, "mark_guild_swept", AsyncMock())
    monkeypatch.setattr(ss, "guild_settings", AsyncMock(return_value={"enabled": enabled, "allowed_domains": ()}))
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=None))
    return guild


def test_sweep_removes_old_scam_copies_and_then_marks_itself_done(cog, monkeypatch):
    bad = _msg("free $3500 at fatowin.com use GIFT")
    good = _msg("anyone up for a game tonight?")
    ch = _channel([bad, good])
    _sweep_cog(cog, monkeypatch, [ch])
    run(cog._sweep_history())
    bad.delete.assert_awaited_once()
    good.delete.assert_not_awaited()
    ss.mark_backfill_done.assert_awaited_once_with(None)
    assert ch.seen["limit"] == ss.BACKFILL_PER_CHANNEL and ch.seen["after"] is not None


def test_sweep_saves_progress_per_server_and_skips_servers_already_done(cog, monkeypatch):
    ch = _channel([_msg("free $3500 at fatowin.com use GIFT")])
    _sweep_cog(cog, monkeypatch, [ch])
    run(cog._sweep_history())
    ss.mark_guild_swept.assert_awaited_once_with(None, 555)     # a restart now resumes after this server
    ch2 = _channel([_msg("free $3500 at fatowin.com use GIFT")])
    _sweep_cog(cog, monkeypatch, [ch2], swept={555})
    run(cog._sweep_history())
    assert ch2.seen == {}                                       # finished server not read again
    ss.mark_guild_swept.assert_not_awaited()


def test_sweep_skips_servers_without_premium_but_a_forced_scan_covers_them(cog, monkeypatch):
    ch = _channel([_msg("free $3500 at fatowin.com use GIFT")])
    _sweep_cog(cog, monkeypatch, [ch], premium=False)
    run(cog._sweep_history())
    assert ch.seen == {}                                        # free server: no history look-back
    ss.mark_guild_swept.assert_not_awaited()                    # not marked, so it is swept if the server buys Premium later
    ch2 = _channel([_msg("hello")])
    _sweep_cog(cog, monkeypatch, [ch2], premium=False)
    run(cog._sweep_history(force=True))
    assert ch2.seen["limit"] == ss.BACKFILL_PER_CHANNEL


def test_a_forced_scan_ignores_saved_progress(cog, monkeypatch):
    ch = _channel([_msg("hello")])
    _sweep_cog(cog, monkeypatch, [ch], swept={555})
    run(cog._sweep_history(force=True))
    assert ch.seen["limit"] == ss.BACKFILL_PER_CHANNEL
    ss.mark_guild_swept.assert_not_awaited()


def test_sweep_catches_a_known_scam_image_posted_before_the_rules_existed(cog, monkeypatch):
    ref = _img(size=(300, 200), seed=7)
    ss._c.images = [(9, ss.dhash(ref))]
    att = _att(name="pic.png", data=ref, size=len(ref))
    bad = _msg("", attachments=[att])
    _sweep_cog(cog, monkeypatch, [_channel([bad])])
    run(cog._sweep_history())
    bad.delete.assert_awaited_once()


def test_sweep_runs_only_once(cog, monkeypatch):
    ch = _channel([_msg("free $3500 at fatowin.com use GIFT")])
    _sweep_cog(cog, monkeypatch, [ch], done=True)
    run(cog._sweep_history())
    assert ch.seen == {}                                       # history was never even requested
    ss.mark_backfill_done.assert_not_awaited()


def test_sweep_waits_until_the_new_rules_are_stored(cog, monkeypatch):
    ch = _channel([_msg("free $3500 at fatowin.com use GIFT")])
    _sweep_cog(cog, monkeypatch, [ch], seeded=False)
    run(cog._sweep_history())
    assert ch.seen == {}
    ss.mark_backfill_done.assert_not_awaited()                 # so it tries again on the next start


def test_sweep_skips_servers_that_switched_scam_shield_off(cog, monkeypatch):
    bad = _msg("free $3500 at fatowin.com use GIFT")
    ch = _channel([bad])
    _sweep_cog(cog, monkeypatch, [ch], enabled=False)
    run(cog._sweep_history())
    assert ch.seen == {}
    bad.delete.assert_not_awaited()
    ss.mark_backfill_done.assert_awaited_once()                # nothing to do there still counts as finished


def test_sweep_skips_channels_the_bot_cannot_read(cog, monkeypatch):
    bad = _msg("free $3500 at fatowin.com use GIFT")
    ch = _channel([bad], can_read=False)
    _sweep_cog(cog, monkeypatch, [ch])
    run(cog._sweep_history())
    assert ch.seen == {}
    bad.delete.assert_not_awaited()


def test_sweep_never_touches_staff_messages(cog, monkeypatch):
    staff = _msg("free $3500 at fatowin.com use GIFT", staff=True)
    _sweep_cog(cog, monkeypatch, [_channel([staff])])
    run(cog._sweep_history())
    staff.delete.assert_not_awaited()


def test_a_channel_that_errors_does_not_stop_the_sweep(cog, monkeypatch):
    def boom(limit=None, after=None):
        raise discord.HTTPException(MagicMock(status=403), "forbidden")
    broken = _channel([])
    broken.history = boom
    bad = _msg("free $3500 at fatowin.com use GIFT")
    _sweep_cog(cog, monkeypatch, [broken, _channel([bad])])
    run(cog._sweep_history())
    bad.delete.assert_awaited_once()
    ss.mark_backfill_done.assert_awaited_once()


def test_sweep_stops_without_a_marker_when_the_bot_is_shutting_down(cog, monkeypatch):
    bad = _msg("free $3500 at fatowin.com use GIFT")
    _sweep_cog(cog, monkeypatch, [_channel([bad])])
    cog.bot.is_closed = lambda: True
    run(cog._sweep_history())
    bad.delete.assert_not_awaited()
    ss.mark_backfill_done.assert_not_awaited()


def test_each_clone_uses_its_own_marker(cog, monkeypatch):
    _sweep_cog(cog, monkeypatch, [_channel([])], clone_id=12)
    run(cog._sweep_history())
    ss.mark_backfill_done.assert_awaited_once_with(12)


def test_sweep_summary_is_posted_to_the_hosting_channel(cog, monkeypatch):
    host = MagicMock(); host.send = AsyncMock()
    _sweep_cog(cog, monkeypatch, [_channel([_msg("free $3500 at fatowin.com use GIFT")])])
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=host))
    run(cog._sweep_history())
    summary = [c.args[0] for c in host.send.await_args_list if c.args]
    assert any("history sweep finished" in t and "1 scam message" in t for t in summary)


# ── AI image scan (Gemini) + separate evidence channel ───────────────────

from modules import scam_vision as sv  # noqa: E402


@pytest.fixture()
def vision(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    ss._c.vision = True
    ss._c.evidence_channel_id = 0
    sv._s.cache.clear(); sv._s.learned.clear(); sv._s.calls.clear(); sv._s.user_calls.clear()
    sv._s.blocked_until = 0.0; sv._s.day_key = ""; sv._s.day_count = 0
    monkeypatch.setattr(sv.time, "monotonic", lambda: 10 ** 12)
    sv._s.guild_used.clear(); sv._s.premium.clear()
    for name in ("OPENAI_API_KEY", "SCAM_VISION_OPENAI_KEY", "SCAM_VISION_API_KEY", "SCAM_VISION_OPENAI_FREE_DAILY",
                 "SCAM_VISION_OPENAI_PREMIUM_DAILY", "SCAM_VISION_OPENAI_RPM", "SCAM_VISION_OPENAI_DAILY"):
        monkeypatch.delenv(name, raising=False)
    sv._s.o_blocked_until = 0.0; sv._s.o_calls.clear(); sv._s.o_day_key = ""; sv._s.o_day_count = 0
    sv._s.o_guild_used.clear(); sv._s.o_last_ok = None; sv._s.o_last_at = 0.0; sv._s.last_ok = None; sv._s.last_at = 0.0
    monkeypatch.setattr(sv, "_is_premium", AsyncMock(return_value=False))
    yield


@pytest.mark.parametrize("text,expected", [
    ("SCAM", True), ("scam.", True), ("SAFE", False), ("Safe", False),
    ("**SCAM**", True), ("", None), ("maybe", None), ("This is not a scam, it is safe", None),
])
def test_parse_verdict(text, expected):
    assert sv.parse_verdict(text) is expected


def test_vision_is_off_without_a_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert not sv.available()


def test_vision_flags_scam_and_caches_the_answer(vision, monkeypatch):
    ask = AsyncMock(return_value=True)
    monkeypatch.setattr(sv, "_ask", ask)
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    hit = run(sv.is_scam_image(b"A" * 20000, 1, 2))
    assert hit and hit[0] == "vision"
    assert run(sv.is_scam_image(b"A" * 20000, 1, 3))            # same bytes: from cache
    ask.assert_awaited_once()


def test_vision_safe_and_unknown_never_flag(vision, monkeypatch):
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    monkeypatch.setattr(sv, "_ask", AsyncMock(return_value=False))
    assert run(sv.is_scam_image(b"B" * 20000, 1, 2)) is None
    monkeypatch.setattr(sv, "_ask", AsyncMock(return_value=None))
    assert run(sv.is_scam_image(b"C" * 20000, 1, 2)) is None
    assert hash(b"C" * 20000) is not None and len(sv._s.cache) == 1   # unknown answers are not cached


def test_vision_budgets_are_respected(vision, monkeypatch):
    ask = AsyncMock(return_value=False)
    monkeypatch.setattr(sv, "_ask", ask)
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    monkeypatch.setenv("SCAM_VISION_PER_USER", "2")
    for n in range(5):
        run(sv.is_scam_image(bytes([n]) * 20000, 1, 77))
    assert ask.await_count == 2                                  # same user: only 2 checks per 10 min
    monkeypatch.setenv("SCAM_VISION_PER_USER", "99")
    monkeypatch.setenv("SCAM_VISION_RPM", "3")
    run(sv.is_scam_image(b"x" * 20000, 1, 78))
    run(sv.is_scam_image(b"y" * 20000, 1, 79))
    run(sv.is_scam_image(b"z" * 20000, 1, 80))
    assert ask.await_count == 3                                  # per-minute cap hit


def test_vision_circuit_breaker_blocks_calls(vision, monkeypatch):
    ask = AsyncMock(return_value=True)
    monkeypatch.setattr(sv, "_ask", ask)
    sv._s.blocked_until = 10 ** 12 + 60
    assert run(sv.is_scam_image(b"D" * 20000, 1, 2)) is None
    ask.assert_not_awaited()


def test_worth_checking_skips_tiny_and_huge():
    assert not sv.worth_checking(2000)
    assert not sv.worth_checking(sv.MAX_DOWNLOAD_BYTES + 1)
    assert not sv.worth_checking(50000, 100, 100)
    assert sv.worth_checking(50000, 800, 600)
    assert sv.worth_checking(50000)


def _big_att(name="pic.jpg"):
    a = _att(name, data=b"IMG" * 10000, size=30000)
    a.content_type, a.width, a.height = "image/jpeg", 900, 700
    return a


def test_cog_deletes_an_image_gemini_calls_a_scam(cog, vision, monkeypatch):
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=None))
    monkeypatch.setattr(sv, "is_scam_image", AsyncMock(return_value=("vision", "AI scan: scam image", None)))
    m = _msg("look at this", attachments=[_big_att()])
    assert run(cog._inspect(m)) is True
    m.delete.assert_awaited_once()
    assert cog.log.await_args.args[3] == "vision"


def test_cog_leaves_safe_images_alone_and_skips_gifs(cog, vision, monkeypatch):
    check = AsyncMock(return_value=None)
    monkeypatch.setattr(sv, "is_scam_image", check)
    m = _msg("meme", attachments=[_big_att()])
    assert run(cog._inspect(m)) is False
    m.delete.assert_not_awaited()
    check.assert_awaited_once()
    gif = _big_att("x.gif"); gif.content_type = "image/gif"
    check.reset_mock()
    run(cog._inspect(_msg("lol", attachments=[gif])))
    check.assert_not_awaited()


def test_staff_images_are_never_sent_to_gemini(cog, vision, monkeypatch):
    check = AsyncMock(return_value=("vision", "x", None))
    monkeypatch.setattr(sv, "is_scam_image", check)
    m = _msg("hi", staff=True, attachments=[_big_att()])
    assert run(cog._inspect(m)) is False
    check.assert_not_awaited()


def test_each_attachment_is_downloaded_once_for_hash_and_vision(cog, vision, monkeypatch):
    ss._c.images = [(9, 0)]
    monkeypatch.setattr(sv, "is_scam_image", AsyncMock(return_value=None))
    att = _big_att(); att.size = 30000
    run(cog._inspect(_msg("pic", attachments=[att])))
    assert att.read.await_count == 1


def test_scam_evidence_goes_to_the_scam_channel_not_the_hosting_channel(cog, monkeypatch):
    from discord_bot.cogs import scam_shield as cog_mod
    ss._c.evidence_channel_id = 321
    scam_ch = MagicMock(spec=discord.TextChannel); scam_ch.send = AsyncMock()
    cog.bot.get_channel = lambda cid: scam_ch if cid == 321 else None
    host = AsyncMock(return_value=MagicMock())
    monkeypatch.setattr("discord_bot.ad_images._host_channel", host)
    run(cog._inspect(_msg("free $3500 at fatowin.com use GIFT", attachments=[_att()])))
    scam_ch.send.assert_awaited_once()
    host.assert_not_awaited()
    ss._c.evidence_channel_id = 0


def test_evidence_falls_back_to_hosting_channel_when_scam_channel_unset(cog, monkeypatch):
    ss._c.evidence_channel_id = 0
    hostch = MagicMock(); hostch.send = AsyncMock()
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=hostch))
    run(cog._inspect(_msg("free $3500 at fatowin.com use GIFT", attachments=[_att()])))
    hostch.send.assert_awaited_once()


def test_scam_vision_prefers_its_own_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "shared")
    monkeypatch.delenv("SCAM_VISION_API_KEY", raising=False)
    assert sv.api_key() == "shared"
    monkeypatch.setenv("SCAM_VISION_API_KEY", "scam-only")
    assert sv.api_key() == "scam-only"


def test_status_text_and_self_test(vision, monkeypatch):
    sv._s.last_ok, sv._s.last_at = None, 0.0
    assert "no scan yet" in sv.status_text()
    sv._note(False, "key rejected (401)")
    assert "ERROR" in sv.status_text() and "key rejected" in sv.status_text()

    async def fake_ok(jpeg):
        sv._note(True, "ok")
        return True
    monkeypatch.setattr(sv, "_ask", fake_ok)
    sv._s.blocked_until = 10 ** 13
    ok, msg = run(sv.self_test())
    assert ok and "SCAM" in msg and sv._s.blocked_until == 0.0

    async def fake_bad(jpeg):
        sv._note(False, "key rejected (401)")
        return None
    monkeypatch.setattr(sv, "_ask", fake_bad)
    ok, msg = run(sv.self_test())
    assert not ok and "key rejected" in msg


def test_free_server_cap_then_premium_cap(vision, monkeypatch):
    ask = AsyncMock(return_value=False)
    monkeypatch.setattr(sv, "_ask", ask)
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    monkeypatch.setenv("SCAM_VISION_PER_USER", "999")
    monkeypatch.setenv("SCAM_VISION_RPM", "999")
    monkeypatch.setenv("SCAM_VISION_DAILY", "999")
    assert run(sv.guild_cap(1)) == (5, False)
    for n in range(9):
        run(sv.is_scam_image(n.to_bytes(2, "big") * 10000, 1, 100 + n))
    assert ask.await_count == 5 and sv.guild_used_today(1) == 5     # free server stops at 5
    monkeypatch.setattr(sv, "_is_premium", AsyncMock(return_value=True))
    assert run(sv.guild_cap(1)) == (20, True)
    run(sv.is_scam_image(b"\xff\xee" * 10000, 1, 500))
    assert ask.await_count == 6                                    # upgrading lifts the limit right away
    assert run(sv.guild_cap(2)) == (20, True) and sv.guild_used_today(2) == 0


def test_cached_and_known_copies_do_not_use_the_server_cap(vision, monkeypatch):
    monkeypatch.setattr(sv, "_ask", AsyncMock(return_value=True))
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    run(sv.is_scam_image(b"S" * 20000, 7, 1))
    assert sv.guild_used_today(7) == 1
    assert run(sv.is_scam_image(b"S" * 20000, 7, 2))               # cached: free
    assert sv.guild_used_today(7) == 1


def test_caps_can_be_changed_by_env(vision, monkeypatch):
    monkeypatch.setenv("SCAM_VISION_FREE_DAILY", "3")
    monkeypatch.setenv("SCAM_VISION_PREMIUM_DAILY", "100")
    assert run(sv.guild_cap(1)) == (3, False)
    monkeypatch.setattr(sv, "_is_premium", AsyncMock(return_value=True))
    assert run(sv.guild_cap(1)) == (100, True)


def test_scam_shield_loads_after_admin_cog():
    """It mounts /admin scamchannel in cog_load, so AdminCog must already be loaded (this crashed startup once)."""
    src = (ROOT / "discord_bot" / "bot.py").read_text()
    assert src.index('"discord_bot.cogs.admin")') < src.index('"discord_bot.cogs.scam_shield")')


def test_catch_posts_a_self_deleting_notice_in_the_channel(cog, monkeypatch):
    from discord_bot.cogs import scam_shield as cog_mod
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=None))
    m = _msg("free $3500 at fatowin.com use GIFT")
    m.channel = SimpleNamespace(id=7, mention="#c", send=AsyncMock())
    run(cog._inspect(m))
    m.channel.send.assert_awaited_once()
    kw = m.channel.send.await_args.kwargs
    assert kw["delete_after"] == cog_mod.NOTICE_SECONDS
    assert "deleted in a short time" in kw["embed"].description
    assert "fatowin" not in kw["embed"].description                  # never repeats the scam
    assert kw["allowed_mentions"].users is False or kw["allowed_mentions"].users == []


def test_notice_failure_never_breaks_the_catch(cog, monkeypatch):
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=None))
    m = _msg("free $3500 at fatowin.com use GIFT")
    m.channel = SimpleNamespace(id=7, mention="#c", send=AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no")))
    assert run(cog._inspect(m)) is True
    m.delete.assert_awaited_once()


# ── flagging: mod-log first, self-deleting fallback when there is none ──
def _chan(cid, can=True, send=None):
    perms = SimpleNamespace(view_channel=can, send_messages=can, embed_links=can)
    ch = MagicMock(spec=discord.TextChannel)
    ch.id, ch.position, ch.mention = cid, cid, f"<#{cid}>"
    ch.permissions_for = lambda me: perms
    ch.send = send or AsyncMock()
    return ch


def _flag_setup(cog, monkeypatch, *, log_id=None, channels=(), system=None, scam_chan=None):
    from discord_bot.cogs import scam_shield as cog_mod
    monkeypatch.undo() if False else None
    cog._flag = cog_mod.ScamShieldCog._flag.__get__(cog)              # the fixture mocks _flag; use the real one
    monkeypatch.setattr(cog_mod.db, "get_automod_config", AsyncMock(return_value={"log_channel_id": log_id}), raising=False)
    guild = MagicMock()
    guild.id, guild.me, guild.system_channel, guild.text_channels = 555, object(), system, list(channels)
    guild.get_channel = lambda cid: next((c for c in channels if c.id == cid), None)
    m = _msg("free $3500 at fatowin.com use GIFT")
    m.guild = guild
    m.author = MagicMock(); m.author.id = 42; m.author.__str__ = lambda s: "scammer"
    m.channel = scam_chan or _chan(7)
    return m, cog_mod


def test_flag_goes_to_the_modlog_channel_with_details_and_does_not_self_delete(cog, monkeypatch):
    modlog = _chan(100)
    m, cm = _flag_setup(cog, monkeypatch, log_id=100, channels=[modlog])
    assert run(cog._flag(m, "domain", "fatowin.com", True, "snippet", None)) is None
    kw = modlog.send.await_args.kwargs
    assert "delete_after" not in kw and kw["embed"].description == "snippet"
    m.channel.send.assert_not_awaited()


@pytest.mark.parametrize("log_id", [None, 100])          # not configured, or configured but the channel no longer exists
def test_flag_without_a_modlog_posts_in_the_scam_channel_and_self_deletes(cog, monkeypatch, log_id):
    m, cm = _flag_setup(cog, monkeypatch, log_id=log_id)
    assert run(cog._flag(m, "domain", "fatowin.com", True, "free $3500 at fatowin.com", None)) is m.channel
    kw = m.channel.send.await_args.kwargs
    assert kw["delete_after"] == cm.FALLBACK_SECONDS
    d = kw["embed"].description
    assert "will be deleted in a short time" in d and "/modlog" in d and "removed" in d
    assert "fatowin" not in d and "free $3500" not in d              # public channel: never repeats the scam
    assert kw["allowed_mentions"].users is False or kw["allowed_mentions"].users == []


def test_flag_falls_back_when_the_modlog_channel_is_unwritable(cog, monkeypatch):
    modlog = _chan(100, can=False)
    m, cm = _flag_setup(cog, monkeypatch, log_id=100, channels=[modlog])
    assert run(cog._flag(m, "word", "x", False, "s", None)) is m.channel
    modlog.send.assert_not_awaited()
    assert "could not remove" in m.channel.send.await_args.kwargs["embed"].description


def test_flag_tries_other_channels_when_the_scam_channel_is_unwritable(cog, monkeypatch):
    blocked, system, other = _chan(7, can=False), _chan(50, can=False), _chan(60)
    m, cm = _flag_setup(cog, monkeypatch, channels=[other], system=system, scam_chan=blocked)
    assert run(cog._flag(m, "word", "x", True, "s", None)) is other
    other.send.assert_awaited_once()
    assert "<#7>" in other.send.await_args.kwargs["embed"].description      # names where it happened


def test_flag_with_nowhere_to_post_is_silent(cog, monkeypatch):
    m, cm = _flag_setup(cog, monkeypatch, channels=[_chan(60, can=False)], scam_chan=_chan(7, can=False))
    assert run(cog._flag(m, "word", "x", True, "s", None)) is None


def test_flag_send_failure_never_raises(cog, monkeypatch):
    boom = _chan(7, send=AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no")))
    m, cm = _flag_setup(cog, monkeypatch, scam_chan=boom)
    assert run(cog._flag(m, "word", "x", True, "s", None)) is None


def test_fallback_in_the_scam_channel_replaces_the_separate_notice(cog, monkeypatch):
    """One message in the channel, not two."""
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=None))
    m = _msg("free $3500 at fatowin.com use GIFT")
    m.channel = SimpleNamespace(id=7, mention="#c", send=AsyncMock())
    cog._flag = AsyncMock(return_value=m.channel)
    run(cog._inspect(m))
    m.channel.send.assert_not_awaited()
    cog._flag = AsyncMock(return_value=None)                           # mod-log used: public notice still posts
    m2 = _msg("free $3500 at fatowin.com use GIFT"); m2.author.id = 43; m2.channel = SimpleNamespace(id=7, mention="#c", send=AsyncMock())
    run(cog._inspect(m2))
    m2.channel.send.assert_awaited_once()


# ── Gemini model: default must not be the retired one, and the request must fit the model's thinking behaviour ──
def test_vision_default_model_is_not_the_retired_one(monkeypatch):
    from modules import scam_vision as sv
    monkeypatch.delenv("SCAM_VISION_MODEL", raising=False)
    assert sv.model() == sv.DEFAULT_MODEL and "2.5" not in sv.DEFAULT_MODEL and "1.5" not in sv.DEFAULT_MODEL
    monkeypatch.setenv("SCAM_VISION_MODEL", "gemini-custom")
    assert sv.model() == "gemini-custom"


def test_vision_generation_config_per_model():
    from modules import scam_vision as sv
    old = sv.generation_config("gemini-2.5-flash")
    assert old["thinkingConfig"] == {"thinkingBudget": 0} and old["maxOutputTokens"] == 16
    new = sv.generation_config("gemini-3.8-flash")
    assert "thinkingConfig" not in new and new["maxOutputTokens"] >= 256 and new["temperature"] == 0


@pytest.mark.asyncio
async def test_vision_ask_sends_the_chosen_model_and_reads_the_verdict(monkeypatch):
    import httpx
    from modules import scam_vision as sv
    monkeypatch.setenv("SCAM_VISION_API_KEY", "k"); monkeypatch.delenv("SCAM_VISION_MODEL", raising=False)
    seen = {}

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None, headers=None):
            seen["url"], seen["cfg"] = url, json["generationConfig"]
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "SCAM"}]}}]})
    monkeypatch.setattr(sv.httpx, "AsyncClient", FakeClient)
    sv._s.blocked_until = 0.0
    assert await sv._ask(b"x") is True
    assert "gemini-3.8-flash:generateContent" in seen["url"] and seen["cfg"]["maxOutputTokens"] >= 256


@pytest.mark.asyncio
async def test_vision_404_pauses_scan_and_reports_the_model(monkeypatch):
    import httpx
    from modules import scam_vision as sv
    monkeypatch.setenv("SCAM_VISION_API_KEY", "k"); monkeypatch.setenv("SCAM_VISION_MODEL", "gemini-2.5-flash")

    class Gone:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None, headers=None): return httpx.Response(404, text="no longer available")
    monkeypatch.setattr(sv.httpx, "AsyncClient", Gone)
    sv._s.blocked_until = 0.0
    assert await sv._ask(b"x") is None and sv._s.blocked_until > 0
    sv._s.blocked_until = 0.0



# ── OpenAI backup scan ──────────────────────────────────────────────────

def _failing_gemini(monkeypatch, calls=None):
    async def ask(jpeg):
        if calls is not None:
            calls.append("gemini")
        sv._note(False, "rate limit hit (429), free quota used up")
        sv._s.last_at += 1                                     # a real failed call always moves the clock
        return None
    monkeypatch.setattr(sv, "_ask", ask)


def _blob(n):
    return n.to_bytes(2, "big") * 10000


def test_caps_are_5_20_and_backup_caps_1_3(vision):
    assert (sv.FREE_GUILD_DAILY, sv.PREMIUM_GUILD_DAILY) == (5, 20)
    assert (sv.OPENAI_FREE_DAILY, sv.OPENAI_PREMIUM_DAILY) == (1, 3)
    assert run(sv.guild_cap(1)) == (5, False) and run(sv.openai_cap(1)) == (1, False)
    sv._is_premium.return_value = True
    assert run(sv.guild_cap(1)) == (20, True) and run(sv.openai_cap(1)) == (3, True)


def test_backup_env_vars_change_the_caps(vision, monkeypatch):
    monkeypatch.setenv("SCAM_VISION_OPENAI_FREE_DAILY", "2")
    monkeypatch.setenv("SCAM_VISION_OPENAI_PREMIUM_DAILY", "7")
    assert run(sv.openai_cap(1))[0] == 2
    sv._is_premium.return_value = True
    assert run(sv.openai_cap(1))[0] == 7


def test_backup_key_choice_and_availability(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False); monkeypatch.delenv("SCAM_VISION_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False); monkeypatch.delenv("SCAM_VISION_OPENAI_KEY", raising=False)
    assert not sv.has_key() and not sv.available()
    monkeypatch.setenv("OPENAI_API_KEY", "oa")
    assert sv.openai_key() == "oa" and sv.has_key() and sv.available()
    monkeypatch.setenv("SCAM_VISION_OPENAI_KEY", "oa-scam")
    assert sv.openai_key() == "oa-scam"


def test_backup_used_when_gemini_fails_and_free_server_gets_only_one(vision, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "oa")
    calls = []
    _failing_gemini(monkeypatch, calls)
    async def oai(jpeg):
        calls.append("openai"); return True
    monkeypatch.setattr(sv, "_ask_openai", oai)
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    monkeypatch.setenv("SCAM_VISION_PER_USER", "999")
    hit = run(sv.is_scam_image(_blob(1), 1, 10))
    assert hit and hit[0] == "vision"                          # OpenAI caught it
    assert calls == ["gemini", "openai"] and sv.openai_used_today(1) == 1 and sv.guild_used_today(1) == 1
    assert run(sv.is_scam_image(_blob(2), 1, 11)) is None       # free server: only 1 backup check per day
    assert calls == ["gemini", "openai", "gemini"]
    assert run(sv.is_scam_image(_blob(3), 2, 12))               # another server still has its own backup check
    assert sv.openai_used_today(2) == 1


def test_premium_server_gets_three_backup_checks(vision, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "oa")
    sv._is_premium.return_value = True
    _failing_gemini(monkeypatch)
    oai = AsyncMock(return_value=False)
    monkeypatch.setattr(sv, "_ask_openai", oai)
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    monkeypatch.setenv("SCAM_VISION_PER_USER", "999"); monkeypatch.setenv("SCAM_VISION_OPENAI_RPM", "999")
    for n in range(6):
        run(sv.is_scam_image(_blob(n), 1, 20 + n))
    assert oai.await_count == 3 and sv.openai_used_today(1) == 3


def test_backup_runs_when_gemini_is_paused_without_calling_it(vision, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "oa")
    sv._s.blocked_until = 10 ** 13                              # Gemini's circuit breaker is open
    gem = AsyncMock(return_value=False)
    monkeypatch.setattr(sv, "_ask", gem)
    monkeypatch.setattr(sv, "_ask_openai", AsyncMock(return_value=True))
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    assert run(sv.is_scam_image(_blob(5), 1, 30))
    gem.assert_not_awaited()
    assert sv.guild_used_today(1) == 0 and sv.openai_used_today(1) == 1   # only the backup cap was spent


def test_backup_only_setup_works_without_a_gemini_key(vision, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "oa")
    gem = AsyncMock(return_value=False)
    monkeypatch.setattr(sv, "_ask", gem)
    monkeypatch.setattr(sv, "_ask_openai", AsyncMock(return_value=True))
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    assert sv.available() and run(sv.is_scam_image(_blob(6), 1, 31))
    gem.assert_not_awaited()


def test_no_backup_when_gemini_answered_or_no_openai_key(vision, monkeypatch):
    oai = AsyncMock(return_value=True)
    monkeypatch.setattr(sv, "_ask_openai", oai)
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    monkeypatch.setenv("SCAM_VISION_PER_USER", "999")
    monkeypatch.setenv("OPENAI_API_KEY", "oa")
    async def safe(jpeg):
        sv._note(True, "ok"); sv._s.last_at += 1; return False
    monkeypatch.setattr(sv, "_ask", safe)
    assert run(sv.is_scam_image(_blob(7), 1, 40)) is None
    oai.assert_not_awaited()                                    # Gemini answered SAFE: no backup call
    monkeypatch.delenv("OPENAI_API_KEY")
    _failing_gemini(monkeypatch)
    assert run(sv.is_scam_image(_blob(8), 1, 41)) is None
    oai.assert_not_awaited()                                    # no OpenAI key: nothing to fall back to


def test_backup_respects_the_per_user_limit_when_gemini_is_paused(vision, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "oa"); monkeypatch.setenv("SCAM_VISION_PER_USER", "1")
    monkeypatch.setenv("SCAM_VISION_OPENAI_FREE_DAILY", "99"); monkeypatch.setenv("SCAM_VISION_OPENAI_RPM", "99")
    sv._s.blocked_until = 10 ** 13
    oai = AsyncMock(return_value=False)
    monkeypatch.setattr(sv, "_ask_openai", oai)
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    for n in range(4):
        run(sv.is_scam_image(_blob(50 + n), 1, 77))
    assert oai.await_count == 1


class _Resp:
    def __init__(self, code, payload=None, text=""):
        self.status_code, self._p, self.text = code, payload or {}, text
    def json(self):
        return self._p


def _fake_httpx(monkeypatch, resp, seen):
    class Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None, headers=None):
            seen.update(url=url, body=json, headers=headers)
            if isinstance(resp, Exception):
                raise resp
            return resp
    monkeypatch.setattr(sv.httpx, "AsyncClient", Client)


def test_openai_request_shape_and_verdicts(vision, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    seen = {}
    _fake_httpx(monkeypatch, _Resp(200, {"choices": [{"message": {"content": "SCAM"}}]}), seen)
    assert run(sv._ask_openai(b"jpg")) is True
    assert seen["url"] == sv.OPENAI_URL and seen["headers"]["Authorization"] == "Bearer sk-secret"
    body = seen["body"]
    assert body["model"] == "gpt-4o-mini" and body["temperature"] == 0
    parts = body["messages"][0]["content"]
    assert parts[0]["text"] == sv.PROMPT and parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert sv._s.o_last_ok is True
    _fake_httpx(monkeypatch, _Resp(200, {"choices": [{"message": {"content": "SAFE"}}]}), seen)
    assert run(sv._ask_openai(b"jpg")) is False
    _fake_httpx(monkeypatch, _Resp(200, {"choices": [{"message": {"content": "maybe"}}]}), seen)
    assert run(sv._ask_openai(b"jpg")) is None
    _fake_httpx(monkeypatch, _Resp(200, {"unexpected": 1}), seen)
    assert run(sv._ask_openai(b"jpg")) is None
    monkeypatch.setenv("SCAM_VISION_OPENAI_MODEL", "some-reasoning-model")
    _fake_httpx(monkeypatch, _Resp(200, {"choices": [{"message": {"content": "SAFE"}}]}), seen)
    run(sv._ask_openai(b"jpg"))
    assert "temperature" not in seen["body"] and seen["body"]["model"] == "some-reasoning-model"


@pytest.mark.parametrize("code,pause", [(429, 60), (503, 60), (401, 600), (404, 600)])
def test_openai_errors_pause_the_backup_and_never_leak_the_key(vision, monkeypatch, caplog, code, pause):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    _fake_httpx(monkeypatch, _Resp(code, text="boom"), {})
    with caplog.at_level("WARNING"):
        assert run(sv._ask_openai(b"jpg")) is None
    assert sv._s.o_blocked_until == pytest.approx(10 ** 12 + pause) and sv._s.o_last_ok is False
    assert "sk-secret" not in caplog.text and "sk-secret" not in sv._s.o_last_detail


def test_openai_network_error_fails_open(vision, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    _fake_httpx(monkeypatch, RuntimeError("down"), {})
    assert run(sv._ask_openai(b"jpg")) is None
    assert sv._s.o_blocked_until == pytest.approx(10 ** 12 + 30) and "RuntimeError" in sv._s.o_last_detail


def test_backup_has_its_own_pause_and_global_limits(vision, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk"); monkeypatch.setenv("SCAM_VISION_OPENAI_RPM", "2")
    monkeypatch.setenv("SCAM_VISION_OPENAI_FREE_DAILY", "99"); monkeypatch.setenv("SCAM_VISION_PER_USER", "999")
    sv._s.blocked_until = 10 ** 13
    oai = AsyncMock(return_value=False)
    monkeypatch.setattr(sv, "_ask_openai", oai)
    monkeypatch.setattr(sv, "prepare", lambda d: b"jpeg")
    for n in range(5):
        run(sv.is_scam_image(_blob(60 + n), n + 1, 90))
    assert oai.await_count == 2                                 # per-minute limit
    sv._s.o_calls.clear(); sv._s.o_blocked_until = 10 ** 13
    run(sv.is_scam_image(_blob(70), 9, 91))
    assert oai.await_count == 2                                 # its own pause is respected


def test_status_text_and_self_test_with_the_backup(vision, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "oa")
    assert "OpenAI backup: ready" in sv.status_text()
    sv._note_openai(False, "key rejected (401)")
    assert "OpenAI backup: ❌" in sv.status_text() and "key rejected" in sv.status_text()
    monkeypatch.delenv("GEMINI_API_KEY")
    assert sv.status_text().startswith("no Gemini key")
    monkeypatch.delenv("OPENAI_API_KEY")
    assert sv.status_text() == "no API key set"

    async def g(jpeg):
        sv._note(True, "ok"); sv._s.last_at += 1; return True
    async def o_bad(jpeg):
        sv._note_openai(False, "key rejected (401)"); sv._s.o_last_at += 1; return None
    monkeypatch.setenv("GEMINI_API_KEY", "k"); monkeypatch.setenv("OPENAI_API_KEY", "oa")
    monkeypatch.setattr(sv, "_ask", g); monkeypatch.setattr(sv, "_ask_openai", o_bad)
    ok, msg = run(sv.self_test())
    assert ok and "Gemini answered **SCAM**" in msg and "OpenAI backup problem: key rejected" in msg
    monkeypatch.delenv("GEMINI_API_KEY")
    ok, msg = run(sv.self_test())
    assert not ok and "OpenAI backup problem" in msg                 # backup-only setup and it is broken
    monkeypatch.delenv("OPENAI_API_KEY")
    ok, msg = run(sv.self_test())
    assert not ok and "OPENAI_API_KEY" in msg


def test_server_panel_shows_main_and_backup_limits_and_premium_perk_is_listed():
    from discord_bot.cogs._views_server_panel_p5 import ScamShieldView
    v = ScamShieldView.__new__(ScamShieldView)
    v.data = {"ai": {"on": True, "used": 2, "cap": 5, "premium": False, "backup_cap": 1, "backup_used": 0}}
    text = "\n".join(v._ai_lines())
    assert "up to **5** AI checks per day" in text and "Backup AI" in text and "**1** more checks" in text and "Premium" in text
    v.data = {"ai": {"on": True, "used": 0, "cap": 20, "premium": True}}
    assert "up to **20**" in "\n".join(v._ai_lines()) and "Backup AI" not in "\n".join(v._ai_lines())
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    from discord_bot.cogs import _views_premium as _vp
    perks = _vp._perks_text()
    assert "Scam Shield AI" in perks and "20 AI image scam checks" in perks
    assert "Scam Shield AI" in (root / "website/premium/index.html").read_text(encoding="utf-8")


# ── image upload in the Add image modal ──────────────────────────────────

def _up_png(seed=0):
    from PIL import Image
    im = Image.new("RGB", (64, 64))
    im.putdata([((x * 4 + seed) % 256, (y * 4) % 256, 90) for y in range(64) for x in range(64)])
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _up_att(data, name="scam.png", ctype="image/png", size=None):
    return SimpleNamespace(filename=name, content_type=ctype, size=size if size is not None else len(data),
                           read=AsyncMock(return_value=data))


def _upload_setup(monkeypatch, add_result=7):
    pv, v = _panel(monkeypatch)
    add = AsyncMock(return_value=add_result)
    monkeypatch.setattr(pv.ss, "add_rule", add)
    monkeypatch.setattr(pv.ss, "list_rules", AsyncMock(return_value=[]))
    monkeypatch.setattr(pv, "audit", MagicMock())
    monkeypatch.setattr(pv, "allowed_sections", lambda uid: {pv.SECTION})
    from modules import image_host
    host = AsyncMock(return_value=(11, 22, "https://cdn/x.png"))
    monkeypatch.setattr(image_host, "post_to_host", host)
    i = MagicMock()
    i.user.id = 1
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    i.edit_original_response = AsyncMock()
    return pv, v, add, host, i


def test_upload_creates_an_image_rule_and_copies_it_to_the_hosting_channel(monkeypatch):
    pv, v, add, host, i = _upload_setup(monkeypatch)
    m = pv.AddImageModal(v)
    m.files = SimpleNamespace(values=[_up_att(_up_png())])
    run(m.on_submit(i))
    add.assert_awaited_once()
    kind, pattern, uid, note = add.await_args.args
    assert kind == "image" and re.fullmatch(r"[0-9a-f]{16}", pattern) and uid == 1
    assert "hosted 11/22" in note
    host.assert_awaited_once()
    assert "Added 1 scam image rule" in v.notice


def test_reuploading_an_existing_image_rule_does_not_post_another_hosted_copy(monkeypatch):
    pv, v, add, host, i = _upload_setup(monkeypatch)
    data = _up_png()
    pattern = format(pv.ss.dhash(data), "016x")
    monkeypatch.setattr(pv.ss, "list_rules", AsyncMock(return_value=[{"id": 5, "kind": "image", "pattern": pattern, "note": None, "created_at": None}]))
    m = pv.AddImageModal(v)
    m.files = SimpleNamespace(values=[_up_att(data)])
    run(m.on_submit(i))
    host.assert_not_awaited()
    add.assert_not_awaited()
    assert "Nothing added" in v.notice


def test_upload_rejects_wrong_type_oversize_and_unreadable(monkeypatch):
    pv, v, add, host, i = _upload_setup(monkeypatch)
    m = pv.AddImageModal(v)
    m.files = SimpleNamespace(values=[_up_att(b"x", "a.pdf", "application/pdf"),
                                      _up_att(b"x", size=pv._UPLOAD_MAX_BYTES + 1)])
    run(m.on_submit(i))
    add.assert_not_awaited()
    assert "Skipped" in v.notice
    m.files = SimpleNamespace(values=[_up_att(b"not an image")])
    run(m.on_submit(i))
    add.assert_not_awaited()
    host.assert_not_awaited()
    assert "couldn't read" in v.notice


def test_upload_and_link_together_or_neither_add_nothing(monkeypatch):
    pv, v, add, host, i = _upload_setup(monkeypatch)
    m = pv.AddImageModal(v)
    m.files = SimpleNamespace(values=[_up_att(_up_png())])
    m.link._value = "https://discord.com/channels/1/2/3"
    run(m.on_submit(i))
    assert "not both" in v.notice
    m.files = SimpleNamespace(values=[])
    m.link._value = ""
    run(m.on_submit(i))
    assert "Nothing to add" in v.notice
    add.assert_not_awaited()


def test_upload_is_refused_for_users_without_the_scamshield_section(monkeypatch):
    pv, v, add, host, i = _upload_setup(monkeypatch)
    monkeypatch.setattr(pv, "allowed_sections", lambda uid: set())
    pv._denied = AsyncMock()
    m = pv.AddImageModal(v)
    m.files = SimpleNamespace(values=[_up_att(_up_png())])
    run(m.on_submit(i))
    add.assert_not_awaited()
    host.assert_not_awaited()
    i.followup.send.assert_awaited_once()                       # the modal already deferred, so it answers via followup


def test_hosted_copy_keeps_the_right_file_extension():
    from modules import image_host as ih
    assert ih._sniff_ext(b"\x89PNG\r\n\x1a\n....") == "png"
    assert ih._sniff_ext(b"GIF89a....") == "gif"
    assert ih._sniff_ext(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert ih._sniff_ext(b"\xff\xd8\xff") == "jpg"


# ── user scam submissions (button on the caught notice -> storage channel -> Approve / Deny) ──

def _sub_setup(monkeypatch):
    from discord_bot.cogs import _views_scam_submit as sub
    sub._last.clear()
    host = SimpleNamespace(send=AsyncMock())
    monkeypatch.setattr(sub, "_storage_channel", AsyncMock(return_value=host))
    monkeypatch.setattr(sub, "_owner_ids", lambda: frozenset({99}))
    i = MagicMock()
    i.user.id = 5
    i.user.bot = False
    i.guild.id = 77
    i.response.defer = AsyncMock()
    i.response.send_message = AsyncMock()
    i.followup.send = AsyncMock()
    return sub, host, i


def test_notice_has_a_submit_button(cog, monkeypatch):
    monkeypatch.setattr("discord_bot.ad_images._host_channel", AsyncMock(return_value=None))
    m = _msg("free $3500 at fatowin.com use GIFT")
    m.channel = SimpleNamespace(id=7, mention="#c", send=AsyncMock())
    run(cog._inspect(m))
    view = m.channel.send.await_args.kwargs["view"]
    assert [c.label for c in view.children] == ["Submit a scam"]


def test_submission_goes_to_storage_with_approve_and_deny(monkeypatch):
    sub, host, i = _sub_setup(monkeypatch)
    m = sub.SubmitScamModal()
    m.files = SimpleNamespace(values=[_up_att(_up_png())])
    m.details._value = "fake giveaway"
    run(m.on_submit(i))
    host.send.assert_awaited_once()
    kw = host.send.await_args.kwargs
    assert [b.label for b in kw["view"].children] == ["Approve", "Deny"]
    assert len(kw["files"]) == 1 and "5" in kw["embed"].footer.text
    assert "sent for review" in i.followup.send.await_args.args[0]


def test_submission_needs_something_and_is_rate_limited(monkeypatch):
    sub, host, i = _sub_setup(monkeypatch)
    m = sub.SubmitScamModal()
    m.files = SimpleNamespace(values=[])
    run(m.on_submit(i))
    host.send.assert_not_awaited()
    m.details._value = "a scam"
    run(m.on_submit(i))
    run(m.on_submit(i))
    host.send.assert_awaited_once()


def test_submission_rejects_wrong_files(monkeypatch):
    sub, host, i = _sub_setup(monkeypatch)
    m = sub.SubmitScamModal()
    m.files = SimpleNamespace(values=[_up_att(b"x", "a.pdf", "application/pdf")])
    run(m.on_submit(i))
    host.send.assert_not_awaited()


def _review_interaction(uid, data):
    i = MagicMock()
    i.user.id = uid
    i.response.defer = AsyncMock()
    i.response.send_message = AsyncMock()
    i.response.edit_message = AsyncMock()
    i.edit_original_response = AsyncMock()
    i.followup.send = AsyncMock()
    i.message.id = 123
    i.message.embeds = [discord.Embed(title="t")]
    i.message.attachments = [_up_att(data)]
    return i


def test_only_owners_can_review(monkeypatch):
    sub, host, _ = _sub_setup(monkeypatch)
    v = sub.ReviewView()
    i = _review_interaction(5, _up_png())
    assert run(v.interaction_check(i)) is False
    assert run(v.interaction_check(_review_interaction(99, _up_png()))) is True


def test_approve_adds_image_rules_and_deny_adds_nothing(monkeypatch):
    sub, host, _ = _sub_setup(monkeypatch)
    add = AsyncMock(return_value=3)
    monkeypatch.setattr(sub.ss, "add_rule", add)
    v = sub.ReviewView()
    i = _review_interaction(99, _up_png())
    run(v.approve.callback(i))
    add.assert_awaited_once()
    assert add.await_args.args[0] == "image"
    assert all(c.disabled for c in v.children)
    add.reset_mock()
    v2 = sub.ReviewView()
    run(v2.deny.callback(_review_interaction(99, _up_png())))
    add.assert_not_awaited()


def test_forced_sweep_runs_again_even_after_the_one_time_marker(monkeypatch):
    """Owner's Force scan: the sweep ignores the 'already done' marker and doesn't touch it."""
    from unittest.mock import AsyncMock
    from discord_bot.cogs import scam_shield as cog_mod
    c = cog_mod.ScamShieldCog.__new__(cog_mod.ScamShieldCog)
    c._sweep_lock = asyncio.Lock()
    c.bot = SimpleNamespace(clone_id=None, guilds=[], is_closed=lambda: False, user=None)
    monkeypatch.setattr(cog_mod.ss, "backfill_done", AsyncMock(return_value=True))
    monkeypatch.setattr(cog_mod.ss, "load", AsyncMock())
    monkeypatch.setattr(cog_mod.ss, "is_enabled", lambda: True)
    marked = AsyncMock()
    monkeypatch.setattr(cog_mod.ss, "mark_backfill_done", marked)
    summary = AsyncMock()
    monkeypatch.setattr(c, "_sweep_summary", summary, raising=False)
    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c._sweep_history())            # normal: skipped
    summary.assert_not_called()
    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c._sweep_history(force=True))  # forced: runs
    summary.assert_called_once()
    marked.assert_not_called()
