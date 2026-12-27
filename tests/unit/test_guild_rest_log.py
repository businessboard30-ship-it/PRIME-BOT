"""Each rest level is logged once per server."""
from types import SimpleNamespace

from discord_bot.cogs import guild_activity as cog_module
from modules.guild_activity import ActivityTracker

H = 3600


def test_each_level_is_logged_once(monkeypatch):
    monkeypatch.delenv("GUILD_REST", raising=False)
    now = [10_000_000.0]
    tracker = ActivityTracker(clock=lambda: now[0])
    tracker.touch(1)
    start = now[0]
    sent = []
    monkeypatch.setattr(cog_module.ga, "tracker", tracker)
    monkeypatch.setattr(cog_module.se, "emit", lambda kind, name, text: sent.append(name))
    guild = SimpleNamespace(id=1, name="S")
    cog = SimpleNamespace(bot=SimpleNamespace(guilds=[guild], get_guild=lambda _g: guild), _rest_prev=None)

    for quiet in (0, 6, 7, 30, 48, 60, 96, 200):
        now[0] = start + quiet * H
        cog_module.GuildActivityCog._report_rest(cog)
    assert sent == ["1:2", "1:17", "1:34"]

    tracker.touch(1)                    # activity, then quiet again: a new episode is logged again
    cog_module.GuildActivityCog._report_rest(cog)
    now[0] += 6 * H
    cog_module.GuildActivityCog._report_rest(cog)
    assert sent[-1] == "1:2" and len(sent) == 4
