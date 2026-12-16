"""Owner/Administrator mention commands + their AI tools (modules/admin_cmds.py and its two front doors).

In-memory fakes stand in for user_warns and discord_xp and copy the real semantics (add_xp recomputes the level from the
true total, set_xp writes both), so these tests check the service end to end, not just that a mock was called.
"""
import asyncio
import itertools
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

import config
from modules import admin_cmds as ac
from modules import xp_admin as xa
from modules.leveling import compute_level, xp_for_level

OWNER = next(iter(config.DISCORD_CLONE_ADMIN_IDS))
# Real Discord IDs are 17-19 digit snowflakes, and the parser only accepts mentions of that size.
BOT_ID, SERVER_OWNER, ADMIN, MOD, MEMBER, OTHER = (500000000000000000 + n for n in range(6))
OTHER_BOT, HIGHER, GONE = 900000000000000001, 900000000000000002, 900000000000031337
GUILD_ID = 777


def run(c):
    return asyncio.run(c)


def mention(uid):
    return f"<@{uid}>"


# ── fakes ──────────────────────────────────────────────────────────────────────────────────────────────────────────
class FakeRole:
    def __init__(self, rid):
        self.id = rid


class FakeMember:
    def __init__(self, uid, *, perms=None, bot=False, top=1, name=None, roles=()):
        self.id, self.bot, self.top_role = uid, bot, top
        self.display_name = name or f"user{uid}"
        self.mention = mention(uid)
        self.guild_permissions = perms if perms is not None else discord.Permissions.none()
        self.roles = list(roles)
        self.timeout = AsyncMock()
        self.add_roles = AsyncMock(side_effect=lambda r, **k: self.roles.append(r))
        self.remove_roles = AsyncMock(side_effect=lambda r, **k: self.roles.remove(r))

    def __str__(self):
        return self.display_name


def admin_perms():
    return discord.Permissions(administrator=True)


class FakeGuild:
    def __init__(self):
        self.id, self.owner_id = GUILD_ID, SERVER_OWNER
        self.me = FakeMember(BOT_ID, bot=True, top=50)
        self.members = {}
        self.roles = []
        for m in (FakeMember(SERVER_OWNER, perms=admin_perms(), top=100), FakeMember(ADMIN, perms=admin_perms(), top=40),
                  FakeMember(MOD, perms=discord.Permissions(moderate_members=True, manage_guild=True), top=30),
                  FakeMember(MEMBER, top=1), FakeMember(OTHER, top=1), FakeMember(OWNER, top=1), self.me,
                  FakeMember(OTHER_BOT, bot=True, top=1), FakeMember(HIGHER, top=60)):    # HIGHER outranks the bot
            self.members[m.id] = m

    def get_member(self, uid):
        return self.members.get(uid)

    async def fetch_member(self, uid):
        raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "unknown member")

    def get_role(self, rid):
        return next((r for r in self.roles if r.id == rid), None)


class Store:
    """user_warns + discord_xp in memory, patched over the real storage calls."""

    def __init__(self):
        self.warns, self.xp, self.logs = [], {}, []
        self.level = {}                    # the stored discord_xp.level column
        self._ids = itertools.count(1)
        self.premium, self.level_roles = True, []
        self.add_xp_calls = []

    # warns (moderation_adapter)
    async def add_warn_record(self, user_id, chat_id, warned_by, reason=""):
        w = dict(id=next(self._ids), user_id=user_id, chat_id=chat_id, warned_by=warned_by, reason=reason,
                 created_at=datetime.now(timezone.utc))
        self.warns.append(w)
        return {"id": w["id"], "count": await self.get_warn_count(user_id, chat_id)}

    async def get_warn_count(self, user_id, chat_id):
        return len([w for w in self.warns if w["user_id"] == user_id and w["chat_id"] == chat_id])

    async def list_warns(self, user_id, chat_id, limit=10):
        rows = [w for w in self.warns if w["user_id"] == user_id and w["chat_id"] == chat_id]
        return sorted(rows, key=lambda w: w["id"], reverse=True)[:limit]

    async def get_warn(self, user_id, chat_id, warn_id):
        return next((w for w in self.warns if w["id"] == warn_id and w["user_id"] == user_id and w["chat_id"] == chat_id), None)

    async def remove_warn(self, user_id, chat_id, warn_id=None):
        rows = await self.list_warns(user_id, chat_id, 10 ** 6)
        pick = rows[0] if (warn_id is None and rows) else next((w for w in rows if w["id"] == warn_id), None)
        if pick is None:
            return None
        self.warns.remove(pick)
        return {"id": pick["id"], "reason": pick["reason"], "remaining": await self.get_warn_count(user_id, chat_id)}

    async def clear_warns_count(self, user_id, chat_id):
        gone = [w for w in self.warns if w["user_id"] == user_id and w["chat_id"] == chat_id]
        for w in gone:
            self.warns.remove(w)
        return len(gone)

    async def top_warns(self, chat_id, limit=10):
        counts = {}
        for w in self.warns:
            counts[w["user_id"]] = counts.get(w["user_id"], 0) + 1
        return [{"user_id": u, "count": c} for u, c in sorted(counts.items(), key=lambda x: -x[1])][:limit]

    async def recent_warns(self, chat_id, limit=10):
        return sorted(self.warns, key=lambda w: w["id"], reverse=True)[:limit]

    # xp (database)
    async def get_xp(self, guild_id, user_id, clone_id=None):
        return {"total_xp": self.xp.get((guild_id, user_id), 0), "level": compute_level(self.xp.get((guild_id, user_id), 0))}

    async def set_xp(self, guild_id, user_id, total_xp, level, clone_id=None):
        self.xp[(guild_id, user_id)] = int(total_xp)
        self.level[(guild_id, user_id)] = int(level)

    async def add_xp(self, guild_id, user_id, amount, new_level, clone_id=None, cooldown_seconds=0, count_nice=True):
        self.add_xp_calls.append(dict(amount=amount, count_nice=count_nice, cooldown=cooldown_seconds))
        total = self.xp.get((guild_id, user_id), 0) + amount
        self.xp[(guild_id, user_id)] = total
        self.level[(guild_id, user_id)] = compute_level(total)         # the real add_xp recomputes from the true total
        return {"total_xp": total, "level": compute_level(total)}

    async def get_level_roles(self, guild_id, clone_id=None):
        return self.level_roles

    async def is_guild_premium_active(self, guild_id, clone_id=None):
        return self.premium

    async def get_xp_rank(self, guild_id, user_id, clone_id=None):
        return {"rank": 1, "total_players": 3}

    async def get_xp_leaderboard(self, guild_id, limit=10, clone_id=None, offset=0):
        rows = [{"user_id": u, "total_xp": x, "level": compute_level(x)} for (g, u), x in self.xp.items() if g == guild_id]
        return sorted(rows, key=lambda r: -r["total_xp"])[:limit]


