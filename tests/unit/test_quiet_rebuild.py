import asyncio
import types

import discord
import pytest

import config
from modules import quiet_rebuild as q


def test_only_user_actions_get_through(monkeypatch):
    monkeypatch.setattr(config, "QUIET_REBUILD", True, raising=False)

    class Thing:
        async def send(self):
            return "sent"

    q._guard(Thing, "send")

    async def run(name):
        task = asyncio.create_task(Thing().send(), name=name)
        return await task

    assert asyncio.run(run("CommandTree-invoker")) == "sent"
    assert asyncio.run(run("discord-ui-view-dispatch-abc")) == "sent"
    for name in ("discord.py: on_guild_join", "discord.py: on_message", "Task-7"):
        with pytest.raises(discord.Forbidden):
            asyncio.run(run(name))
    monkeypatch.setattr(config, "QUIET_REBUILD", False)
    assert asyncio.run(run("Task-8")) == "sent"


def test_baseline_servers_are_skipped(monkeypatch):
    monkeypatch.setattr(q, "_baseline", {1})
    assert [g.id for g in q.fresh([types.SimpleNamespace(id=1), types.SimpleNamespace(id=2)])] == [2]


def test_panel_buttons_are_recognised():
    button = types.SimpleNamespace(custom_id="rr:55", label="Gamer", emoji=None)
    other = types.SimpleNamespace(custom_id="shop:buy", label="Buy", emoji=None)
    message = types.SimpleNamespace(components=[types.SimpleNamespace(children=[button, other])])
    assert q.panel_roles(message) == [(55, "Gamer", None)]


def test_scanned_servers_are_not_searched_again(monkeypatch):
    from modules import recovery_log
    calls = []

    async def scanned(clone_id):
        return {1}

    async def mark(guild_id, clone_id):
        calls.append(guild_id)

    async def progress(*a):
        calls.append(a[1:3])

    monkeypatch.setattr(q, "_scanned", scanned)
    monkeypatch.setattr(q, "_mark_scanned", mark)
    monkeypatch.setattr(recovery_log, "progress", progress)
    guild = lambda i: types.SimpleNamespace(id=i, text_channels=[])
    asyncio.run(q.recover_panels(types.SimpleNamespace(guilds=[guild(1), guild(2)], clone_id=None)))
    assert calls == [(2, 1), 2, (2, 2)]
    calls.clear()
    asyncio.run(q.recover_panels(types.SimpleNamespace(guilds=[guild(1)], clone_id=None)))
    assert calls == []
