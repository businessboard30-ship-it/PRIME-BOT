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