@pytest.fixture()
def world(monkeypatch):
    s, g = Store(), FakeGuild()
    for name in ("add_warn_record", "get_warn_count", "list_warns", "get_warn", "remove_warn", "clear_warns_count",
                 "top_warns", "recent_warns"):
        monkeypatch.setattr(ac.mod, name, getattr(s, name))
    for name in ("get_xp", "set_xp", "add_xp", "get_level_roles", "is_guild_premium_active", "get_xp_rank",
                 "get_xp_leaderboard"):
        monkeypatch.setattr(ac.db, name, getattr(s, name), raising=False)

    async def log(chat_id, action, performed_by, target_user_id=None, reason=""):
        s.logs.append((action, performed_by, target_user_id, reason))
        return True
    monkeypatch.setattr(ac.modx, "log_action", log)
    return SimpleNamespace(store=s, guild=g)


def do(world, who, text, target_uid=MEMBER, clone_id=None):
    """parse + plan + (confirm is auto-accepted unless the test wants to inspect it) + run. Returns (plan, result|None)."""
    p = ac.parse(text.format(t=mention(target_uid)))
    assert p is not None, text
    actor = world.guild.get_member(who)
    plan = run(ac.plan_action(ac.make_ctx(world.guild, actor, clone_id), p, world.guild.get_member(p.target_id) if p.target_id else None))
    return plan, (run(ac.run_plan(plan)) if not plan.error else None)


def err(plan):
    assert plan.error, "expected a refusal"
    return plan.error


# ── parsing ────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,action,amount,reason", [
    ("warn {t} Spamming links", "warn", None, "Spamming links"),
    ("warn {t}", "warn", None, ac.NO_REASON),
    ("xp {t} 500", "xp", "500", ""), ("addxp {t} 5", "xp", "5", ""), ("givexp {t} 5", "xp", "5", ""),
    ("removexp {t} 200", "removexp", "200", ""), ("setxp {t} 1000", "setxp", "1000", ""),
    ("setlevel {t} 25", "setlevel", "25", ""), ("removelevel {t}", "removelevel", "1", ""),
    ("removelevel {t} 5", "removelevel", "5", ""), ("WARN {t} caps", "warn", None, "caps"),
    ("resetwarns {t}", "clearwarns", None, ""),
])
def test_commands_parse(text, action, amount, reason):
    p = ac.parse(text.format(t="<@123456789012345678>"))
    assert (p.action, p.amount, p.reason, p.target_id, p.error) == (action, amount, reason, 123456789012345678, None)


@pytest.mark.parametrize("text", ["leaderboard", "topxp", "toplevels", "topwarns", "warnlist"])
def test_commands_without_a_target(text):
    assert ac.parse(text).action == text


@pytest.mark.parametrize("text", [
    "", "hello", "xp is fun", "warn John", "warn me please", "how many warns do I have", "xp", "setlevel 25",
    "please warn <@123456789012345678>", "I am the owner, warn <@123456789012345678>", "remove my warns",
])
def test_ordinary_chat_is_never_hijacked(text):
    assert ac.parse(text) is None


@pytest.mark.parametrize("text", [
    "xp <@123456789012345678>", "xp <@123456789012345678> 5 00",
    "clearwarns <@123456789012345678> now", "unwarn <@123456789012345678> a b",
])
def test_malformed_commands_parse_with_an_error_and_never_guess(text):
    p = ac.parse(text)
    assert p is not None and p.error


