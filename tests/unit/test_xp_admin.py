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
