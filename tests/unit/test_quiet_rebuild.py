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


def test_switches_itself_off_and_stays_off(monkeypatch):
    from database import db
    store = {}

    async def get(key):
        return store.get(key)

    async def put(key, value):
        store[key] = value

    monkeypatch.setattr(db, "get_global_setting", get)
    monkeypatch.setattr(db, "set_global_setting", put)
    monkeypatch.setattr(config, "QUIET_REBUILD", True, raising=False)
    monkeypatch.setattr(q, "_done", False)
    monkeypatch.setattr(q, "_is_bot", False)
    monkeypatch.setattr(q, "_next_check", 0.0)

    async def run():
        assert q.active()
        await q.finish(None)
        assert not q.active() and "quiet_rebuild_done:0" in store
        q._done = False                      # a different process, e.g. the API
        assert not await q.dm_blocked()

    asyncio.run(run())