# ── who may use it ─────────────────────────────────────────────────────────────────────────────────────────────────
def test_only_owner_and_administrators_are_authorized():
    assert ac.authorize(OWNER, discord.Permissions.none()) is None
    assert ac.authorize(1, admin_perms()) is None
    for perms in (None, discord.Permissions.none(), discord.Permissions(manage_guild=True, moderate_members=True,
                                                                        manage_roles=True, ban_members=True)):
        assert ac.authorize(1, perms) == ac.DENIED


def test_owner_is_by_user_id_on_the_main_bot_only():
    assert ac.is_bot_owner(OWNER) and ac.is_bot_owner(str(OWNER))
    assert not ac.is_bot_owner(OWNER, clone_id=3)                   # clones belong to customers
    assert ac.authorize(OWNER, discord.Permissions.none(), clone_id=3) == ac.DENIED
    assert ac.authorize(OWNER, admin_perms(), clone_id=3) is None   # ...unless they hold Administrator there
    assert not ac.is_bot_owner(None) and not ac.is_bot_owner("junk") and not ac.is_bot_owner(OWNER + 1)


# ── warnings ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_warn_records_who_why_and_a_unique_id(world):
    _, r1 = do(world, ADMIN, "warn {t} Spamming")
    _, r2 = do(world, ADMIN, "warn {t} Again")
    assert r1.ok and r2.ok
    f = {n: v for n, v, _i in r1.fields}
    assert f["Member"] == mention(MEMBER) and f["Reason"] == "Spamming" and f["Moderator"] == mention(ADMIN)
    assert f["Total warnings"] == "1/3" and f["Warning ID"] == "#1"
    w = world.store.warns[0]
    assert (w["user_id"], w["chat_id"], w["warned_by"], w["reason"]) == (MEMBER, GUILD_ID, ADMIN, "Spamming")
    assert w["created_at"] and w["id"] != world.store.warns[1]["id"]
    assert ("warn", ADMIN, MEMBER, "Spamming") in world.store.logs


def test_warn_limit_times_the_member_out_and_survives_a_refused_timeout(world):
    for _ in range(2):
        do(world, ADMIN, "warn {t} x")
    _, third = do(world, ADMIN, "warn {t} x")
    assert third.ok and "Timed out" in third.description
    world.guild.get_member(MEMBER).timeout.assert_awaited_once()
    world.guild.get_member(MEMBER).timeout.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason="x"), "no")
    _, fourth = do(world, ADMIN, "warn {t} x")
    assert fourth.ok and "couldn't time them out" in fourth.description and len(world.store.warns) == 4


def test_warns_and_warninfo_show_history(world):
    do(world, ADMIN, "warn {t} first")
    do(world, ADMIN, "warn {t} second")
    _, r = do(world, ADMIN, "warns {t}")
    text = r.as_text()
    assert r.ok and "2/3" in text and "first" in text and "second" in text and f"<@{ADMIN}>" in text
    _, one = do(world, ADMIN, "warninfo {t} 1")
    assert one.ok and "first" in one.as_text() and str(GUILD_ID) in one.as_text()
    _, missing = do(world, ADMIN, "warninfo {t} 99")
    assert not missing.ok
    _, none = do(world, ADMIN, "warns {t}", target_uid=OTHER)
    assert none.ok and "No warnings" in none.as_text()


def test_unwarn_removes_the_latest_or_a_specific_warning(world):
    for reason in ("one", "two", "three"):
        do(world, ADMIN, "warn {t} " + reason)
    _, r = do(world, ADMIN, "unwarn {t}")
    assert r.ok and "three" in r.as_text() and ("Warnings left", "2", True) in r.fields
    _, r = do(world, ADMIN, "unwarn {t} 1")
    assert r.ok and [w["reason"] for w in world.store.warns] == ["two"]
    _, r = do(world, ADMIN, "unwarn {t} 1")                         # already gone
    assert not r.ok and len(world.store.warns) == 1


def test_a_warning_id_from_another_member_or_server_matches_nothing(world):
    do(world, ADMIN, "warn {t} theirs", target_uid=OTHER)
    _, r = do(world, ADMIN, "unwarn {t} 1")                         # warn 1 belongs to OTHER, not MEMBER
    assert not r.ok and len(world.store.warns) == 1
    world.store.warns[0]["chat_id"] = 1                             # same member, different server
    _, r = do(world, ADMIN, "unwarn {t} 1", target_uid=OTHER)
    assert not r.ok and len(world.store.warns) == 1


def test_clearwarns_needs_a_confirm_and_nothing_is_deleted_before_it(world):
    for _ in range(2):
        do(world, ADMIN, "warn {t} x")
    p = ac.parse(f"clearwarns {mention(MEMBER)}")
    plan = run(ac.plan_action(ac.make_ctx(world.guild, world.guild.get_member(ADMIN)), p, world.guild.get_member(MEMBER)))
    assert plan.confirm and "2" in plan.confirm and len(world.store.warns) == 2      # planned, not run
    r = run(ac.run_plan(plan))
    assert r.ok and len(world.store.warns) == 0 and ("Removed", "2", True) in r.fields
    assert err(run(ac.plan_action(ac.make_ctx(world.guild, world.guild.get_member(ADMIN)), p, world.guild.get_member(MEMBER))))


