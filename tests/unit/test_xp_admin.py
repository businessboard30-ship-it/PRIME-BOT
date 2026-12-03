from modules import xp_admin as xa
from modules.leveling import compute_level, xp_for_level


def test_set_level_lands_on_that_level():
    for lvl in (0, 1, 5, 40, 500):
        xp, level = xa.plan_change(99999, "level", lvl)
        assert xp == xp_for_level(lvl) and level == lvl


def test_set_xp_and_reduce():
    xp, level = xa.plan_change(1000, "xp", 250)
    assert xp == 250 and level == compute_level(250)
    assert xa.plan_change(1000, "reduce", 400)[0] == 600
    assert xa.plan_change(100, "reduce", 5000) == (0, 0)          # never below zero


def test_validation_and_parsing():
    assert xa.validate_amount("level", 501) and xa.validate_amount("level", 500) is None
    assert xa.validate_amount("reduce", 0) and xa.validate_amount("reduce", 1) is None
    assert xa.validate_amount("xp", xa.MAX_XP + 1) and xa.validate_amount("xp", None)
    assert xa.validate_amount("nope", 1)
    assert xa.parse_amount(" 1,250 ") == 1250
    assert all(xa.parse_amount(x) is None for x in ("", "-5", "3.5", "ten", "1e3"))


def test_roles_follow_the_level():
    rows = [{"level": 5, "role_id": 1}, {"level": 10, "role_id": 2}, {"level": 20, "role_id": 3}]
    # drop from 20 to 7: lose roles 2 and 3, keep 1
    assert xa.roles_to_change(rows, [1, 2, 3, 99], 7) == ([], [2, 3])
    # raise from 0 to 10: gain 1 and 2
    assert xa.roles_to_change(rows, [99], 10) == ([1, 2], [])
    # nothing to do
    assert xa.roles_to_change(rows, [1], 7) == ([], [])


def test_shared_role_is_not_stripped_and_missing_roles_ignored():
    rows = [{"level": 5, "role_id": 1}, {"level": 20, "role_id": 1}, {"level": 30, "role_id": 4}]
    assert xa.roles_to_change(rows, [1], 10) == ([], [])             # role 1 is still a reward at level 5
    assert xa.roles_to_change(rows, [], 40, existing_role_ids={1}) == ([1], [])   # role 4 was deleted from the server


def test_wizard_shows_adjust_xp_only_to_admins():
    import discord
    from discord_bot.cogs import _views_xp_wizard as w
    for is_admin in (True, False):
        st = w.XPWizardState(5, None, 7)
        st.is_admin = is_admin
        ids = [getattr(c, "custom_id", "") or "" for c in st.build().walk_children()]
        assert any(i.startswith("xpw:adjust:5:-") for i in ids) == is_admin
    assert w.XPAdjustButton in w.DYNAMIC_ITEMS


def test_command_reference_knows_xp():
    from modules.command_reference import COMMANDS
    row = [c for c in COMMANDS if c[0] == "/xp"]
    assert row and row[0][3] == "manage_guild"


def test_xp_panel_renders_and_gates():
    import asyncio, discord
    from discord_bot.cogs import _views_xp_admin as v

    class G:
        id = 1
        roles = []
    async def go():
        view = v.XPAdminView(10, G(), None)
        apply_btns = [c for c in view.walk_children() if isinstance(c, discord.ui.Button) and c.label == "Apply"]
        assert apply_btns and apply_btns[0].disabled                 # nothing picked yet
        view.amount = 5
        assert not view._ready()                                     # still no member
    asyncio.run(go())


def _fake_interaction(owner_id=1, user_id=1, perms_manage=True):
    import types
    from unittest.mock import AsyncMock, MagicMock
    perms = types.SimpleNamespace(manage_guild=perms_manage, administrator=False)
    i = MagicMock()
    i.guild = types.SimpleNamespace(id=7, owner_id=owner_id)
    i.user = types.SimpleNamespace(id=user_id)
    i.permissions = perms
    i.response.is_done = MagicMock(return_value=False)
    i.response.defer = AsyncMock()
    i.response.send_message = AsyncMock()
    i.followup.send = AsyncMock()
    return i


