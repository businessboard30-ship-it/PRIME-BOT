"""Server panel screen for Premium custom commands."""
import importlib
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from tests.unit.test_server_panel_phase1 import OWNER, buttons, interaction, run, text_of
from tests.unit.test_server_panel_phase10_features import env  # noqa: F401  (fixture)


@pytest.fixture()
def p9(env, monkeypatch):  # noqa: F811
    from modules import prefix_commands as pc
    for name, value in (("is_premium", True), ("get_prefix", "!"), ("list_commands", {"rules": "Be kind"})):
        monkeypatch.setattr(pc, name, AsyncMock(return_value=value))
    for name in ("set_prefix", "save_command", "delete_command"):
        monkeypatch.setattr(pc, name, AsyncMock())
    import sys
    sys.modules.pop("discord_bot.cogs._views_server_panel_p9", None)
    yield importlib.import_module("discord_bot.cogs._views_server_panel_p9"), pc
    sys.modules.pop("discord_bot.cogs._views_server_panel_p9", None)


def click():
    i = interaction(user=OWNER)
    i.client.get_cog = MagicMock(return_value=None)
    return i


def selects(view):
    return [c for c in view.walk_children() if isinstance(c, discord.ui.Select)]


def test_features_screen_has_the_button(env):  # noqa: F811
    async def go():
        assert "Custom commands" in buttons(await env.v6.FeaturesView.create(interaction(user=OWNER)))
    run(go())


def test_screen_lists_commands(p9):
    mod, _ = p9

    async def go():
        view = await mod.CustomCommandsView.create(click())
        assert "!rules" in text_of(view) and {"Add or edit", "Change prefix", "Back"} <= set(buttons(view))
    run(go())


def test_not_premium_shows_upsell_and_refuses_writes(p9):
    mod, pc = p9
    pc.is_premium.return_value = False

    async def go():
        view = await mod.CustomCommandsView.create(click())
        assert "Premium feature" in text_of(view) and "Add or edit" not in buttons(view)
        modal = mod.PrefixModal("!", OWNER)
        modal.prefix._value = "?"
        await modal.on_submit(click())
        pc.set_prefix.assert_not_awaited()
    run(go())


def test_saving_and_bad_input(p9, env):  # noqa: F811
    mod, pc = p9

    async def go():
        modal = mod.CommandModal(OWNER)
        modal.command._value, modal.reply._value = "Hello", "hi there"
        await modal.on_submit(click())
        assert pc.save_command.await_args.args[2:4] == ("hello", "hi there")
        env.audit.assert_awaited()
        pc.save_command.reset_mock()
        modal.reply._value = "@everyone"
        await modal.on_submit(click())
        pc.save_command.assert_not_awaited()
    run(go())


def test_fifty_commands_fit_in_two_selects(p9):
    mod, pc = p9
    pc.list_commands.return_value = {f"{'x' * 29}{n:02d}": "r" for n in range(50)}

    async def go():
        view = await mod.CustomCommandsView.create(click())
        assert [len(s.options) for s in selects(view)] == [25, 25]
        assert len(text_of(view)) < 4000 and len(list(view.walk_children())) <= 40
    run(go())
