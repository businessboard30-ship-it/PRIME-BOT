"""A blacklisted account that chats in a server: every message deleted, quarantined (or kicked when there is no quarantine role) the first
time each day, flagged ONCE a day in the mod-log (optional one-tap quarantine, support link), DMed ONCE a day, never pinged, AI chat silent."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import config
from discord_bot.cogs import blacklist_watch as bw
from modules import admin_controls

BAD, GOOD, OWNER = 666, 1, 7


def run(c):
    return asyncio.run(c)


def ids(view):
    return [getattr(c, "custom_id", None) or "" for c in view.walk_children()]


def urls(view):
    return [getattr(c, "url", None) for c in view.walk_children() if getattr(c, "url", None)]


@pytest.fixture()
def world(monkeypatch):
    monkeypatch.setattr(config, "DISCORD_CLONE_ADMIN_IDS", {OWNER})

    async def blocked(uid):
        return uid == BAD
    monkeypatch.setattr(admin_controls, "user_blocked", blocked)

    async def no_reason(uid):
        return ""
    monkeypatch.setattr(admin_controls, "user_blacklist_reason", no_reason)

    class FakeDB:
        log_channel_id = 500

        async def get_automod_config(self, guild_id, clone_id):
            return {"log_channel_id": self.log_channel_id}
    fake = FakeDB()
    monkeypatch.setattr(bw, "db", fake)
    bot = MagicMock(); bot.clone_id = None
    cog = bw.BlacklistWatchCog(bot)
    cog._can_quarantine = AsyncMock(return_value=True)
    cog._act = AsyncMock(return_value="")
    return cog, fake


def make_message(user_id=BAD, guild_id=10, in_guild=True, is_bot=False, log_ok=True):
    log = MagicMock(spec=discord.TextChannel)
    log.send = AsyncMock()
    log.permissions_for = MagicMock(return_value=discord.Permissions.all())
    guild = MagicMock(); guild.id = guild_id
    guild.get_channel = MagicMock(side_effect=lambda cid: log if (cid == 500 and log_ok) else None)
    author = MagicMock(); author.id, author.bot, author.mention = user_id, is_bot, f"<@{user_id}>"
    author.send = AsyncMock()
    msg = MagicMock(); msg.guild = guild if in_guild else None; msg.author = author; msg.webhook_id = None
    msg.delete = AsyncMock()
    msg.channel.mention = "<#9>"
    return msg, log


def test_a_blacklisted_account_is_flagged_in_the_modlog_and_dmed_with_the_support_link(world):
    cog, _ = world
    msg, log = make_message()
    run(cog.on_message(msg))
    log.send.assert_awaited_once()
    assert log.send.await_args.kwargs["allowed_mentions"].users is False          # nobody is pinged
    view = log.send.await_args.kwargs["view"]
    text = "\n".join(c.content for c in view.walk_children() if isinstance(c, discord.ui.TextDisplay))
    assert "reconsider" in text and "<@666>" in text
    assert bw.support_url() in urls(view)
    msg.author.send.assert_awaited_once()
    assert bw.support_url() in msg.author.send.await_args.args[0]


def test_only_once_a_day_per_server_and_one_dm_overall(world):
    cog, _ = world
    m1, log1 = make_message(guild_id=10)
    run(cog.on_message(m1)); run(cog.on_message(m1)); run(cog.on_message(m1))
    assert log1.send.await_count == 1 and m1.author.send.await_count == 1
    m2, log2 = make_message(guild_id=20)                                          # another server: flagged there, but no second DM
    run(cog.on_message(m2))
    assert log2.send.await_count == 1 and m2.author.send.await_count == 0


def test_normal_people_owners_bots_and_dms_are_left_alone(world):
    cog, _ = world
    for kw in ({"user_id": GOOD}, {"user_id": OWNER}, {"is_bot": True}, {"in_guild": False}):
        msg, log = make_message(**kw)
        run(cog.on_message(msg))
        log.send.assert_not_awaited(); msg.author.send.assert_not_awaited()


def test_a_server_without_a_modlog_still_points_the_person_to_support(world):
    cog, _ = world
    msg, log = make_message(log_ok=False)
    run(cog.on_message(msg))
    log.send.assert_not_awaited()
    msg.author.send.assert_awaited_once()


def test_closed_dms_and_a_failing_modlog_never_raise(world):
    cog, _ = world
    msg, log = make_message()
    log.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no"))
    msg.author.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "closed"))
    run(cog.on_message(msg))                                                       # must not raise


def test_the_quarantine_button_only_exists_when_the_server_can_quarantine():
    user = MagicMock(); user.id, user.mention = BAD, "<@666>"
    with_btn = bw.flag_view(user, None, 10, None, True)
    without = bw.flag_view(user, None, 10, None, False)
    assert "bw:q:10:-:666" in ids(with_btn) and not any(i.startswith("bw:q:") for i in ids(without))
    assert bw.support_url() in urls(without)


def _click(member_perms, found=True):
    inter = MagicMock()
    inter.guild.id = 10
    inter.user.guild_permissions = member_perms
    inter.response.send_message = AsyncMock(); inter.response.defer = AsyncMock(); inter.followup.send = AsyncMock()
    inter.guild.get_member = MagicMock(return_value=MagicMock() if found else None)
    return inter


def test_quarantine_button_needs_manage_roles_and_uses_the_servers_own_quarantine(monkeypatch):
    from modules import server_panel_quarantine as q
    calls = []

    async def fake_q(guild, clone_id, actor, member, reason=""):
        calls.append((guild, clone_id, actor, member, reason))
        return True, "🔒 done"
    monkeypatch.setattr(q, "quarantine_member", fake_q)
    btn = bw.BlacklistQuarantineButton(10, None, BAD)
    nope = _click(discord.Permissions.none())
    run(btn.callback(nope))
    assert calls == [] and "manage roles" in nope.response.send_message.await_args.args[0]
    yes = _click(discord.Permissions(manage_roles=True))
    run(btn.callback(yes))
    assert len(calls) == 1 and calls[0][1] is None and "blacklist" in calls[0][4]
    yes.followup.send.assert_awaited_once()


def test_the_button_refuses_another_servers_click():
    btn = bw.BlacklistQuarantineButton(10, None, BAD)
    inter = _click(discord.Permissions.all())
    inter.guild.id = 99
    run(btn.callback(inter))
    assert "server it came from" in inter.response.send_message.await_args.args[0]


def test_the_block_message_points_to_support():
    assert config.DISCORD_SUPPORT_SERVER_INVITE in admin_controls.MSG_USER


def test_ai_chat_is_silent_for_a_blacklisted_person(world):
    from discord_bot.cogs import ai_tools as at
    cog = at.AIToolsCog.__new__(at.AIToolsCog)
    cog.bot = MagicMock()
    msg = MagicMock(); msg.author.bot = False; msg.author.id = BAD; msg.reply = AsyncMock(); msg.channel.send = AsyncMock()
    assert run(cog.on_bot_chat(msg)) is None
    msg.reply.assert_not_awaited(); msg.channel.send.assert_not_awaited()
    assert run(at.AIToolsCog._blacklisted_author(MagicMock(id=GOOD))) is False
    assert run(at.AIToolsCog._blacklisted_author(MagicMock(id=OWNER))) is False


SUPPORT_GID = 777


def test_a_blacklisted_person_can_chat_in_the_support_server(world, monkeypatch):
    """They are told to appeal in the support server, so there the watcher stays quiet and the AI answers."""
    from modules import admin_controls
    monkeypatch.setattr(config, "DISCORD_SUPPORT_SERVER_ID", SUPPORT_GID, raising=False)
    cog, _ = world
    msg, log = make_message(guild_id=SUPPORT_GID)
    run(cog.on_message(msg))
    log.send.assert_not_awaited(); msg.author.send.assert_not_awaited()
    assert admin_controls.is_support_server(SUPPORT_GID) and not admin_controls.is_support_server(10)

    from discord_bot.cogs import ai_tools as at
    support = MagicMock(); support.id = SUPPORT_GID
    other = MagicMock(); other.id = 10
    user = MagicMock(id=BAD)
    assert run(at.AIToolsCog._blacklisted_author(user, support)) is False       # may chat with the AI here
    assert run(at.AIToolsCog._blacklisted_author(user, other)) is True          # still silenced everywhere else
    assert run(at.AIToolsCog._blacklisted_author(user)) is True


def test_support_server_exemption_does_not_unblock_commands_or_misfire_when_unset(world, monkeypatch):
    from modules import admin_controls
    monkeypatch.setattr(config, "DISCORD_SUPPORT_SERVER_ID", 0, raising=False)   # unset: nothing is exempt
    assert not admin_controls.is_support_server(0) and not admin_controls.is_support_server(None)
    cog, _ = world
    msg, log = make_message(guild_id=10)
    run(cog.on_message(msg))
    log.send.assert_awaited_once()
    # slash commands use block_reason, which has no support-server carve-out
    import inspect
    assert "is_support_server" not in inspect.getsource(admin_controls.block_reason)


# ── the owner's reason is shown on the mod-log flag ──────────────────────

def flag_text(view):
    return "\n".join(c.content for c in view.walk_children() if isinstance(c, discord.ui.TextDisplay))


def test_the_flag_shows_the_reason_the_owner_typed(world, monkeypatch):
    cog, _ = world

    async def reason(uid):
        return "Scammed members in DMs" if uid == BAD else ""
    monkeypatch.setattr(admin_controls, "user_blacklist_reason", reason)
    msg, log = make_message()
    run(cog.on_message(msg))
    text = flag_text(log.send.await_args.kwargs["view"])
    assert "**Reason:** Scammed members in DMs" in text
    assert "reconsider" in text                                   # the rest of the flag is unchanged
    assert "Scammed" not in msg.author.send.await_args.args[0]    # the DM to the blacklisted person never carries it


def test_no_reason_means_no_reason_line(world):
    cog, _ = world
    msg, log = make_message()
    run(cog.on_message(msg))
    assert "Reason" not in flag_text(log.send.await_args.kwargs["view"])


def test_reason_line_is_one_safe_line():
    assert bw.reason_line("") == "" and bw.reason_line(None) == "" and bw.reason_line("   \n ") == ""
    line = bw.reason_line("spam\n\n@everyone <@123456789012345678> **bold** `x`")
    assert "\n" not in line.strip() and "@everyone" not in line.replace("@\u200beveryone", "")
    assert "<@123456789012345678>" not in line and "\\*\\*bold\\*\\*" in line
    assert len(bw.reason_line("x" * 1000)) < 330


def test_user_blacklist_reason_reads_real_reasons_only(monkeypatch):
    def pool_with(value=None, boom=False):
        conn = MagicMock()
        if boom:
            conn.fetchval = AsyncMock(side_effect=RuntimeError("db down"))
        else:
            conn.fetchval = AsyncMock(return_value=value)
        pool = MagicMock()
        pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
        pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        async def get_pool():
            return pool
        return get_pool

    for value, expected in (("  Scams   in DMs ", "Scams in DMs"), ("", ""), (None, ""),
                            (admin_controls.INSPECTOR_BLOCK_REASON, "")):
        monkeypatch.setattr(admin_controls, "_pool", pool_with(value))
        assert run(admin_controls.user_blacklist_reason(BAD)) == expected
    monkeypatch.setattr(admin_controls, "_pool", pool_with(boom=True))
    assert run(admin_controls.user_blacklist_reason(BAD)) == ""   # never raises


def test_inspector_block_button_uses_the_shared_placeholder():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[2] / "discord_bot/cogs/_views_admin_panel_inspect.py").read_text(encoding="utf-8")
    assert "ac.INSPECTOR_BLOCK_REASON" in src and '"Blocked from the user inspector"' not in src


def test_every_message_from_a_blacklisted_account_is_deleted_even_after_the_daily_flag(world):
    cog, _ = world
    msg, log = make_message()
    run(cog.on_message(msg)); run(cog.on_message(msg)); run(cog.on_message(msg))
    assert msg.delete.await_count == 3 and log.send.await_count == 1
    ok, _ = make_message(user_id=GOOD)
    run(cog.on_message(ok))
    ok.delete.assert_not_awaited()


def test_a_failed_delete_never_raises_and_the_rest_still_happens(world):
    cog, _ = world
    msg, log = make_message()
    msg.delete = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no"))
    run(cog.on_message(msg))
    log.send.assert_awaited_once(); msg.author.send.assert_awaited_once()


def test_the_action_runs_once_a_day_per_server_and_the_flag_says_what_was_done(world):
    cog, _ = world
    cog._act = AsyncMock(return_value="LOCKNOTE")
    msg, log = make_message()
    run(cog.on_message(msg)); run(cog.on_message(msg))
    assert cog._act.await_count == 1
    view = log.send.await_args.kwargs["view"]
    text = "\n".join(c.content for c in view.walk_children() if isinstance(c, discord.ui.TextDisplay))
    assert "LOCKNOTE" in text


def _real_act_member(top=1, me_top=5, kick=True, owner=False):
    member = MagicMock(spec=discord.Member); member.id = BAD; member.bot = False; member.top_role = top
    guild = MagicMock(); guild.id = 10; guild.owner_id = BAD if owner else 1
    guild.me.top_role = me_top; guild.me.guild_permissions.kick_members = kick
    guild.kick = AsyncMock()
    msg = MagicMock(); msg.guild = guild; msg.author = member
    return msg, guild


def test_quarantine_is_preferred_and_kick_is_the_fallback(monkeypatch):
    from modules import server_panel_quarantine as q
    cog = bw.BlacklistWatchCog(MagicMock())
    msg, guild = _real_act_member()
    cog._can_quarantine = AsyncMock(return_value=True)
    monkeypatch.setattr(q, "quarantine_member", AsyncMock(return_value=(True, "ok")))
    assert "Quarantined" in run(cog._act(msg, None)); guild.kick.assert_not_awaited()
    cog._can_quarantine = AsyncMock(return_value=False)
    assert "Kicked" in run(cog._act(msg, None)); guild.kick.assert_awaited_once()


def test_nobody_outranking_the_bot_or_the_owner_is_kicked():
    cog = bw.BlacklistWatchCog(MagicMock()); cog._can_quarantine = AsyncMock(return_value=False)
    for kw in ({"top": 9}, {"kick": False}, {"owner": True}):
        msg, guild = _real_act_member(**kw)
        assert "couldn't" in run(cog._act(msg, None)); guild.kick.assert_not_awaited()
