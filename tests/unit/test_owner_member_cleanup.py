"""Owner dashboard: mass member removal (kick) safety rules."""
import asyncio
from datetime import datetime, timedelta, timezone

from api import dash_owner
from modules import admin_inspect as ai
from modules import owner_member_cleanup as mc

G, BOT, OWNER = 1000, 2000, 3000
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
ROLES = [{"id": str(G), "permissions": "0", "position": 0},
         {"id": "11", "permissions": "0", "position": 1},                 # plain member role
         {"id": "12", "permissions": str(1 << 1), "position": 2},         # has Kick Members: protected
         {"id": "13", "permissions": "0", "position": 9}]                 # above the bot
BOT_TOP = 5


def sf(created: datetime) -> int:
    return (int(created.timestamp() * 1000) - 1420070400000) << 22


def member(uid, roles=(), joined_hours_ago=1, bot=False, name="x"):
    return {"user": {"id": str(uid), "bot": bot, "username": name}, "roles": [str(r) for r in roles],
            "joined_at": (NOW - timedelta(hours=joined_hours_ago)).isoformat()}


def pick(members, mode, value=None):
    return mc.select_candidates(members, ROLES, G, OWNER, BOT, BOT_TOP, mode, value, NOW)


def test_no_roles_skips_roled_members_bots_owner_bot_and_protected():
    ms = [member(1), member(2, [11]), member(3, bot=True), member(OWNER), member(BOT), member(4, [12]), member(5, [13])]
    cands, protected = pick(ms, "no_roles")
    assert [c["user_id"] for c in cands] == [1] and protected == 3        # bot, owner, bot-self


def test_protected_roles_are_never_removed_even_when_they_match():
    cands, protected = pick([member(4, [12], joined_hours_ago=1), member(5, [13], joined_hours_ago=1)], "joined_within_hours", 24)
    assert cands == [] and protected == 2


def test_joined_within_hours_window():
    cands, _ = pick([member(1, joined_hours_ago=2), member(2, joined_hours_ago=30)], "joined_within_hours", 24)
    assert [c["user_id"] for c in cands] == [1]


def test_new_accounts_filter_uses_the_snowflake_age():
    young, old = sf(NOW - timedelta(days=2)), sf(NOW - timedelta(days=400))
    cands, _ = pick([member(young), member(old)], "new_accounts_days", 7)
    assert [c["user_id"] for c in cands] == [young]


def test_validate_ranges():
    assert mc.validate("evil", "1")[0] and mc.validate("joined_within_hours", "0")[0]
    assert mc.validate("joined_within_hours", "721")[0] and mc.validate("new_accounts_days", "x")[0]
    assert mc.validate("no_roles", None) == (None, None) and mc.validate("joined_within_hours", "24") == (None, 24)


def _setup(monkeypatch, owner_id, cands):
    async def rows(gid):
        return [{"clone_id": None, "left_at": None, "owner_id": owner_id}]
    async def find(*a):
        return {"ok": True, "candidates": cands, "protected": 0, "scanned": len(cands), "truncated": False}
    monkeypatch.setattr(ai, "server_rows", rows)
    monkeypatch.setattr(mc, "find", find)


def sess(uid):
    return {"user": {"id": str(uid)}}


def test_only_the_servers_own_owner_can_use_it(monkeypatch):
    _setup(monkeypatch, 999, [{"user_id": 1, "name": "a"}])
    plan = asyncio.run(dash_owner.prep_server_kick_preview(sess(OWNER), {"guild_id": str(G + 10**15), "mode": "no_roles"}))
    assert plan["_error"][0] == 403
    plan = asyncio.run(dash_owner.prep_server_kick(sess(OWNER), {"guild_id": str(G + 10**15), "mode": "no_roles", "expected": "1"}))
    assert plan["_error"][0] == 403


def test_kick_needs_the_previewed_count_and_the_typed_word(monkeypatch):
    cands = [{"user_id": i, "name": str(i)} for i in range(1, 4)]
    _setup(monkeypatch, OWNER, cands)
    body = {"guild_id": str(G + 10**15), "mode": "no_roles"}
    assert asyncio.run(dash_owner.prep_server_kick(sess(OWNER), body))["_error"][0] == 422            # no preview count
    assert asyncio.run(dash_owner.prep_server_kick(sess(OWNER), {**body, "expected": "2"}))["_error"][0] == 409
    plan = asyncio.run(dash_owner.prep_server_kick(sess(OWNER), {**body, "expected": "3"}))
    assert plan["confirm"] == "KICK" and plan["fresh"] is True
    prev = asyncio.run(dash_owner.prep_server_kick_preview(sess(OWNER), body))
    assert "confirm" not in prev and asyncio.run(prev["fn"]())["count"] == 3


def test_one_run_is_capped(monkeypatch):
    _setup(monkeypatch, OWNER, [{"user_id": i, "name": str(i)} for i in range(1, 251)])
    body = {"guild_id": str(G + 10**15), "mode": "no_roles"}
    res = asyncio.run(asyncio.run(dash_owner.prep_server_kick_preview(sess(OWNER), body))["fn"]())
    assert res["matched"] == 250 and res["count"] == 100 and res["capped"] is True
    assert asyncio.run(dash_owner.prep_server_kick(sess(OWNER), {**body, "expected": "100"}))["confirm"] == "KICK"


def test_routes_are_registered_under_servers():
    assert dash_owner.WRITES["owner_server_kick_preview"][0] == "servers"
    assert dash_owner.WRITES["owner_server_kick"][0] == "servers" and dash_owner.WRITES["owner_server_kick"][1] <= 3