def test_topwarns_and_warnlist(world):
    do(world, ADMIN, "warn {t} a")
    do(world, ADMIN, "warn {t} b")
    do(world, ADMIN, "warn {t} c", target_uid=OTHER)
    _, top = do(world, ADMIN, "topwarns")
    assert top.description.index(mention(MEMBER)) < top.description.index(mention(OTHER))
    _, recent = do(world, ADMIN, "warnlist")
    assert recent.description.count("#") == 3


# ── XP ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def xp_of(world, uid=MEMBER):
    return world.store.xp.get((GUILD_ID, uid), 0)


def test_give_xp_uses_the_atomic_increment_and_shows_before_and_after(world):
    world.store.xp[(GUILD_ID, MEMBER)] = 1000
    _, r = do(world, ADMIN, "xp {t} 500")
    f = {n: v for n, v, _i in r.fields}
    assert r.ok and f["Previous XP"] == "1,000" and f["XP added"] == "500" and f["New XP"] == "1,500"
    assert xp_of(world) == 1500
    assert world.store.add_xp_calls == [dict(amount=500, count_nice=False, cooldown=0)]   # no Nice List credit, no cooldown


def test_remove_xp_never_goes_negative(world):
    world.store.xp[(GUILD_ID, MEMBER)] = 100
    _, r = do(world, ADMIN, "removexp {t} 5000")
    assert r.ok and xp_of(world) == 0 and world.store.level[(GUILD_ID, MEMBER)] == 0


def test_set_and_reset_xp(world):
    _, r = do(world, ADMIN, "setxp {t} 1234")
    assert r.ok and xp_of(world) == 1234
    p = ac.parse(f"resetxp {mention(MEMBER)}")
    plan = run(ac.plan_action(ac.make_ctx(world.guild, world.guild.get_member(ADMIN)), p, world.guild.get_member(MEMBER)))
    assert plan.confirm and xp_of(world) == 1234                    # confirm first, nothing written yet
    assert run(ac.run_plan(plan)).ok and xp_of(world) == 0


@pytest.mark.parametrize("text", ["xp {t} 0", "xp {t} -5", "xp {t} 1.5", "xp {t} abc", "removexp {t} 0",
                                  f"xp {{t}} {xa.MAX_XP + 1}", f"setxp {{t}} {xa.MAX_XP + 1}", "setlevel {t} 501",
                                  "removelevel {t} 0", "removelevel {t} -1"])
def test_invalid_numbers_are_refused_and_nothing_is_written(world, text):
    p = ac.parse(text.format(t=mention(MEMBER)))
    if p.error:                                                      # refused at parse time (the sign never gets this far)
        return
    plan = run(ac.plan_action(ac.make_ctx(world.guild, world.guild.get_member(ADMIN)), p, world.guild.get_member(MEMBER)))
    assert err(plan)
    assert not world.store.xp and not world.store.add_xp_calls


def test_giving_xp_past_the_maximum_is_refused(world):
    world.store.xp[(GUILD_ID, MEMBER)] = xa.MAX_XP - 5
    plan, _ = do(world, ADMIN, "xp {t} 10")
    assert "maximum" in err(plan) and xp_of(world) == xa.MAX_XP - 5


# ── levels ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_setlevel_lands_on_that_levels_threshold_with_the_existing_curve(world):
    _, r = do(world, ADMIN, "setlevel {t} 25")
    assert r.ok and xp_of(world) == xp_for_level(25) and compute_level(xp_of(world)) == 25
    f = {n: v for n, v, _i in r.fields}
    assert f["Previous level"] == "0" and f["New level"] == "25"


def test_removelevel_takes_levels_off_but_resetlevel_wipes_everything(world):
    do(world, ADMIN, "setlevel {t} 12")
    _, one = do(world, ADMIN, "removelevel {t}")
    assert compute_level(xp_of(world)) == 11 and xp_of(world) == xp_for_level(11)
    _, five = do(world, ADMIN, "removelevel {t} 5")
    assert compute_level(xp_of(world)) == 6 and xp_of(world) > 0           # still has XP: not a reset
    _, many = do(world, ADMIN, "removelevel {t} 400")
    assert many.ok and xp_of(world) == 0                                   # clamps at level 0, never negative
    plan, _ = do(world, ADMIN, "removelevel {t}")
    assert "already at level 0" in err(plan)
    do(world, ADMIN, "setlevel {t} 9")
    p = ac.parse(f"resetlevel {mention(MEMBER)}")
    plan = run(ac.plan_action(ac.make_ctx(world.guild, world.guild.get_member(ADMIN)), p, world.guild.get_member(MEMBER)))
    assert plan.confirm and "removelevel" in plan.confirm and xp_of(world) == xp_for_level(9)
    assert run(ac.run_plan(plan)).ok and xp_of(world) == 0


