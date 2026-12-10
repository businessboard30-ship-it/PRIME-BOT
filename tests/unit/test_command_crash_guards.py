"""/leaderboard and /welcome enable: a failure is logged and answered, never an unhandled crash."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import discord

from discord_bot.cogs import leveling, welcome


def run(c):
    return asyncio.run(c)


class _Resp:
    async def defer(self, **k):
        pass


class _Follow:
    def __init__(self):
        self.sent = []

    async def send(self, *a, **k):
        self.sent.append((a, k))


def _inter(guild=True):
    me = SimpleNamespace(guild_permissions=None)
    g = SimpleNamespace(id=5, me=me) if guild else None
    return SimpleNamespace(response=_Resp(), followup=_Follow(), guild=g, guild_id=5, client=object(), user=SimpleNamespace(id=1), channel=None)


def test_leaderboard_answers_instead_of_crashing_when_the_view_build_fails(monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(leveling, "build_leaderboard_view", boom)
    monkeypatch.setattr(leveling, "_clone_id_of", lambda i: None)
    i = _inter()
    run(leveling.LevelingCog.leaderboard.callback(SimpleNamespace(), i))
    assert len(i.followup.sent) == 1 and "couldn't load the leaderboard" in i.followup.sent[0][0][0] and i.followup.sent[0][1]["ephemeral"] is True


def test_leaderboard_still_posts_the_view_normally(monkeypatch):
    async def ok(*a, **k):
        return "VIEW"
    monkeypatch.setattr(leveling, "build_leaderboard_view", ok)
    monkeypatch.setattr(leveling, "_clone_id_of", lambda i: None)
    i = _inter()
    run(leveling.LevelingCog.leaderboard.callback(SimpleNamespace(), i))
    assert i.followup.sent == [((), {"view": "VIEW"})]


def test_welcome_enable_source_guards_the_calls_that_used_to_escape():
    src = Path("discord_bot/cogs/welcome.py").read_text(encoding="utf-8")
    body = src.split('@group.command(name="enable"')[1].split('@group.command(name="disable"')[0]
    assert "interaction.guild.me is None" in body
    assert body.index("try:\n            await db.set_welcome_config") < body.index("refresh_posted_wizard")
    assert "refreshing the old control panel failed" in body and "couldn't save for guild" in body
