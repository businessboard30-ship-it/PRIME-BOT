"""AI 'rename a member': server admins / Manage Nicknames holders, and the BOT OWNER (main bot only) even without perms."""
import asyncio
from types import SimpleNamespace

import discord

import config
from modules import ai_command_guard as guard
from modules.ai_command_allowlist import AI_COMMANDS
from tests.unit.test_ai_server_ops import World, cog, plan  # noqa: F401  (reuse the fake Discord world)

OWNER_ID = 424242


def _spec():
    return next(s for s in AI_COMMANDS if s.command_path == "member nickname")


def _as_owner(w, monkeypatch, clone_id=None):
    monkeypatch.setattr(config, "DISCORD_CLONE_ADMIN_IDS", {OWNER_ID})
    w.actor.id = OWNER_ID
    w.actor.guild_permissions = discord.Permissions(0)          # no rights in this server at all
    w.i.permissions = w.actor.guild_permissions
    w.i.client = SimpleNamespace(clone_id=clone_id)


def test_only_the_expected_commands_opt_in_to_the_owner_override():
    # `member nickname` (original), plus the owner/Administrator warn + XP + level tools (discord_bot/cogs/ai_admin_ops.py),
    # which the owner explicitly asked to be runnable by the bot owner. Anything added here is a deliberate decision.
    assert [s.command_path for s in AI_COMMANDS if s.bot_owner_ok] == [
        "member nickname", "adminwarn", "adminunwarn", "adminwarnlist", "adminxp", "adminlevel", "adminxpinfo"]


def test_guard_lets_the_bot_owner_through_without_the_permission(monkeypatch):
    w = World(); _as_owner(w, monkeypatch)
    assert guard.check_spec_permissions(w.i, _spec()) == (True, None)


def test_guard_still_refuses_a_normal_member_without_the_permission(monkeypatch):
    monkeypatch.setattr(config, "DISCORD_CLONE_ADMIN_IDS", {OWNER_ID})
    w = World(actor_perms=0); w.i.client = SimpleNamespace(clone_id=None)
    ok, reason = guard.check_spec_permissions(w.i, _spec())
    assert not ok and "Manage Nicknames" in reason


def test_a_server_admin_and_a_manage_nicknames_holder_pass(monkeypatch):
    monkeypatch.setattr(config, "DISCORD_CLONE_ADMIN_IDS", {OWNER_ID})
    for perms in (discord.Permissions(administrator=True), discord.Permissions(manage_nicknames=True)):
        w = World(actor_perms=perms.value); w.i.client = SimpleNamespace(clone_id=None)
        assert guard.check_spec_permissions(w.i, _spec())[0] is True


def test_the_override_never_applies_on_a_clone(monkeypatch):
    w = World(); _as_owner(w, monkeypatch, clone_id=7)
    ok, _ = guard.check_spec_permissions(w.i, _spec())
    assert not ok
    assert "Manage Nicknames" in plan(cog_(), "member_nickname", w, member=w.target, nickname="x").error


def cog_():
    from discord_bot.cogs.ai_server_ops import AIServerOpsCog
    return AIServerOpsCog(SimpleNamespace())


def test_owner_can_rename_even_above_their_own_role_but_not_above_the_bot(monkeypatch):
    w = World(); _as_owner(w, monkeypatch)
    c = cog_()
    p = plan(c, "member_nickname", w, member=w.high_member, nickname="Renamed")   # above Helper (the asker's role) but below the bot
    assert p.error is None
    msg = asyncio.run(p.run())
    assert "Renamed" in msg and w.high_member.edit.await_args.kwargs["nick"] == "Renamed"
    w.high_member.top_role = w.botrole                                              # now at the bot's level
    assert "above mine" in plan(c, "member_nickname", w, member=w.high_member, nickname="x").error


def test_owner_still_cannot_rename_the_server_owner_and_the_bot_needs_its_own_permission(monkeypatch):
    w = World(); _as_owner(w, monkeypatch)
    assert "owner" in plan(cog_(), "member_nickname", w, member=w.owner, nickname="x").error
    w2 = World(bot_perms=0); _as_owner(w2, monkeypatch)
    assert "I don't have" in plan(cog_(), "member_nickname", w2, member=w2.target, nickname="x").error


def test_normal_admin_flow_is_unchanged_and_hierarchy_still_applies_to_them(monkeypatch):
    monkeypatch.setattr(config, "DISCORD_CLONE_ADMIN_IDS", {OWNER_ID})
    w = World(); w.i.client = SimpleNamespace(clone_id=None)
    c = cog_()
    assert plan(c, "member_nickname", w, member=w.target, nickname="Cool").error is None
    assert "above yours" in plan(c, "member_nickname", w, member=w.high_member, nickname="x").error