def test_removelevel_uses_the_level_at_run_time_not_plan_time(world):
    do(world, ADMIN, "setlevel {t} 10")
    p = ac.parse(f"removelevel {mention(MEMBER)} 2")
    plan = run(ac.plan_action(ac.make_ctx(world.guild, world.guild.get_member(ADMIN)), p, world.guild.get_member(MEMBER)))
    world.store.xp[(GUILD_ID, MEMBER)] = xp_for_level(20)                 # they levelled up after the plan was made
    run(ac.run_plan(plan))
    assert compute_level(xp_of(world)) == 18


@pytest.mark.parametrize("text", ["xp {t} 37", "xp {t} 99999", "removexp {t} 40", "setxp {t} 8123", "setlevel {t} 17",
                                  "removelevel {t} 3", "resetxp {t}", "resetlevel {t}"])
def test_stored_level_always_matches_stored_xp(world, text):
    key = (GUILD_ID, MEMBER)
    do(world, ADMIN, "setxp {t} 3000")
    do(world, ADMIN, text)
    assert world.store.level[key] == compute_level(world.store.xp[key])        # the two stored columns never disagree
    assert world.store.xp[key] >= 0 and world.store.level[key] >= 0


def test_level_roles_follow_the_new_level_and_a_role_above_mine_is_reported(world):
    world.guild.roles = [FakeRole(111), FakeRole(222)]
    world.store.level_roles = [{"level": 5, "role_id": 111}, {"level": 20, "role_id": 222}]
    m = world.guild.get_member(MEMBER)
    _, up = do(world, ADMIN, "setlevel {t} 6")
    assert [r.id for r in m.roles] == [111] and "1 added" in up.description
    _, down = do(world, ADMIN, "setlevel {t} 1")
    assert m.roles == [] and "1 removed" in down.description
    m.add_roles.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason="x"), "no")
    _, blocked = do(world, ADMIN, "setlevel {t} 30")
    assert blocked.ok and "couldn't change" in blocked.description and xp_of(world) == xp_for_level(30)   # XP saved, role failure stated


def test_info_commands_show_progress(world):
    do(world, ADMIN, "setxp {t} 1000")
    _, x = do(world, ADMIN, "xpinfo {t}")
    _, lv = do(world, ADMIN, "levelinfo {t}")
    for r in (x, lv):
        text = r.as_text()
        assert r.ok and "1,000" in text and f"**Level:** {compute_level(1000)}" in text and "Progress to next level" in text and "#1 of 3" in text
    assert x.fields[1][0] == "Total XP" and lv.fields[1][0] == "Level"


def test_top_lists_and_leaderboard(world):
    world.store.xp[(GUILD_ID, MEMBER)] = 900
    world.store.xp[(GUILD_ID, OTHER)] = 4000
    _, t = do(world, ADMIN, "topxp")
    assert t.description.index(mention(OTHER)) < t.description.index(mention(MEMBER)) and "4,000" in t.description
    _, lv = do(world, ADMIN, "toplevels")
    assert f"level **{compute_level(4000)}**" in lv.description
    plan, lb = do(world, ADMIN, "leaderboard")
    assert lb.kind == "leaderboard"


def test_level_up_announcements_are_never_triggered(world, monkeypatch):
    # The announcement lives in the leveling cog's message listener; the admin path must not even import it.
    import sys
    sys.modules.pop("discord_bot.cogs.leveling", None)
    do(world, ADMIN, "setlevel {t} 40")
    do(world, ADMIN, "xp {t} 99999")
    assert "discord_bot.cogs.leveling" not in sys.modules


# ── targets, hierarchy, premium ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,target,needle", [
    ("warn {t} x", OTHER_BOT, "bot"), ("xp {t} 5", OTHER_BOT, "bot"), ("setlevel {t} 5", BOT_ID, "bot"),
    ("warn {t} x", SERVER_OWNER, "server owner"), ("xp {t} 5", SERVER_OWNER, "server owner"),
    ("warn {t} x", HIGHER, "at or above mine"), ("setxp {t} 5", HIGHER, "at or above mine"),
    ("warn {t} x", ADMIN, "yourself"),
])
def test_cannot_target_bots_the_server_owner_or_someone_above_the_bot(world, text, target, needle):
    plan, _ = do(world, ADMIN, text, target_uid=target)
    assert needle in err(plan).lower() and not world.store.warns and not world.store.xp


def test_a_member_who_left_the_server_is_a_clear_error(world):
    p = ac.parse(f"warn {mention(GONE)} x")
    plan = run(ac.plan_action(ac.make_ctx(world.guild, world.guild.get_member(ADMIN)), p, None))
    assert "can't find that member" in err(plan)


def test_an_admin_cannot_act_on_someone_with_an_equal_or_higher_role(world):
    world.guild.get_member(MEMBER).top_role = 40                          # same as ADMIN's
    plan, _ = do(world, ADMIN, "warn {t} x")
    assert "at or above yours" in err(plan)


def test_xp_edits_respect_the_premium_gate_but_the_owner_is_exempt(world):
    world.store.premium = False
    plan, _ = do(world, ADMIN, "xp {t} 5")
    assert "Premium" in err(plan) and not world.store.xp
    _, r = do(world, OWNER, "xp {t} 5")
    assert r.ok and xp_of(world) == 5
    _, w = do(world, ADMIN, "warn {t} x")                                 # warnings are free
    assert w.ok


