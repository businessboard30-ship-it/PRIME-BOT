"""Bot permissions shown for a server in the owner dashboard."""
import asyncio

from modules import admin_inspect as ai

GUILD = 111111111111111111
BOT = 222222222222222222


def test_permissions_combine_everyone_and_member_roles():
    roles = [{"id": str(GUILD), "permissions": str(1 << 10)},          # @everyone: View Channels
             {"id": "5", "permissions": str((1 << 11) | (1 << 28))},   # Send Messages + Manage Roles
             {"id": "6", "permissions": str(1 << 3)}]                  # Administrator (bot lacks this role)
    bits = ai.compute_base_permissions(GUILD, 999, BOT, [5], roles)
    names = ai.permission_names(bits)
    assert "View Channels" in names and "Send Messages" in names and "Manage Roles" in names
    assert "Administrator" not in names and "Ban Members" not in names


def test_administrator_and_owner_get_everything():
    roles = [{"id": str(GUILD), "permissions": "0"}, {"id": "6", "permissions": str(1 << 3)}]
    every = [n for n, _ in ai.PERMISSION_BITS]
    assert ai.permission_names(ai.compute_base_permissions(GUILD, 999, BOT, [6], roles)) == every
    assert ai.permission_names(ai.compute_base_permissions(GUILD, BOT, BOT, [], roles)) == every


def test_clone_and_missing_token_are_reported_not_raised(monkeypatch):
    out = asyncio.run(ai.bot_permissions(GUILD, 7))
    assert out["available"] is False and "Clone" in out["reason"]
    import config
    monkeypatch.setattr(config, "DISCORD_BOT_TOKEN", "")
    out = asyncio.run(ai.bot_permissions(GUILD, None))
    assert out["available"] is False


def test_leave_refuses_clones_and_missing_token(monkeypatch):
    import config
    ok, msg = asyncio.run(ai.leave_guild(GUILD, 7))
    assert ok is False and "Clone" in msg
    monkeypatch.setattr(config, "DISCORD_BOT_TOKEN", "")
    ok, _ = asyncio.run(ai.leave_guild(GUILD, None))
    assert ok is False


def test_clear_warns_counts_deleted_rows(monkeypatch):
    class Conn:
        async def execute(self, sql, gid):
            assert "DELETE FROM user_warns WHERE chat_id" in sql and gid == GUILD
            return "DELETE 4"
    class Acq:
        async def __aenter__(self): return Conn()
        async def __aexit__(self, *a): return False
    class Pool:
        def acquire(self): return Acq()
    async def pool(): return Pool()
    monkeypatch.setattr(ai, "_pool", pool)
    assert asyncio.run(ai.clear_warns(GUILD)) == 4


def test_new_owner_writes_are_registered_and_gated():
    from api import dash_owner
    assert dash_owner.WRITES["owner_server_leave"][0] == "servers"
    assert dash_owner.WRITES["owner_server_warns_clear"][0] == "servers"
    for name in ("prep_server_leave", "prep_server_warns_clear"):
        plan = asyncio.run(getattr(dash_owner, name)({}, {"guild_id": "nope"}))
        assert plan["_error"][0] == 422