def test_adjust_xp_on_a_non_premium_server_shows_the_pay_options(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from discord_bot.cogs import _views_xp_admin as v
    from discord_bot.cogs import _views_premium as prem
    monkeypatch.setattr(v.db, "is_guild_premium_active", AsyncMock(return_value=False))
    pitch = AsyncMock()
    monkeypatch.setattr(prem, "send_premium_pitch", pitch)
    i = _fake_interaction()
    asyncio.run(v.open_xp_admin(i, None))
    pitch.assert_awaited_once()
    assert pitch.await_args.args[1] == 7


def test_adjust_xp_still_needs_manage_server_before_the_pitch(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from discord_bot.cogs import _views_xp_admin as v
    from discord_bot.cogs import _views_premium as prem
    monkeypatch.setattr(v.db, "is_guild_premium_active", AsyncMock(return_value=False))
    pitch = AsyncMock()
    monkeypatch.setattr(prem, "send_premium_pitch", pitch)
    i = _fake_interaction(perms_manage=False)
    asyncio.run(v.open_xp_admin(i, None))
    pitch.assert_not_awaited()


def test_gift_on_a_non_premium_server_shows_pay_options_to_anyone(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from discord_bot.cogs import _views_premium_gift as g
    from discord_bot.cogs import _views_premium as prem
    monkeypatch.setattr(g.db, "is_guild_premium_active", AsyncMock(return_value=False))
    pitch = AsyncMock()
    monkeypatch.setattr(prem, "send_premium_pitch", pitch)
    i = _fake_interaction(owner_id=1, user_id=999)          # NOT the owner
    asyncio.run(g.open_gift_panel(i, None))
    pitch.assert_awaited_once()


def test_gift_on_a_premium_server_is_still_owner_only(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from discord_bot.cogs import _views_premium_gift as g
    monkeypatch.setattr(g.db, "is_guild_premium_active", AsyncMock(return_value=True))
    i = _fake_interaction(owner_id=1, user_id=999)
    asyncio.run(g.open_gift_panel(i, None))
    assert "server owner" in str(i.response.send_message.await_args)


def test_add_and_reset_modes():
    from modules import xp_admin as xa
    assert xa.plan_change(100, "add", 50)[0] == 150
    assert xa.plan_change(xa.MAX_XP - 5, "add", 100)[0] == xa.MAX_XP          # capped
    assert xa.plan_change(9999, "reset", 0) == (0, 0)
    assert xa.validate_amount("reset", None) is None                         # reset needs no number
    assert xa.validate_amount("add", 0) is not None and xa.validate_amount("add", 5) is None


def test_reset_member_panel_is_ready_without_a_number():
    import types, discord
    from discord_bot.cogs import _views_xp_admin as v

    class G:
        id = 1
        roles = []
    from unittest.mock import MagicMock
    member = MagicMock(spec=discord.Member)
    member.display_name, member.id, member.roles, member.bot = "m", 5, [], False
    view = v.XPAdminView(10, G(), None, member=member)
    view.mode = "reset"
    assert view._ready()
    labels = [c.label for c in view.walk_children() if isinstance(c, discord.ui.Button)]
    assert "Reset everyone's XP" in labels


def test_reset_everyone_needs_the_second_confirm(monkeypatch):
    import asyncio, types
    from unittest.mock import AsyncMock, MagicMock
    from discord_bot.cogs import _views_xp_admin as v

    class G:
        id = 7
        name = "Test"
        roles = []
        members = []
    panel = v.XPAdminView(10, G(), None)
    reset = AsyncMock(return_value=42)
    monkeypatch.setattr(v.db, "reset_guild_xp", reset)
    monkeypatch.setattr(v.db, "get_automod_config", AsyncMock(return_value={}))
    i = MagicMock()
    i.user = types.SimpleNamespace(id=10)
    i.permissions = types.SimpleNamespace(manage_guild=True, administrator=False)
    i.response.edit_message = AsyncMock()
    i.response.defer = AsyncMock()
    i.edit_original_response = AsyncMock()
    asyncio.run(panel._on_reset_all(i))                 # first press only shows the warning
    reset.assert_not_awaited()
    confirm = i.response.edit_message.await_args.kwargs["view"]
    asyncio.run(confirm._confirm(i))
    reset.assert_awaited_once_with(7, clone_id=None)


def test_reset_everyone_blocked_for_non_admins():
    import asyncio, types
    from unittest.mock import AsyncMock, MagicMock
    from discord_bot.cogs import _views_xp_admin as v

    class G:
        id = 7
        name = "Test"
        roles = []
    confirm = v.ResetAllConfirmView(v.XPAdminView(10, G(), None))
    i = MagicMock()
    i.user = types.SimpleNamespace(id=10)
    i.permissions = types.SimpleNamespace(manage_guild=False, administrator=False)
    i.response.send_message = AsyncMock()
    assert asyncio.run(confirm.interaction_check(i)) is False


def test_reset_guild_xp_sql_parses():
    import pglast
    pglast.parse_sql("UPDATE discord_xp SET total_xp = 0, level = 0 WHERE guild_id = $1 AND clone_id IS NOT DISTINCT FROM $2 "
                     "AND (total_xp <> 0 OR level <> 0)")


def test_leaderboard_has_a_settings_button():
    from discord_bot.cogs import _views_leveling_leaderboard as lb
    assert lb.LeaderboardSettingsButton in lb.DYNAMIC_ITEMS