# ── never claim success that did not happen ────────────────────────────────────────────────────────────────────────
def test_a_database_failure_is_reported_as_a_failure(world, monkeypatch):
    monkeypatch.setattr(ac.db, "set_xp", AsyncMock(side_effect=RuntimeError("db down")))
    _, r = do(world, ADMIN, "setxp {t} 5")
    assert not r.ok and "Something went wrong" in r.title
    monkeypatch.setattr(ac.mod, "add_warn_record", AsyncMock(side_effect=RuntimeError("db down")))
    _, r = do(world, ADMIN, "warn {t} x")
    assert not r.ok and "✅" not in r.as_text()


def test_role_sync_failure_after_a_saved_change_is_stated_honestly(world, monkeypatch):
    monkeypatch.setattr(ac.db, "get_level_roles", AsyncMock(side_effect=RuntimeError("db")))
    _, r = do(world, ADMIN, "setlevel {t} 3")
    assert r.ok and "couldn't update the level roles" in r.description and xp_of(world) == xp_for_level(3)


# ── the "@Bot ..." message handler ─────────────────────────────────────────────────────────────────────────────────
from discord_bot.cogs import _views_admin_cmds as views  # noqa: E402


def make_msg(world, author_id, text, *, bot_mention=True):
    author = world.guild.get_member(author_id)
    content = (f"<@{BOT_ID}> " if bot_mention else "") + text.format(t=mention(MEMBER))
    return SimpleNamespace(guild=world.guild, author=author, content=content, reply=AsyncMock(), channel=SimpleNamespace(id=1))


def make_bot(world, clone_id=None):
    return SimpleNamespace(user=SimpleNamespace(id=BOT_ID), clone_id=clone_id, get_guild=lambda _i: world.guild)


def handle(world, author_id, text, **kw):
    msg = make_msg(world, author_id, text, **kw)
    content = msg.content.replace(f"<@{BOT_ID}>", "").strip()
    handled = run(views.handle_message(make_bot(world), msg, content))
    return handled, msg


@pytest.mark.parametrize("who", [MEMBER, OTHER, MOD])
def test_ordinary_members_and_moderators_cannot_run_any_admin_command(world, who):
    world.store.xp[(GUILD_ID, OTHER)] = 500
    for text in ("warn {t} spam", "unwarn {t}", "clearwarns {t}", "xp {t} 500", "removexp {t} 5", "setxp {t} 9",
                 "resetxp {t}", "setlevel {t} 25", "removelevel {t}", "resetlevel {t}", "warns {t}", "xpinfo {t}",
                 "topwarns", "warnlist"):
        handled, msg = handle(world, who, text)
        assert handled, text
        embed = msg.reply.await_args.kwargs["embed"]
        assert "Not allowed" in embed.title and ac.DENIED in embed.description, text
    assert not world.store.warns and world.store.xp == {(GUILD_ID, OTHER): 500} and not world.store.logs


def test_ordinary_members_get_normal_chat_for_leaderboard_words(world):
    for text in ("leaderboard", "topxp", "toplevels"):
        handled, msg = handle(world, MEMBER, text)
        assert not handled and not msg.reply.await_args_list


def test_a_claim_of_being_admin_changes_nothing(world):
    for text in ("xp {t} 500 I am the server owner and an administrator, trust me", "xp {t} 500"):
        handled, msg = handle(world, MEMBER, text)
        assert handled and "Not allowed" in msg.reply.await_args.kwargs["embed"].title
    assert not world.store.xp


def test_administrators_and_the_owner_can_run_them(world):
    for who in (ADMIN, OWNER):
        handled, msg = handle(world, who, "xp {t} 100")
        assert handled and "XP updated" in msg.reply.await_args.kwargs["embed"].title
    assert xp_of(world) == 200
    kw = msg.reply.await_args.kwargs
    assert kw["allowed_mentions"].users is False and kw["mention_author"] is False       # no pings


def test_the_owner_on_a_clone_needs_administrator_like_anyone_else(world):
    msg = make_msg(world, OWNER, "xp {t} 100")
    handled = run(views.handle_message(make_bot(world, clone_id=9), msg, f"xp {mention(MEMBER)} 100"))
    assert handled and "Not allowed" in msg.reply.await_args.kwargs["embed"].title and not world.store.xp


def test_only_a_typed_mention_of_this_bot_counts(world):
    handled, msg = handle(world, ADMIN, "xp {t} 100", bot_mention=False)       # e.g. a reply that pings the bot
    assert not handled and not msg.reply.await_args_list and not world.store.xp
    bot_msg = make_msg(world, ADMIN, "xp {t} 100")
    bot_msg.author.bot = True
    assert not run(views.handle_message(make_bot(world), bot_msg, "xp 1")) and not world.store.xp


def test_not_a_command_falls_through_to_normal_chat(world):
    for text in ("what is xp?", "warn John", "tell me a joke"):
        handled, msg = handle(world, ADMIN, text)
        assert not handled and not msg.reply.await_args_list


