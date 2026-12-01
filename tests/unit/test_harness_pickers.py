"""Harness panel pickers: wave size + timer from lists, simulate scenario/size by tap, Stop button; nothing needs typing."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from discord_bot.cogs.test_harness import HarnessPanel, SimPickView, StopView
from tests.unit.test_harness_panel import OWNER, armed, inter, make_cog, _main_bot_is_the_harness_bot  # noqa: F401


def run(c):
    return asyncio.run(c)


def selects(view):
    return [c for c in view.walk_children() if isinstance(c, discord.ui.Select)]


def test_panel_has_size_and_timer_pickers_that_feed_the_buttons():
    panel = HarnessPanel(make_cog(), OWNER)
    size, timer = selects(panel)
    i = inter()
    size._values = ["15"]
    run(size.callback(i))
    timer._values = ["30"]
    run(timer.callback(i))
    assert (panel.n, panel.minutes) == (15, 30)


def test_simulate_picker_runs_chosen_scenario_with_chosen_size():
    sim = SimpleNamespace(callback=AsyncMock())
    cog = SimpleNamespace(harness_simulate=sim)
    view = SimPickView(cog, OWNER)
    sel = selects(view)[0]
    sel._values = ["15"]
    run(sel.callback(inter()))
    btn = [b for b in view.walk_children() if isinstance(b, discord.ui.Button) and b.label == "Scam links"][0]
    run(btn.callback(inter()))
    kw = sim.callback.call_args.kwargs
    assert kw == {"scenario": "scam_links", "count": 15}


def test_stop_view_is_owner_only():
    v = StopView(make_cog(), OWNER)
    assert run(v.interaction_check(inter(user_id=OWNER))) is True
    assert run(v.interaction_check(inter(user_id=1))) is False
