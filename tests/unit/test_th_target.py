"""Bot under test: verdicts, conclusion, target picker, command button."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from discord_bot.cogs.test_harness import HarnessPanel, TargetCmdView, TestHarnessCog
from modules import th_target as tt
from tests.unit.test_harness_panel import OWNER, armed, inter, _main_bot_is_the_harness_bot  # noqa: F401


def run(c):
    return asyncio.run(c)


def test_quiet_target_passes():
    j = tt.judge("Guard", messages=[], actions=[])
    assert j["pass"] and j["quiet"] and "stayed quiet" in j["headline"]


def test_alert_only_passes_but_is_not_quiet():
    j = tt.judge("Guard", messages=[{"secs": 1.2, "text": "raid alert"}], actions=[])
    assert j["pass"] and not j["quiet"] and "reacted" in j["headline"]


def test_punitive_action_and_flood_fail():
    assert not tt.judge("G", messages=[], actions=["ban"])["pass"]
    assert not tt.judge("G", messages=[{"secs": 0, "text": "x"}] * 7, actions=[])["pass"]
    assert not tt.judge("G", messages=[], actions=[], measured=False)["pass"]


def test_reply_check():
    assert tt.reply_check(None, None)["quiet"]
    assert not tt.reply_check("AI service error", 1.0)["pass"]
    assert tt.reply_check("hello!", 2.0)["pass"]


def test_conclusion_summarises_everything():
    steps = [{"title": "Join burst", "pass": True, "gaps": []}, {"title": "Channel wave", "pass": False, "gaps": ["x"]}]
    j = tt.judge("G", messages=[], actions=[]); j["label"] = "the channel wave"
    out = tt.conclusion(steps, "G", [j], {"pass": True, "gaps": []})
    assert "SOMETHING FAILED" in out and "stayed quiet" in out and "chat test" in out and "Channel wave: x" in out
    assert "No bot under test" in tt.conclusion(steps[:1], None, [], None)


def _panel_cog():
    return TestHarnessCog(MagicMock(clone_id=None, user=SimpleNamespace(id=777)))


def test_panel_target_picker_sets_the_target_and_rejects_people():
    cog = _panel_cog()
    panel = HarnessPanel(cog, OWNER)
    sel = [c for c in panel.walk_children() if isinstance(c, discord.ui.UserSelect)][0]
    i = inter()
    sel._values = [SimpleNamespace(id=555, bot=True, display_name="Guard")]
    run(sel.callback(i))
    assert cog.targets[i.guild_id] == 555
    sel._values = [SimpleNamespace(id=556, bot=False, display_name="Bob")]
    run(sel.callback(i))
    assert cog.targets[i.guild_id] == 555


def test_command_button_needs_a_target_then_opens_presets():
    cog = _panel_cog()
    panel = HarnessPanel(cog, OWNER)
    i = inter()
    run(panel._open_cmd(i))
    assert "Pick the bot under test first" in i.response.send_message.call_args.args[0]
    cog.targets[i.guild_id] = 555
    i2 = inter()
    run(panel._open_cmd(i2))
    assert isinstance(i2.response.send_message.call_args.kwargs["view"], TargetCmdView)