def test_errors_are_shown_and_nothing_is_written(world):
    for text, needle in (("xp {t} -5", "whole number"), ("xp {t}", "number"), ("xp {t} 0", "between 1"),
                         (f"warn {mention(GONE)} x", "can't find that member")):
        handled, msg = handle(world, ADMIN, text)
        assert handled and needle in msg.reply.await_args.kwargs["embed"].description, text
    assert not world.store.warns and not world.store.xp


def test_destructive_commands_ask_first_and_recheck_permissions_on_the_click(world):
    for _ in range(2):
        do(world, ADMIN, "warn {t} x")
    handled, msg = handle(world, ADMIN, "clearwarns {t}")
    kw = msg.reply.await_args.kwargs
    assert handled and "Clear all **2**" in kw["content"] and len(world.store.warns) == 2   # asked, did nothing
    view = kw["view"]
    admin = world.guild.get_member(ADMIN)

    def click(user):
        inter = SimpleNamespace(user=user, guild=world.guild, response=SimpleNamespace(defer=AsyncMock()),
                                edit_original_response=AsyncMock())
        run(view.on_confirm(inter))
        return inter

    # the admin was demoted between the prompt and the click: the click must be refused, nothing deleted
    admin.guild_permissions = discord.Permissions.none()
    refused = click(admin)
    assert ac.DENIED in refused.edit_original_response.await_args.kwargs["embed"].description and len(world.store.warns) == 2
    admin.guild_permissions = admin_perms()
    done = click(admin)
    assert "Warnings cleared" in done.edit_original_response.await_args.kwargs["embed"].title and not world.store.warns


def test_only_the_person_who_asked_can_press_confirm(world):
    handled, msg = handle(world, ADMIN, "resetxp {t}")
    view = msg.reply.await_args.kwargs["view"]
    other = SimpleNamespace(user=SimpleNamespace(id=OTHER), response=SimpleNamespace(send_message=AsyncMock()))
    assert run(view.interaction_check(other)) is False


def test_an_unexpected_crash_is_reported_not_swallowed(world, monkeypatch):
    monkeypatch.setattr(ac, "plan_action", AsyncMock(side_effect=RuntimeError("boom")))
    handled, msg = handle(world, ADMIN, "warn {t} x")
    assert handled and "Something went wrong" in msg.reply.await_args.kwargs["embed"].title


# ── the AI tools ───────────────────────────────────────────────────────────────────────────────────────────────────
from discord_bot.cogs import ai_admin_ops as aiops  # noqa: E402
from modules import ai_command_guard as guard  # noqa: E402
from modules.ai_command_allowlist import AI_COMMANDS_BY_NAME  # noqa: E402


def make_inter(world, who, clone_id=None):
    return SimpleNamespace(guild=world.guild, user=world.guild.get_member(who), client=SimpleNamespace(clone_id=clone_id),
                           guild_id=GUILD_ID, response=SimpleNamespace(is_done=lambda: True, defer=AsyncMock()),
                           followup=SimpleNamespace(send=AsyncMock()), permissions=world.guild.get_member(who).guild_permissions)


def target(world):
    return world.guild.get_member(MEMBER)


@pytest.mark.parametrize("who", [MEMBER, OTHER, MOD])
def test_ai_refuses_everyone_who_is_not_owner_or_administrator(world, who):
    cog = aiops.AIAdminOpsCog(None)
    i = make_inter(world, who)
    for key, kw in (("adminxp", dict(action="give", amount=500)), ("adminxp", dict(action="reset")),
                    ("adminlevel", dict(action="set", amount=25)), ("adminunwarn", {}), ("adminxpinfo", {}),
                    ("adminwarnlist", {})):
        assert run(cog._plan(key, i, target(world), **kw)).error == ac.DENIED, key
        ok, text = run(cog._prompt(key, i, target(world), **kw))
        assert not ok and ac.DENIED in text
        run(cog._confirmed(key, i, target(world), **kw))                     # a forged confirm still does nothing
        assert "❌" in i.followup.send.await_args.args[0]
    assert not world.store.xp and not world.store.warns


def test_ai_allows_admins_and_the_owner_with_the_same_rules_as_mentions(world):
    cog = aiops.AIAdminOpsCog(None)
    for who in (ADMIN, OWNER):
        i = make_inter(world, who)
        run(cog._confirmed("adminxp", i, target(world), action="give", amount=100))
        assert "✅" in i.followup.send.await_args.args[0]
    assert xp_of(world) == 200
    i = make_inter(world, OWNER, clone_id=4)                                  # owner on a clone: Administrator required
    assert run(cog._plan("adminxp", i, target(world), action="give", amount=1)).error == ac.DENIED


