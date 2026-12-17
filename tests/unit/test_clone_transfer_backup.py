from modules import clone_server_takeover as sv
from modules import clone_transfer as ct


def test_backup_must_cover_every_planned_table():
    assert sv.backup_complete({"a": 3, "b": 1}, {"a": 3, "b": 1})
    assert not sv.backup_complete({"a": 3}, {"a": 2})
    assert not sv.backup_complete({"a": 3}, {})
    assert sv.backup_complete({}, {})


def test_credentials_billing_and_clone_registry_are_never_moved():
    for t in ("discord_cloned_bots", "discord_dashboard_tokens", "discord_premium_groups", "discord_guild_subscriptions",
              "listing_boost_payments", "verification_purchases", "discord_guilds"):
        assert not ct.is_movable(t), t
    assert ct.is_movable("discord_levels") or ct.deny_reason("discord_levels") is None


def test_checklist_always_warns_old_bot_messages_cannot_move():
    out = sv.post_migration_checklist([])
    assert out and "belong to the old bot" in out[0]
    assert any("reactionrole repost" in x for x in sv.post_migration_checklist(["discord_reaction_roles"]))


def test_transfer_backs_up_before_moving():
    src = open("modules/clone_server_takeover.py").read()
    assert src.index("backup_guild(conn, dict") < src.index("ct.transfer_guild(conn, involved")
    assert "nothing was moved" in src