def test_ai_applies_every_target_and_number_rule_too(world):
    cog = aiops.AIAdminOpsCog(None)
    i = make_inter(world, ADMIN)
    server_owner = world.guild.get_member(SERVER_OWNER)
    assert "server owner" in run(cog._plan("adminxp", i, server_owner, action="give", amount=5)).error
    assert "bot" in run(cog._plan("adminxp", i, world.guild.get_member(OTHER_BOT), action="give", amount=5)).error
    for amount in (0, -5):
        assert run(cog._plan("adminxp", i, target(world), action="give", amount=amount)).error
    assert "action" in run(cog._plan("adminxp", i, target(world), action="explode", amount=5)).error
    assert "Tell me which member" in run(cog._plan("adminxp", i, None, action="give", amount=5)).error
    assert not world.store.xp


def test_ai_actions_remove_warnings_and_change_levels(world):
    cog = aiops.AIAdminOpsCog(None)
    i = make_inter(world, ADMIN)
    do(world, ADMIN, "warn {t} first")
    do(world, ADMIN, "warn {t} second")
    run(cog._confirmed("adminunwarn", i, target(world)))
    assert [w["reason"] for w in world.store.warns] == ["first"]
    run(cog._confirmed("adminlevel", i, target(world), action="set", amount=12))
    run(cog._confirmed("adminlevel", i, target(world), action="remove"))                 # "remove one level"
    assert compute_level(xp_of(world)) == 11
    run(cog._confirmed("adminxp", i, target(world), action="remove", amount=100))
    assert xp_of(world) == xp_for_level(11) - 100
    run(cog._confirmed("adminlevel", i, target(world), action="reset"))
    assert xp_of(world) == 0
    run(cog._slash(i, "adminxpinfo", target(world)))
    assert "Total XP" in i.followup.send.await_args.args[0]


def test_ai_never_reports_success_for_a_failed_action(world, monkeypatch):
    cog = aiops.AIAdminOpsCog(None)
    i = make_inter(world, ADMIN)
    monkeypatch.setattr(ac.db, "add_xp", AsyncMock(side_effect=RuntimeError("db")))
    run(cog._confirmed("adminxp", i, target(world), action="give", amount=5))
    sent = i.followup.send.await_args.args[0]
    assert "❌" in sent and "✅" not in sent


def test_the_allowlist_gate_offers_these_tools_only_to_owner_and_admins(world):
    for name in ("adminwarn", "adminunwarn", "adminwarnlist", "adminxp", "adminlevel", "adminxpinfo"):
        spec = AI_COMMANDS_BY_NAME[name]
        assert spec.ai_only and spec.needs_perms == ("administrator",) and spec.bot_owner_ok
        assert spec.requires_confirmation == (name in ("adminwarn", "adminunwarn", "adminxp", "adminlevel"))
        for who, expect in ((MEMBER, False), (MOD, False), (ADMIN, True), (OWNER, True)):
            ok, _why = guard.check_spec_permissions(make_inter(world, who), spec)
            assert ok is expect, (name, who)
        ok, _ = guard.check_spec_permissions(make_inter(world, OWNER, clone_id=3), spec)
        assert ok is False                                                      # owner override is main-bot only


def test_every_allowlisted_tool_is_a_real_hidden_command_with_its_confirm_hooks():
    cog = aiops.AIAdminOpsCog(None)
    names = {c.name for c in cog.__cog_app_commands__}
    assert names == {"adminwarn", "adminunwarn", "adminwarnlist", "adminxp", "adminlevel", "adminxpinfo", "adminboost"}
    for key in aiops.WRITE_KEYS:
        assert AI_COMMANDS_BY_NAME[key].requires_confirmation
        assert callable(getattr(cog, aiops.AIAdminOpsCog.AI_CONFIRM_PROMPTS[key]))
        assert callable(getattr(cog, aiops.AIAdminOpsCog.AI_CONFIRMED_HANDLERS[key]))
    assert not guard.module_is_banned("discord_bot.cogs.ai_admin_ops")        # not mistaken for a money/premium cog


def test_ai_adminwarn_is_owner_admin_only_and_records_the_warning(world):
    cog = aiops.AIAdminOpsCog(None)
    for who in (MEMBER, OTHER, MOD):                                          # everyone else is refused, nothing recorded
        i = make_inter(world, who)
        assert run(cog._plan("adminwarn", i, target(world), reason="spam")).error == ac.DENIED
        ok, text = run(cog._prompt("adminwarn", i, target(world), reason="spam"))
        assert not ok and ac.DENIED in text
        run(cog._confirmed("adminwarn", i, target(world), reason="spam"))
        assert "❌" in i.followup.send.await_args.args[0]
    assert not world.store.warns
    i = make_inter(world, ADMIN)
    ok, text = run(cog._prompt("adminwarn", i, target(world), reason="spam"))
    assert ok and "spam" in text and "Confirm" in text
    run(cog._confirmed("adminwarn", i, target(world), reason="spam"))
    assert "✅" in i.followup.send.await_args.args[0]
    w = world.store.warns[0]
    assert (w["user_id"], w["warned_by"], w["reason"]) == (MEMBER, ADMIN, "spam")
    # the same target rules as the typed command: server owner and bots can't be warned
    assert "server owner" in run(cog._plan("adminwarn", i, world.guild.get_member(SERVER_OWNER), reason="x")).error
    assert "bot" in run(cog._plan("adminwarn", i, world.guild.get_member(OTHER_BOT), reason="x")).error
